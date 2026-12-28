"""Reusable feedback-form HTTP API.

The route happens to be mounted by engagement_api, while form validation,
assignment and response ownership are kept independent from any frontend page.
General-form structural edits are locked after use. Live Sessions Feedback templates use
immutable versions so future lectures can use edits without changing history.
"""
from __future__ import annotations

from copy import deepcopy
from io import BytesIO
import logging
import re
from pathlib import PurePath
from time import perf_counter
import uuid

from azure.core.exceptions import AzureError, ResourceExistsError
from azure.storage.blob import ContentSettings
from django.conf import settings
from django.core.validators import validate_email
from django.core.exceptions import ValidationError
from django.db import DatabaseError, IntegrityError, ProgrammingError, connection, connections, transaction
from django.db.models import F, FilteredRelation, Prefetch, Q
from django.http import HttpResponse, JsonResponse
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime
from django.middleware.csrf import get_token

from learner_api.models import EnrolmentUser
from learner_api import support_tickets
from login.identity import account_for_subject
from learner_api import evidence_storage
from learner_api.profile_photo import normalize_photo

from .helpers import json_body, json_error
from .assignment_notices import queue_general_assignment
from .feedback_delivery import QR_SCHEDULE_SOURCE, ensure_delivery_questions, lecture_after_form_creation
from .feedback_analytics import lecture_analytics_options, question_analytics
from .feedback_scoring import IMPORTANCE_WEIGHTS, analytics_settings, answer_score, score_classification, validate_analytics_settings
from .feedback_question_overrides import effective_question_ids
from .feedback_question_links import validate_question_link

QUALITY_DASHBOARD_HIDDEN_FORM_TITLE_PATTERN = r'\(\s*t\s*\)'
from .module_feedback import MODULE_FORM_TYPES, assigned_active_module_ids, module_delivery_accessible, sync_module_feedback
from .sync_throttle import run_sync
from .review_feedback import ALL_REVIEW_FORM_TYPES, EMPLOYER_REVIEW_FORM_TYPE, sync_review_feedback
from .quality_tickets import quality_ticket_id as _quality_ticket_id
from .quality_tickets import is_test_form as _quality_is_test_form, respondent_is_learner as _quality_respondent_is_learner
from learner_api.constants import ACCESS_CURRICULUM as _ACCESS_CURRICULUM
from login.permissions import require_access as _require_access
from .form_reporting import form_report_counts
from .models import (
    EventRsvpRecipient, FeedbackAnswer, FeedbackAssignment, FeedbackAssignmentNotice, FeedbackDelivery, FeedbackDeliveryRecipient,
    FeedbackDeliveryQuestionOverride,
    FeedbackEventCampaign, FeedbackEventRecipient, FeedbackForm, FeedbackQuestion, FeedbackResponse,
    FeedbackReviewDelivery, FeedbackEmployerReviewDelivery, FeedbackSection, FeedbackUpload,
)
from .permissions import (
    actor_name, learner_identity, learner_read_scope, require_learner_identity,
    require_self_or_staff, require_staff,
)

QUESTION_TYPES = {
    'short_text', 'long_text', 'yes_no', 'yes_no_link', 'single_choice', 'multiple_choice',
    'dropdown', 'rating', 'likert', 'number', 'date',
    'name', 'email', 'photo_upload',
}
CHOICE_TYPES = {'single_choice', 'multiple_choice', 'dropdown', 'likert'}
VERSIONED_FORM_TYPES = {'post_lecture', *ALL_REVIEW_FORM_TYPES, *MODULE_FORM_TYPES}
FORM_TYPES = {'general', 'attendee_feedback', 'post_lecture', 'post_event', 'event_rsvp', *ALL_REVIEW_FORM_TYPES, *MODULE_FORM_TYPES}
SECTION_ICONS = {
    'ri-file-list-3-line', 'ri-user-line', 'ri-book-open-line',
    'ri-star-line', 'ri-chat-3-line', 'ri-lightbulb-line',
    'ri-graduation-cap-line', 'ri-calendar-event-line', 'ri-heart-line',
}
EMPTY_ANSWERS = (None, '', [])
logger = logging.getLogger(__name__)


class CurriculumScopeUnavailable(RuntimeError):
    pass


def _module_scope_conflict(exc):
    return getattr(getattr(exc.__cause__, 'diag', None), 'constraint_name', None) == 'feedback_module_template_published_scope'


def csrf_token(request):
    """Issue a same-origin CSRF token for staff and learner feedback writes."""
    if request.method != 'GET':
        return json_error('Method not allowed.', status=405)
    return JsonResponse({'csrfToken': get_token(request)})


def _dt(value):
    if not value:
        return None
    parsed = parse_datetime(str(value))
    if parsed is None:
        raise ValueError('Dates must be ISO-8601 date/time values.')
    if timezone.is_naive(parsed):
        parsed = timezone.make_aware(parsed)
    return parsed


def _iso(value):
    return value.isoformat() if value else None


def _learner_feedback_disabled(request):
    """Release availability only; record ownership is checked separately."""
    return not (settings.DEBUG or settings.LEARNER_FEEDBACK_ENABLED) and learner_identity(request) is not None


def _learner_feedback_lecture_only(request):
    return (not settings.DEBUG and not settings.LEARNER_NON_LECTURE_FEEDBACK_ENABLED
            and learner_identity(request) is not None)


def _learner_feedback_disabled_response(request, *, form=None, delivery=None):
    if (_learner_feedback_disabled(request)
            or (_learner_feedback_lecture_only(request) and form is not None
                and (form.form_type != 'post_lecture' or delivery is None))):
        return json_error('Feedback is not available.', status=404)
    return None


def _question_dict(question):
    return {
        'id': question.id, 'type': question.question_type,
        'text': question.question_text, 'required': question.required,
        'helpText': question.help_text, 'config': question.config or {},
        'sortOrder': question.sort_order,
    }


def _section_dict(section):
    return {
        'id': section.id, 'title': section.title, 'icon': section.icon,
        'description': section.description,
        'questionsPerDelivery': section.questions_per_delivery,
        'sortOrder': section.sort_order,
        'questions': [_question_dict(q) for q in section.questions.all()],
    }


def _assigned_count(form):
    if form.form_type == 'attendee_feedback':
        return form.attendee_recipients.filter(revoked_at__isnull=True).count()
    if form.form_type == 'post_event':
        return FeedbackEventRecipient.objects.filter(
            event__feedback_campaigns__form=form,
            event__feedback_campaigns__status='open',
            revoked_at__isnull=True,
        ).distinct().count()
    if form.form_type == 'event_rsvp':
        return EventRsvpRecipient.objects.filter(
            campaign__form=form, campaign__status='open', revoked_at__isnull=True,
        ).count()
    family_ids = [form.id]
    if form.form_type in VERSIONED_FORM_TYPES:
        family_ids = list(FeedbackForm.objects.filter(template_key=form.template_key).values_list('id', flat=True))
    assignments = list(FeedbackAssignment.objects.filter(form_id__in=family_ids))
    manual_count = (
        EnrolmentUser.all_learners.count()
        if any(a.target_type == 'all_learners' for a in assignments)
        else len({a.target_id for a in assignments if a.target_type == 'learner'})
    )
    delivery_count = FeedbackDeliveryRecipient.objects.filter(
        delivery__form_id__in=family_ids, revoked_at__isnull=True,
    ).count()
    review_model = FeedbackEmployerReviewDelivery if form.form_type == EMPLOYER_REVIEW_FORM_TYPE else FeedbackReviewDelivery
    review_count = review_model.objects.filter(form_id__in=family_ids).count()
    return manual_count + delivery_count + review_count


def form_dict(form, *, include_structure=False, reporting=None):
    if reporting is None:
        response_query = FeedbackResponse.objects.filter(form=form)
        if form.form_type in VERSIONED_FORM_TYPES:
            response_query = FeedbackResponse.objects.filter(form__template_key=form.template_key)
        responses = list(response_query)
        reporting = {'assigned': _assigned_count(form), 'started': len(responses),
                     'completed': sum(r.status == 'completed' for r in responses),
                     'history': form.form_type in VERSIONED_FORM_TYPES and _form_has_history(form)}
    data = {
        'id': form.id, 'title': form.title, 'formType': form.form_type,
        'deliveryScope': form.delivery_scope,
        'templateKey': str(form.template_key), 'version': form.version,
        'isCurrent': form.is_current, 'previousVersionId': form.previous_version_id,
        'description': form.description,
        'instructions': form.instructions, 'status': form.status,
        'curriculumScope': {
            'programmeId': form.programme_id, 'programmeName': form.programme_name,
            'cohortId': form.cohort_id, 'cohortName': form.cohort_name,
            'groupId': form.group_id, 'groupName': form.group_name,
            'moduleCatalogueId': form.module_catalogue_id, 'moduleName': form.module_name,
        },
        'startDate': _iso(form.start_date), 'dueDate': _iso(form.due_date),
        'anonymousResponses': form.anonymous_responses,
        'allowSaveContinue': form.allow_save_continue,
        'allowEditAfterSubmission': form.allow_edit_after_submission,
        'createdBy': form.created_by, 'createdAt': _iso(form.created_at),
        'updatedAt': _iso(form.updated_at), 'publishedAt': _iso(form.published_at),
        'assignedCount': reporting['assigned'], 'responseCount': reporting['completed'],
        'startedCount': reporting['started'],
        'structureLocked': form.form_type not in VERSIONED_FORM_TYPES and bool(reporting['started']),
        'willCreateVersion': form.form_type in VERSIONED_FORM_TYPES and reporting['history'],
    }
    if include_structure:
        data['sections'] = [_section_dict(s) for s in form.sections.all()]
    return data


def _form_version_dict(form):
    """Return counts owned by this immutable version, not its template family."""
    assignments = list(FeedbackAssignment.objects.filter(form=form))
    manual_count = (
        EnrolmentUser.all_learners.count()
        if any(item.target_type == 'all_learners' for item in assignments)
        else len({item.target_id for item in assignments if item.target_type == 'learner'})
    )
    review_model = FeedbackEmployerReviewDelivery if form.form_type == EMPLOYER_REVIEW_FORM_TYPE else FeedbackReviewDelivery
    delivery_count = FeedbackDelivery.objects.filter(form=form).count() + review_model.objects.filter(form=form).count()
    assigned_count = manual_count + FeedbackDeliveryRecipient.objects.filter(
        delivery__form=form, revoked_at__isnull=True,
    ).count() + review_model.objects.filter(form=form).count()
    responses = FeedbackResponse.objects.filter(form=form)
    return {
        'id': form.id, 'title': form.title, 'version': form.version,
        'isCurrent': form.is_current, 'previousVersionId': form.previous_version_id,
        'status': form.status, 'createdAt': _iso(form.created_at),
        'updatedAt': _iso(form.updated_at), 'publishedAt': _iso(form.published_at),
        'deliveryCount': delivery_count, 'assignedCount': assigned_count,
        'startedCount': responses.count(),
        'responseCount': responses.filter(status='completed').count(),
    }


def _forms_queryset(*, current_only=False, prefetch=True):
    queryset = FeedbackForm.objects.all()
    if prefetch:
        queryset = queryset.prefetch_related('assignments', 'responses', 'sections__questions')
    if current_only:
        queryset = queryset.filter(is_current=True)
    return queryset.order_by('-updated_at')


def _form_has_history(form):
    return (
        form.responses.exists() or form.deliveries.exists()
        or (form.form_type == 'attendee_feedback' and form.attendee_recipients.exists())
        or FeedbackReviewDelivery.objects.filter(form=form).exists()
        or (form.form_type == EMPLOYER_REVIEW_FORM_TYPE and FeedbackEmployerReviewDelivery.objects.filter(form=form).exists())
    )


def _post_lecture_publish_conflict(form):
    if form.form_type not in {'post_lecture', *MODULE_FORM_TYPES}:
        return False
    conflict = FeedbackForm.objects.filter(
        form_type=form.form_type, delivery_scope=form.delivery_scope,
        is_current=True, status='published',
    ).exclude(pk=form.pk)
    if form.delivery_scope == 'module':
        conflict = conflict.filter(module_catalogue_id=form.module_catalogue_id)
    return conflict.exists()


def _review_publish_conflict(form):
    if form.form_type not in ALL_REVIEW_FORM_TYPES:
        return False
    return FeedbackForm.objects.filter(
        form_type=form.form_type, is_current=True, status='published',
    ).exclude(pk=form.pk).exists()


def _clean(value):
    return str(value or '').strip()


def _same_identifier(left, right):
    return _clean(left).casefold() == _clean(right).casefold()


def _curriculum_scope_changed(form, payload):
    fields = {
        'formType': form.form_type,
        'deliveryScope': form.delivery_scope,
        'programmeId': form.programme_id,
        'cohortId': form.cohort_id,
        'groupId': form.group_id,
        'moduleCatalogueId': form.module_catalogue_id,
    }
    return any(key in payload and not _same_identifier(payload[key], current) for key, current in fields.items())


def _curriculum_scope_options():
    """Return the active curriculum hierarchy without building the full bundle.

    The curriculum overview also calculates reporting, learner, KSB and session
    data. Feedback only needs four identifiers and labels, so using that payload
    here made this small dropdown request wait for unrelated curriculum work.
    """
    try:
        with connection.cursor() as cursor:
            cursor.execute('''
                select
                    p.programme_id,
                    p.name,
                    c.cohort_id,
                    c.cohort_name,
                    g.group_id,
                    g.group_name,
                    m.module_catalogue_id,
                    m.title
                from "curriculum"."modules" m
                inner join "curriculum"."groups" g
                    on g.group_id = m.group_id
                inner join "curriculum"."cohorts" c
                    on c.cohort_id = g.cohort_id
                inner join "curriculum"."programmes" p
                    on p.programme_id = c.programme_id
                where p.deleted_at is null
                  and c.deleted_at is null
                  and g.deleted_at is null
                  and m.deleted_at is null
                  and coalesce(p.is_archived, false) = false
                  and coalesce(g.is_programme_deleted, false) = false
                  and coalesce(m.is_programme_deleted, false) = false
                  and lower(coalesce(p.status, 'active')) <> 'archived'
                  and lower(coalesce(c.status, 'active')) <> 'archived'
                order by p.name, c.cohort_name, g.group_name, m.title
            ''')
            rows = cursor.fetchall()
    except DatabaseError as exc:
        raise CurriculumScopeUnavailable from exc

    options = {'programmes': [], 'cohorts': [], 'groups': [], 'modules': []}
    seen = {key: set() for key in options}
    for programme_id, programme_name, cohort_id, cohort_name, group_id, group_name, module_id, module_name in rows:
        programme_id, cohort_id = _clean(programme_id), _clean(cohort_id)
        group_id, module_id = _clean(group_id), _clean(module_id)
        if not all((programme_id, cohort_id, group_id, module_id)):
            continue
        keys = {
            'programmes': programme_id.casefold(),
            'cohorts': cohort_id.casefold(),
            'groups': group_id.casefold(),
            'modules': (group_id.casefold(), module_id.casefold()),
        }
        values = {
            'programmes': {'id': programme_id, 'name': _clean(programme_name)},
            'cohorts': {'id': cohort_id, 'name': _clean(cohort_name), 'programmeId': programme_id},
            'groups': {
                'id': group_id, 'name': _clean(group_name),
                'programmeId': programme_id, 'cohortId': cohort_id,
            },
            'modules': {
                'id': module_id, 'name': _clean(module_name), 'programmeId': programme_id,
                'cohortId': cohort_id, 'groupId': group_id,
            },
        }
        for kind in options:
            if keys[kind] not in seen[kind]:
                seen[kind].add(keys[kind])
                options[kind].append(values[kind])
    return options


def _apply_curriculum_scope(form, payload):
    requested_type = _clean(payload.get('formType', form.form_type or 'general'))
    if requested_type not in FORM_TYPES:
        raise ValueError('Unsupported feedback form type.')
    form.form_type = requested_type
    if requested_type in {'general', 'attendee_feedback', 'post_event', 'event_rsvp', *ALL_REVIEW_FORM_TYPES}:
        form.delivery_scope = 'manual'
        for field in (
            'programme_id', 'programme_name', 'cohort_id', 'cohort_name',
            'group_id', 'group_name', 'module_catalogue_id', 'module_name',
        ):
            setattr(form, field, '')
        return

    requested_scope = _clean(payload.get('deliveryScope', form.delivery_scope))
    if requested_scope == 'manual':
        requested_scope = 'module' if _clean(payload.get('moduleCatalogueId', form.module_catalogue_id)) else 'all_modules'
    if requested_scope not in {'all_modules', 'module'}:
        raise ValueError('Choose whether feedback applies to all modules or one module.')
    form.delivery_scope = requested_scope
    if requested_scope == 'all_modules':
        for field in (
            'programme_id', 'programme_name', 'cohort_id', 'cohort_name',
            'group_id', 'group_name', 'module_catalogue_id', 'module_name',
        ):
            setattr(form, field, '')
        return

    scope_changed = form.pk is None or _curriculum_scope_changed(form, payload)
    if not scope_changed:
        return
    selected = {
        'programmeId': _clean(payload.get('programmeId')),
        'cohortId': _clean(payload.get('cohortId')),
        'groupId': _clean(payload.get('groupId')),
        'moduleCatalogueId': _clean(payload.get('moduleCatalogueId')),
    }
    if not all(selected.values()):
        raise ValueError('Choose a programme, cohort, group, and module for module-scoped feedback.')
    options = _curriculum_scope_options()
    programme = next((item for item in options['programmes'] if _same_identifier(item['id'], selected['programmeId'])), None)
    cohort = next((item for item in options['cohorts'] if _same_identifier(item['id'], selected['cohortId']) and _same_identifier(item['programmeId'], selected['programmeId'])), None)
    group = next((item for item in options['groups'] if _same_identifier(item['id'], selected['groupId']) and _same_identifier(item['cohortId'], selected['cohortId'])), None)
    module = next((item for item in options['modules'] if _same_identifier(item['id'], selected['moduleCatalogueId']) and _same_identifier(item['groupId'], selected['groupId'])), None)
    if not all((programme, cohort, group, module)):
        raise ValueError('The selected curriculum hierarchy is no longer valid. Refresh the options and try again.')
    form.programme_id, form.programme_name = programme['id'], programme['name']
    form.cohort_id, form.cohort_name = cohort['id'], cohort['name']
    form.group_id, form.group_name = group['id'], group['name']
    form.module_catalogue_id, form.module_name = module['id'], module['name']


@require_staff
def curriculum_scope_options(request):
    if request.method != 'GET':
        return json_error('Method not allowed.', status=405)
    try:
        return JsonResponse(_curriculum_scope_options())
    except CurriculumScopeUnavailable:
        return json_error('Curriculum options are temporarily unavailable.', status=503)


def _validated_sections(raw_sections, *, form_type=None, require_scores=False):
    if not isinstance(raw_sections, list) or not raw_sections:
        raise ValueError('Add at least one section.')
    cleaned = []
    for section_index, raw_section in enumerate(raw_sections):
        title = str(raw_section.get('title') or '').strip()
        if not title:
            raise ValueError(f'Section {section_index + 1} needs a title.')
        questions = raw_section.get('questions')
        if not isinstance(questions, list):
            raise ValueError(f'{title} must contain a questions list.')
        draw_count = raw_section.get('questionsPerDelivery')
        if draw_count == '':
            draw_count = None
        if draw_count is not None:
            if form_type != 'post_lecture':
                raise ValueError('Random question selection is available only for Live Sessions Feedback.')
            if type(draw_count) is not int or draw_count < 1 or draw_count > len(questions):
                raise ValueError(f'{title} must draw between 1 and {len(questions)} questions.')
        clean_questions = []
        for question_index, raw_question in enumerate(questions):
            kind = str(raw_question.get('type') or '').strip()
            text = str(raw_question.get('text') or '').strip()
            config = raw_question.get('config') or {}
            if kind not in QUESTION_TYPES:
                raise ValueError(f'Question {question_index + 1} has an unsupported type.')
            if form_type == 'attendee_feedback' and kind == 'photo_upload':
                raise ValueError('Online Event Feedback does not support photo uploads. Choose another question type.')
            if not text:
                raise ValueError(f'Question {question_index + 1} in {title} needs text.')
            if not isinstance(config, dict):
                raise ValueError(f'Question {question_index + 1} has invalid configuration.')
            if kind == 'yes_no_link':
                config = validate_question_link(config)
            if kind in CHOICE_TYPES:
                options = config.get('options')
                if not isinstance(options, list) or len([x for x in options if str(x).strip()]) < 2:
                    raise ValueError(f'Question "{text}" needs at least two options.')
                config['options'] = [str(x).strip() for x in options if str(x).strip()]
            if kind == 'rating':
                maximum = int(config.get('max', 5))
                if maximum not in (5, 10):
                    raise ValueError('Rating scales must be 1–5 or 1–10.')
                config = {**config, 'min': 1, 'max': maximum}
            try:
                validate_analytics_settings(kind, config, require_complete=require_scores)
            except ValueError as exc:
                raise ValueError(f'Question {question_index + 1} in {title}: {exc}') from exc
            clean_questions.append({
                'type': kind, 'text': text, 'required': bool(raw_question.get('required')),
                'helpText': str(raw_question.get('helpText') or '').strip(), 'config': config,
            })
        cleaned.append({
            'title': title,
            'icon': _clean(raw_section.get('icon')) if _clean(raw_section.get('icon')) in SECTION_ICONS else 'ri-file-list-3-line',
            'description': str(raw_section.get('description') or '').strip(),
            'questionsPerDelivery': draw_count,
            'questions': clean_questions,
        })
    return cleaned


def _replace_structure(form, raw_sections):
    sections = _validated_sections(raw_sections, form_type=form.form_type, require_scores=form.status == 'published')
    form.sections.all().delete()
    for section_index, section_data in enumerate(sections):
        section = FeedbackSection.objects.create(
            form=form, title=section_data['title'], icon=section_data['icon'],
            description=section_data['description'],
            questions_per_delivery=section_data['questionsPerDelivery'],
            sort_order=section_index,
        )
        FeedbackQuestion.objects.bulk_create([
            FeedbackQuestion(
                section=section, question_type=q['type'], question_text=q['text'],
                required=q['required'], help_text=q['helpText'], config=q['config'],
                sort_order=question_index,
            )
            for question_index, q in enumerate(section_data['questions'])
        ])


def _validate_published_scoring(form):
    for question in FeedbackQuestion.objects.filter(section__form=form):
        if question.question_type == 'yes_no_link':
            validate_question_link(question.config or {})
        if form.form_type == 'attendee_feedback' and question.question_type == 'photo_upload':
            raise ValueError('Online Event Feedback does not support photo uploads. Choose another question type.')
        try:
            validate_analytics_settings(question.question_type, question.config or {}, require_complete=True)
        except ValueError as exc:
            raise ValueError(f'Complete scoring for "{question.question_text[:100]}": {exc}') from exc


def _apply_metadata(form, payload):
    title = str(payload.get('title', form.title) or '').strip()
    if not title:
        raise ValueError('Form name is required.')
    form.title = title
    form.description = str(payload.get('description', form.description) or '').strip()
    form.instructions = str(payload.get('instructions', form.instructions) or '').strip()
    _apply_curriculum_scope(form, payload)
    if form.form_type in MODULE_FORM_TYPES:
        form.start_date = form.due_date = None
    elif 'startDate' in payload:
        form.start_date = _dt(payload.get('startDate'))
    if form.form_type not in MODULE_FORM_TYPES and 'dueDate' in payload:
        form.due_date = _dt(payload.get('dueDate'))
    if form.start_date and form.due_date and form.due_date < form.start_date:
        raise ValueError('Due date must be after the start date.')
    if 'anonymousResponses' in payload:
        form.anonymous_responses = bool(payload['anonymousResponses'])
    if 'allowSaveContinue' in payload:
        form.allow_save_continue = bool(payload['allowSaveContinue'])
    if 'allowEditAfterSubmission' in payload:
        form.allow_edit_after_submission = bool(payload['allowEditAfterSubmission'])


@require_staff
def forms_collection(request):
    if request.method == 'GET':
        run_sync('module', sync_module_feedback)
        forms = list(_forms_queryset(current_only=True, prefetch=False))
        reporting = form_report_counts(forms, versioned_types=VERSIONED_FORM_TYPES, employer_type=EMPLOYER_REVIEW_FORM_TYPE)
        return JsonResponse({
            'forms': [form_dict(f, reporting=reporting[f.id]) for f in forms],
            'summary': {
                'totalForms': len(forms),
                'publishedForms': sum(f.status == 'published' for f in forms),
                'draftForms': sum(f.status == 'draft' for f in forms),
                'totalResponses': FeedbackResponse.objects.filter(status='completed').count(),
            },
        })
    if request.method != 'POST':
        return json_error('Method not allowed.', status=405)
    payload = json_body(request)
    if payload is None:
        return json_error('Invalid JSON body.')
    try:
        with transaction.atomic():
            form = FeedbackForm(created_by=actor_name(request) or 'Staff')
            _apply_metadata(form, payload)
            form.save()
            _replace_structure(form, payload.get('sections') or [{'title': 'Section 1', 'questions': []}])
        form = _forms_queryset().get(pk=form.pk)
        return JsonResponse({'form': form_dict(form, include_structure=True)}, status=201)
    except ValueError as exc:
        return json_error(str(exc))
    except CurriculumScopeUnavailable:
        return json_error('Curriculum options are temporarily unavailable.', status=503)


@require_staff
def form_detail(request, pk):
    try:
        forms = (_forms_queryset(prefetch=False).prefetch_related('sections__questions')
                 if request.method == 'GET' else _forms_queryset())
        form = forms.get(pk=pk)
    except FeedbackForm.DoesNotExist:
        return json_error('Feedback form not found.', status=404)
    if request.method == 'GET':
        reporting = form_report_counts([form], versioned_types=VERSIONED_FORM_TYPES, employer_type=EMPLOYER_REVIEW_FORM_TYPE)
        return JsonResponse({'form': form_dict(form, include_structure=True, reporting=reporting[form.id])})
    if request.method == 'DELETE':
        if _form_has_history(form):
            return json_error('Forms used by a delivery or response cannot be deleted. Close the form instead.', status=409)
        form.delete()
        return JsonResponse({'ok': True})
    if request.method != 'PATCH':
        return json_error('Method not allowed.', status=405)
    payload = json_body(request)
    if payload is None:
        return json_error('Invalid JSON body.')
    if not form.is_current:
        return json_error('Historical form versions are read-only. Edit the current version instead.', status=409)
    if (form.form_type == 'attendee_feedback' and form.attendee_recipients.exists()
            and payload.get('formType', form.form_type) != form.form_type):
        return json_error('An Online Event Feedback form with an imported roster cannot change type.', status=409)
    if form.form_type in VERSIONED_FORM_TYPES and _form_has_history(form) and payload.get('formType', form.form_type) != form.form_type:
        return json_error('A used versioned feedback template cannot be changed to another form type.', status=409)
    if form.form_type not in VERSIONED_FORM_TYPES and 'sections' in payload and form.responses.exists():
        return json_error('Form structure is locked because a learner has started responding.', status=409)
    if form.form_type not in VERSIONED_FORM_TYPES and _curriculum_scope_changed(form, payload) and form.responses.exists():
        return json_error('The form type and curriculum scope are locked because a learner has started responding.', status=409)
    try:
        with transaction.atomic():
            if form.status == 'published' and 'sections' not in payload:
                _validate_published_scoring(form)
            if form.form_type in VERSIONED_FORM_TYPES and _form_has_history(form):
                previous = form
                previous.is_current = False
                previous.save(update_fields=['is_current', 'updated_at'])
                form = FeedbackForm(
                    title=previous.title, form_type=previous.form_type,
                    delivery_scope=previous.delivery_scope, template_key=previous.template_key,
                    version=previous.version + 1, is_current=True, previous_version=previous,
                    description=previous.description, instructions=previous.instructions,
                    programme_id=previous.programme_id, programme_name=previous.programme_name,
                    cohort_id=previous.cohort_id, cohort_name=previous.cohort_name,
                    group_id=previous.group_id, group_name=previous.group_name,
                    module_catalogue_id=previous.module_catalogue_id, module_name=previous.module_name,
                    status=previous.status, start_date=previous.start_date, due_date=previous.due_date,
                    anonymous_responses=previous.anonymous_responses,
                    allow_save_continue=previous.allow_save_continue,
                    allow_edit_after_submission=previous.allow_edit_after_submission,
                    created_by=actor_name(request) or previous.created_by,
                    published_at=previous.published_at,
                )
                _apply_metadata(form, payload)
                form.save()
                if form.status == 'published' and _post_lecture_publish_conflict(form):
                    raise ValueError('Another current feedback form is already published for this type and delivery scope.')
                if form.status == 'published' and _review_publish_conflict(form):
                    raise ValueError('Another current feedback form is already published for this review type.')
                sections = payload.get('sections')
                if sections is None:
                    sections = [
                        {'title': section.title, 'icon': section.icon,
                         'description': section.description,
                         'questionsPerDelivery': section.questions_per_delivery,
                         'questions': [
                            {'type': question.question_type, 'text': question.question_text,
                             'required': question.required, 'helpText': question.help_text,
                             'config': deepcopy(question.config or {})}
                            for question in section.questions.all()
                        ]}
                        for section in previous.sections.all()
                    ]
                _replace_structure(form, sections)
            else:
                _apply_metadata(form, payload)
                form.save()
                if form.status == 'published' and _post_lecture_publish_conflict(form):
                    raise ValueError('Another current feedback form is already published for this type and delivery scope.')
                if form.status == 'published' and _review_publish_conflict(form):
                    raise ValueError('Another current feedback form is already published for this review type.')
                if 'sections' in payload:
                    _replace_structure(form, payload['sections'])
        form = _forms_queryset().get(pk=form.pk)
        return JsonResponse({'form': form_dict(form, include_structure=True)})
    except ValueError as exc:
        return json_error(str(exc))
    except CurriculumScopeUnavailable:
        return json_error('Curriculum options are temporarily unavailable.', status=503)
    except IntegrityError as exc:
        if _module_scope_conflict(exc):
            return json_error('Another current module feedback form is already published for this type and scope.', status=409)
        raise


@require_staff
def form_versions(request, pk):
    if request.method != 'GET':
        return json_error('Method not allowed.', status=405)
    try:
        form = FeedbackForm.objects.get(pk=pk)
    except FeedbackForm.DoesNotExist:
        return json_error('Feedback form not found.', status=404)
    versions = FeedbackForm.objects.filter(template_key=form.template_key).order_by('-version', '-id')
    return JsonResponse({'versions': [_form_version_dict(item) for item in versions]})


@require_staff
def form_status(request, pk):
    if request.method != 'POST':
        return json_error('Method not allowed.', status=405)
    try:
        form = _forms_queryset().get(pk=pk)
    except FeedbackForm.DoesNotExist:
        return json_error('Feedback form not found.', status=404)
    payload = json_body(request) or {}
    if not form.is_current:
        return json_error('Historical form versions are read-only. Change the current version instead.', status=409)
    status = payload.get('status')
    if status not in {'draft', 'published', 'closed'}:
        return json_error('Invalid form status.')
    if status == 'published':
        if not form.sections.exists() or not FeedbackQuestion.objects.filter(section__form=form).exists():
            return json_error('Add at least one question before publishing.')
        try:
            _validate_published_scoring(form)
        except ValueError as exc:
            return json_error(str(exc))
        if form.form_type in {'post_lecture', *MODULE_FORM_TYPES}:
            if _post_lecture_publish_conflict(form):
                target = 'all modules' if form.delivery_scope == 'all_modules' else form.module_name or form.module_catalogue_id
                return json_error(f'Another current feedback form of this type is already published for {target}.', status=409)
        if form.form_type in ALL_REVIEW_FORM_TYPES and _review_publish_conflict(form):
            return json_error('Another current feedback form is already published for this review type.', status=409)
        form.published_at = form.published_at or timezone.now()
    elif status == 'draft' and form.responses.exists():
        return json_error('A form with responses cannot be returned to draft. Close it instead.', status=409)
    form.status = status
    try:
        with transaction.atomic():
            form.save(update_fields=['status', 'published_at', 'updated_at'])
            if form.form_type in MODULE_FORM_TYPES:
                # Availability belongs to the template family; question
                # versions and saved responses remain immutable.
                FeedbackForm.objects.filter(template_key=form.template_key).exclude(pk=form.pk).update(status=status)
                FeedbackDelivery.objects.filter(
                    form__template_key=form.template_key, status__in=['open', 'closed'],
                ).update(status='open' if status == 'published' else 'closed')
    except IntegrityError as exc:
        if _module_scope_conflict(exc):
            return json_error('Another current module feedback form is already published for this type and scope.', status=409)
        raise
    return JsonResponse({'form': form_dict(form, include_structure=True)})


@require_staff
def form_duplicate(request, pk):
    if request.method != 'POST':
        return json_error('Method not allowed.', status=405)
    try:
        source = _forms_queryset().get(pk=pk)
    except FeedbackForm.DoesNotExist:
        return json_error('Feedback form not found.', status=404)
    payload = {
        'title': f'{source.title} (Copy)', 'description': source.description,
        'formType': source.form_type, 'deliveryScope': source.delivery_scope,
        'programmeId': source.programme_id, 'cohortId': source.cohort_id,
        'groupId': source.group_id, 'moduleCatalogueId': source.module_catalogue_id,
        'instructions': source.instructions, 'anonymousResponses': source.anonymous_responses,
        'allowSaveContinue': source.allow_save_continue,
        'allowEditAfterSubmission': source.allow_edit_after_submission,
        'sections': [
            {'title': s.title, 'icon': s.icon, 'description': s.description,
             'questionsPerDelivery': s.questions_per_delivery, 'questions': [
                {'type': q.question_type, 'text': q.question_text, 'required': q.required,
                 'helpText': q.help_text, 'config': deepcopy(q.config or {})}
                for q in s.questions.all()
            ]} for s in source.sections.all()
        ],
    }
    try:
        with transaction.atomic():
            duplicate = FeedbackForm(created_by=actor_name(request) or 'Staff')
            _apply_metadata(duplicate, payload)
            duplicate.save()
            _replace_structure(duplicate, payload['sections'])
    except (ValueError, CurriculumScopeUnavailable) as exc:
        message = 'Curriculum options are temporarily unavailable.' if isinstance(exc, CurriculumScopeUnavailable) else str(exc)
        return json_error(message, status=503 if isinstance(exc, CurriculumScopeUnavailable) else 400)
    duplicate = _forms_queryset().get(pk=duplicate.pk)
    return JsonResponse({'form': form_dict(duplicate, include_structure=True)}, status=201)


@require_staff
def learner_options(request):
    if request.method != 'GET':
        return json_error('Method not allowed.', status=405)
    search = (request.GET.get('search') or '').strip()
    learners = EnrolmentUser.all_learners.all().order_by('username')
    if search:
        learners = learners.filter(Q(username__icontains=search) | Q(email__icontains=search))
    return JsonResponse({'learners': [
        {'id': str(l.id), 'name': l.username or l.email or f'Learner {l.id}',
         'email': l.email or '', 'programme': l.programme or '', 'cohort': l.cohort or ''}
        for l in learners[:100]
    ]})


@require_staff
def form_assignments(request, pk):
    try:
        form = FeedbackForm.objects.prefetch_related('assignments').get(pk=pk)
    except FeedbackForm.DoesNotExist:
        return json_error('Feedback form not found.', status=404)
    if request.method == 'GET':
        return JsonResponse({'assignments': [assignment_dict(a) for a in form.assignments.all()]})
    if request.method != 'POST':
        return json_error('Method not allowed.', status=405)
    if form.form_type != 'general':
        return json_error('This feedback type is assigned automatically from finalized attendance.', status=409)
    if form.status != 'published':
        return json_error('Only published forms can be assigned.', status=409)
    payload = json_body(request) or {}
    target_type = payload.get('targetType')
    target_ids = payload.get('targetIds') or []
    if target_type == 'all_learners':
        target_ids = [None]
    elif target_type == 'learner':
        if not isinstance(target_ids, list) or not target_ids:
            return json_error('Select at least one learner.')
        existing = set(str(x) for x in EnrolmentUser.all_learners.filter(id__in=target_ids).values_list('id', flat=True))
        if existing != {str(x) for x in target_ids}:
            return json_error('One or more learner IDs are invalid.')
    else:
        return json_error('Unsupported assignment target type.')
    try:
        due_date = _dt(payload.get('dueDate')) if 'dueDate' in payload else form.due_date
    except ValueError as exc:
        return json_error(str(exc))
    created = []
    assigned_by = actor_name(request) or 'Staff'
    with transaction.atomic():
        # Serialize specific and all-learner grants for the same form so their
        # overlap cannot queue a second or historical notice.
        FeedbackForm.objects.select_for_update().only('id').get(pk=form.pk)
        for target_id in target_ids:
            assignment, added = FeedbackAssignment.objects.update_or_create(
                form=form, target_type=target_type, target_id=str(target_id) if target_id is not None else None,
                defaults={'assigned_by': assigned_by, 'due_date': due_date},
            )
            if added:
                queue_general_assignment(assignment)
            created.append(assignment_dict(assignment))
    return JsonResponse({'assignments': created}, status=201)


def assignment_dict(assignment):
    return {
        'id': assignment.id, 'targetType': assignment.target_type,
        'targetId': assignment.target_id, 'assignedBy': assignment.assigned_by,
        'assignedAt': _iso(assignment.assigned_at), 'dueDate': _iso(assignment.due_date),
    }


def _response_review_coaches(responses):
    """Read source reviewer names once for the list's pinned review deliveries."""
    source_ids = set()
    for response in responses:
        if response.form.form_type not in ALL_REVIEW_FORM_TYPES:
            continue
        field = 'employer_review_delivery' if response.form.form_type == EMPLOYER_REVIEW_FORM_TYPE else 'review_delivery'
        delivery = getattr(response, field, None) if getattr(response, f'{field}_id', None) else None
        if delivery is not None:
            source_ids.add(delivery.source_review_id)
    if not source_ids:
        return {}
    with connection.cursor() as cursor:
        cursor.execute('SELECT id, reviewer_name FROM "Learner".reviews WHERE id = ANY(%s)', [sorted(source_ids)])
        return {source_id: str(name or '').strip() for source_id, name in cursor.fetchall()}


def _response_activity(response, review_coaches=None):
    """List-only context from the response's own delivery/recipient, without syncing."""
    kind = response.form.form_type
    activity = {'kind': 'general', 'title': 'General feedback', 'date': None, 'tutorName': ''}
    if kind == 'attendee_feedback':
        activity.update(title=response.form.title)
    delivery = response.delivery if response.delivery_id else None
    if kind == 'post_lecture':
        activity.update(kind='lecture', title=(getattr(delivery, 'session_title', '') or 'Lecture details not recorded'),
                        date=_iso(getattr(delivery, 'starts_at', None)), tutorName=getattr(delivery, 'tutor_name', '') or '')
    elif kind in MODULE_FORM_TYPES:
        activity.update(kind='module', title=getattr(delivery, 'module_name', '') or 'Module details not recorded')
    elif kind in ALL_REVIEW_FORM_TYPES:
        field = 'employer_review_delivery' if kind == EMPLOYER_REVIEW_FORM_TYPE else 'review_delivery'
        review = getattr(response, field, None) if getattr(response, f'{field}_id', None) else None
        activity.update(kind='review', title=(getattr(review, 'review_name', '')
                                             or getattr(review, 'review_type', '') or 'Review details not recorded'),
                        date=_iso(getattr(review, 'completed_at', None)),
                        coachName=(review_coaches or {}).get(getattr(review, 'source_review_id', None), ''))
        if kind == EMPLOYER_REVIEW_FORM_TYPE and not response.form.anonymous_responses:
            activity['relatedLearnerName'] = getattr(review, 'learner_name', '') or ''
    elif kind in {'post_event', 'event_rsvp'}:
        event = None
        if kind == 'post_event' and getattr(response, 'event_recipient_id', None):
            event = response.event_recipient.event
        elif kind == 'event_rsvp' and getattr(response, 'rsvp_recipient_id', None):
            event = response.rsvp_recipient.campaign.event
        activity.update(kind='event', title=getattr(event, 'title', '') or 'Event details not recorded',
                        date=_iso(getattr(event, 'event_date', None)))
        if activity['date'] is None and getattr(event, 'date', ''):
            # Older events store a display date rather than a DateField. Keep
            # that recorded label without inventing/parsing a timestamp.
            activity['dateText'] = event.date
    return activity


def _response_assigned_at(response):
    """Recorded assignment time, independent of activity/response dates."""
    kind = response.form.form_type
    if kind == 'attendee_feedback' and response.event_recipient_id:
        return response.event_recipient.created_at
    if response.delivery_id:
        recipients = response.delivery.response_assignment_recipients
        return next((item.assigned_at for item in recipients
                     if str(item.learner_id) == str(response.learner_id)), None)
    field = 'employer_review_delivery' if kind == EMPLOYER_REVIEW_FORM_TYPE else 'review_delivery'
    if getattr(response, f'{field}_id', None):
        return getattr(getattr(response, field), 'assigned_at', None)
    if kind == 'post_event' and response.event_recipient_id:
        recipient = response.event_recipient
        campaign = next((item for item in recipient.event.response_assignment_campaigns
                         if item.form_id == response.form_id), None)
        # The event roster is shared by forms. Both the recipient and this
        # form's campaign must exist before the form is assigned to the person.
        dates = (recipient.created_at, campaign.created_at if campaign else None)
        return max(dates) if all(dates) else None
    if kind == 'event_rsvp' and response.rsvp_recipient_id:
        return response.rsvp_recipient.created_at
    if kind == 'general':
        dates = [item.assigned_at for item in response.form.response_assignments
                 if item.target_type == 'all_learners' or (
                     item.target_type == 'learner' and str(item.target_id) == str(response.learner_id))]
        return min(dates) if dates else None
    return None


def _response_dict(response, *, include_answers=False, include_activity=False, review_coaches=None):
    anonymous = response.form.anonymous_responses
    anonymous_name = 'Anonymous employer' if response.form.form_type == EMPLOYER_REVIEW_FORM_TYPE else 'Anonymous learner'
    data = {
        'id': response.id, 'formId': response.form_id, 'formTitle': response.form.title,
        'templateKey': str(response.form.template_key),
        'formType': response.form.form_type,
        'learnerId': None if anonymous else response.learner_id,
        'learnerName': anonymous_name if anonymous else response.learner_name,
        'programme': '' if anonymous else response.programme,
        'deliveryId': response.delivery_id,
        'sessionTitle': response.delivery.session_title if response.delivery_id else '',
        'sessionStartsAt': _iso(response.delivery.starts_at) if response.delivery_id else None,
        'tutorName': (response.delivery.tutor_name if response.delivery_id and response.form.form_type == 'post_lecture' else ''),
        'status': response.status, 'startedAt': _iso(response.started_at),
        'updatedAt': _iso(response.updated_at), 'submittedAt': _iso(response.submitted_at),
    }
    if include_activity:
        data['activity'] = _response_activity(response, review_coaches)
        data['assignedAt'] = _iso(_response_assigned_at(response))
    if include_answers:
        by_question = {a.question_id: a.answer for a in response.answers.all()}
        recipient = (FeedbackDeliveryRecipient.objects.filter(
            delivery_id=response.delivery_id, learner_id=response.learner_id,
        ).first() if response.delivery_id else None)
        selected_ids = _selected_delivery_question_ids(response.delivery, recipient, response)
        data['sections'] = [{
            'id': s.id, 'title': s.title,
            'questions': [{**_question_dict(q), 'answer': by_question.get(q.id)} for q in s.questions.all()
                          if selected_ids is None or q.id in selected_ids],
        } for s in response.form.sections.all()]
    return data


@require_staff
def responses_collection(request):
    if request.method != 'GET':
        return json_error('Method not allowed.', status=405)
    from .feedback_insights import submission_period
    try:
        period = submission_period(request.GET.get('submittedFrom'), request.GET.get('submittedTo'))
    except ValueError as error:
        return json_error(str(error), status=400)
    responses = FeedbackResponse.objects.select_related(
        'form', 'delivery', 'review_delivery', 'employer_review_delivery',
        'event_recipient__event', 'rsvp_recipient__campaign__event',
    ).only(
        'id', 'form_id', 'delivery_id', 'review_delivery_id', 'employer_review_delivery_id',
        'event_recipient_id', 'rsvp_recipient_id', 'learner_id', 'learner_name', 'programme',
        'status', 'started_at', 'updated_at', 'submitted_at',
        'form__id', 'form__title', 'form__template_key', 'form__form_type', 'form__anonymous_responses',
        'delivery__id', 'delivery__session_title', 'delivery__starts_at', 'delivery__tutor_name', 'delivery__module_name',
        'review_delivery__id', 'review_delivery__source_review_id', 'review_delivery__review_name',
        'review_delivery__review_type', 'review_delivery__completed_at', 'review_delivery__assigned_at',
        'employer_review_delivery__id', 'employer_review_delivery__source_review_id', 'employer_review_delivery__review_name',
        'employer_review_delivery__review_type', 'employer_review_delivery__completed_at',
        'employer_review_delivery__assigned_at', 'employer_review_delivery__learner_name',
        'event_recipient__id', 'event_recipient__event_id', 'event_recipient__created_at',
        'event_recipient__event__id', 'event_recipient__event__title', 'event_recipient__event__event_date', 'event_recipient__event__date',
        'rsvp_recipient__id', 'rsvp_recipient__created_at', 'rsvp_recipient__campaign_id',
        'rsvp_recipient__campaign__id', 'rsvp_recipient__campaign__event_id',
        'rsvp_recipient__campaign__event__id', 'rsvp_recipient__campaign__event__title',
        'rsvp_recipient__campaign__event__event_date', 'rsvp_recipient__campaign__event__date',
    ).prefetch_related(
        Prefetch('delivery__recipients', queryset=FeedbackDeliveryRecipient.objects.only(
            'delivery_id', 'learner_id', 'assigned_at'), to_attr='response_assignment_recipients'),
        Prefetch('form__assignments', queryset=FeedbackAssignment.objects.only(
            'form_id', 'target_type', 'target_id', 'assigned_at'), to_attr='response_assignments'),
        Prefetch('event_recipient__event__feedback_campaigns', queryset=FeedbackEventCampaign.objects.only(
            'event_id', 'form_id', 'created_at'), to_attr='response_assignment_campaigns'),
    ).order_by('-updated_at')
    template_key = None
    form_id = request.GET.get('formId')
    if form_id:
        if not re.fullmatch(r'[1-9][0-9]{0,17}', form_id):
            return json_error('Invalid feedback form.', status=400)
        if request.GET.get('includeVersions') == '1':
            template_key = FeedbackForm.objects.filter(pk=int(form_id)).values_list('template_key', flat=True).first()
        responses = responses.filter(form__template_key=template_key) if template_key else responses.filter(form_id=form_id)
    if request.GET.get('status'):
        responses = responses.filter(status=request.GET['status'])
    if request.GET.get('learner'):
        responses = responses.filter(learner_name__icontains=request.GET['learner'])
    submitted_from = period.get('submitted_from')
    submitted_until = period.get('submitted_until')
    if submitted_from is not None:
        responses = responses.filter(
            Q(submitted_at__gte=submitted_from)
            | Q(submitted_at__isnull=True, updated_at__gte=submitted_from)
            | Q(submitted_at__isnull=True, updated_at__isnull=True, started_at__gte=submitted_from)
        )
    if submitted_until is not None:
        responses = responses.filter(
            Q(submitted_at__lt=submitted_until)
            | Q(submitted_at__isnull=True, updated_at__lt=submitted_until)
            | Q(submitted_at__isnull=True, updated_at__isnull=True, started_at__lt=submitted_until)
        )
    responses = list(responses)
    review_coaches = _response_review_coaches(responses)
    data = {'responses': [
        _response_dict(r, include_activity=True, review_coaches=review_coaches) for r in responses
    ]}
    if request.GET.get('includeQrResponses') == '1':
        from .qr_feedback import is_missing_qr_storage, response_summaries
        try:
            data['qrResponses'] = response_summaries(
                form_id=form_id, template_key=template_key, status=request.GET.get('status'), respondent=request.GET.get('learner'),
                submitted_from=submitted_from, submitted_until=submitted_until,
            )
        except ProgrammingError as error:
            if not is_missing_qr_storage(error):
                raise
            data['qrResponsesError'] = 'Responses from feedback links are temporarily unavailable.'
    return JsonResponse(data)


@require_staff
def response_detail(request, pk):
    if request.method != 'GET':
        return json_error('Method not allowed.', status=405)
    try:
        response = FeedbackResponse.objects.select_related('form', 'delivery').prefetch_related(
            'answers', 'form__sections__questions',
        ).get(pk=pk)
    except FeedbackResponse.DoesNotExist:
        return json_error('Feedback response not found.', status=404)
    return JsonResponse({'response': _response_dict(response, include_answers=True)})


def _feedback_response_score(response):
    selected_ids = None
    delivery_id = getattr(response, 'delivery_id', None)
    delivery = getattr(response, 'delivery', None) if delivery_id is not None else None
    if delivery is not None:
        recipient = FeedbackDeliveryRecipient.objects.filter(
            delivery_id=delivery_id, learner_id=response.learner_id,
        ).first()
        selected_ids = _selected_delivery_question_ids(delivery, recipient, response)
    weighted = []
    for answer in FeedbackAnswer.objects.filter(response=response).select_related('question'):
        question = answer.question
        if selected_ids is not None and question.id not in selected_ids:
            continue
        settings = analytics_settings(question.question_type, question.config or {})
        if not settings['includeInOverall']:
            continue
        score = answer_score(question.question_type, question.config or {}, answer.answer)
        if score is not None:
            weighted.append((score, IMPORTANCE_WEIGHTS.get(settings['importance'], 2)))
    weight = sum(item[1] for item in weighted)
    return sum(score * importance for score, importance in weighted) / weight if weight else None


def quality_ticket_classification(response):
    """Score band of a completed response, or None for drafts."""
    if not isinstance(response, FeedbackResponse) or response.status != 'completed':
        return None
    return score_classification(_feedback_response_score(response))


def ensure_quality_ticket_for_response(response, *, actor='Feedback automation'):
    """Open one idempotent Quality Team ticket for submitted Neutral/Negative feedback."""
    if not isinstance(response, FeedbackResponse) or _quality_is_test_form(response.form):
        return None
    classification = quality_ticket_classification(response)
    if classification not in {'negative', 'neutral'}:
        return None
    if 'assistant_conversations' not in connections.databases:
        raise support_tickets.TicketError('The technicalsupport database connection is not configured.', 503)
    anonymous = bool(response.form.anonymous_responses)
    # Employer reviews are linked to the apprentice's learner_id; they must never
    # become a ticket the apprentice owns and can read.
    general = (anonymous or not str(response.learner_id or '').isdecimal()
               or not _quality_respondent_is_learner(response))
    learner_account = None if general else account_for_subject('learner', int(str(response.learner_id)))
    general = general or learner_account is None
    context = (response.form.title if anonymous else
               getattr(response.delivery, 'session_title', '') or getattr(response.delivery, 'module_name', '') or response.form.title)
    ticket_id = _quality_ticket_id(response.id)
    ticket = {
        'title': f'Quality review: {context}'[:200],
        'description': (
            f'{classification.title()} feedback response #{response.id} requires Quality Team review.\n\n'
            f'Feedback form: {response.form.title}\n'
            f'Respondent: {"Anonymous respondent" if anonymous else response.learner_name or "Respondent"}\n'
            f'Context: {context}\n'
            f'Response submitted: {response.submitted_at.isoformat() if response.submitted_at else "Unknown"}'
        ),
        'category': 'Learning Support',
        'priority': 'high',
    }
    if general:
        from .quality_ticket_automation import create_general_ticket
        return create_general_ticket(response, ticket={'id': str(ticket_id), **ticket}, actor=actor)
    return support_tickets.create_staff_ticket(
        learner_account=learner_account,
        ticket={'id': str(ticket_id), **ticket},
        actor_name=actor,
    )


@_require_access(_ACCESS_CURRICULUM)
def response_quality_ticket(request, pk):
    """Create or retrieve the Quality Team ticket for Neutral/Negative feedback.

    Explicit, Quality-only escalation. Dashboards read ticket states through the
    batched quality-ticket collection and never call this to create tickets.
    """
    if request.method not in {'GET', 'POST'}:
        return json_error('Method not allowed.', status=405)
    try:
        response = FeedbackResponse.objects.select_related('form', 'delivery').get(pk=pk)
    except FeedbackResponse.DoesNotExist:
        return json_error('Feedback response not found.', status=404)
    if request.method == 'GET':
        try:
            current_status = support_tickets.assistant_conversations.ticket_status(
                ticket_id=str(_quality_ticket_id(response.id)),
            )
        except support_tickets.assistant_conversations.AssistantConversationSyncError as exc:
            return json_error(str(exc), status=503)
        if not current_status:
            return json_error('Quality ticket not found.', status=404)
        return JsonResponse({'ticket': {
            'id': str(_quality_ticket_id(response.id)),
            'assignedTeam': 'Quality Team',
            'status': current_status,
        }})
    if _quality_is_test_form(response.form):
        return json_error('Test forms do not create Quality tickets.', status=409)
    try:
        saved = ensure_quality_ticket_for_response(response, actor=actor_name(request) or 'Quality reviewer')
    except support_tickets.TicketError as exc:
        return json_error(str(exc), status=exc.status)
    except DatabaseError:
        logger.warning('Quality ticket escalation unavailable for feedback response %s.', response.id)
        return json_error('Quality tickets are unavailable. Please retry.', status=503)
    if saved is None:
        return json_error('Only Neutral or Negative completed feedback can be escalated.', status=409)
    current_status = None
    try:
        current_status = support_tickets.assistant_conversations.ticket_status(ticket_id=saved['id'])
    except support_tickets.assistant_conversations.AssistantConversationSyncError as exc:
        # Ticket creation already succeeded. Keep the local result visible and
        # let the next dashboard refresh retry the status read.
        logger.warning('Could not read Quality Team ticket status for feedback response %s: %s', response.id, exc)
    public = support_tickets.public_ticket(saved)
    if current_status:
        public['status'] = current_status
    return JsonResponse({'ticket': public}, status=201)


@require_staff
def analytics(request):
    if request.method != 'GET':
        return json_error('Method not allowed.', status=405)
    run_sync('module', sync_module_feedback)
    form_id = request.GET.get('formId')
    form_type = request.GET.get('formType')
    if form_type and form_type not in FORM_TYPES:
        return json_error('Unknown feedback form type.', status=400)
    forms = _forms_queryset(current_only=True, prefetch=False)
    if form_type:
        forms = forms.filter(form_type=form_type)
    family_ids = None
    if form_id:
        forms = forms.filter(pk=form_id)
        selected = forms.first()
        if selected and selected.form_type in {'post_lecture', *MODULE_FORM_TYPES}:
            family_ids = FeedbackForm.objects.filter(template_key=selected.template_key).values_list('id', flat=True)
        else:
            family_ids = [form_id]
    elif form_type:
        template_keys = forms.values_list('template_key', flat=True)
        family_ids = FeedbackForm.objects.filter(template_key__in=template_keys).values_list('id', flat=True)
    forms = list(forms)
    reporting = form_report_counts(forms, versioned_types=VERSIONED_FORM_TYPES, employer_type=EMPLOYER_REVIEW_FORM_TYPE)
    assigned = sum(row['assigned'] for row in reporting.values())
    responses = FeedbackResponse.objects.all()
    if family_ids is not None:
        responses = responses.filter(form_id__in=family_ids)
    in_progress = responses.filter(status='in_progress').count()
    completed = responses.filter(status='completed').count()
    rating_questions = FeedbackQuestion.objects.filter(question_type='rating')
    if family_ids is not None:
        rating_questions = rating_questions.filter(section__form_id__in=family_ids)
    rating_questions = list(rating_questions)
    rating_answers = {}
    for question_id, value in FeedbackAnswer.objects.filter(
        question_id__in=[question.id for question in rating_questions], response__status='completed',
    ).values_list('question_id', 'answer'):
        rating_answers.setdefault(question_id, []).append(value)
    ratings = []
    for question in rating_questions:
        values = rating_answers.get(question.id, [])
        numeric = [float(v) for v in values if isinstance(v, (int, float))]
        if numeric:
            config = question.config or {}
            ratings.append({
                'questionId': question.id, 'question': question.question_text,
                'average': round(sum(numeric) / len(numeric), 2), 'responses': len(numeric),
                'min': config.get('min', 1), 'max': config.get('max', 5),
            })
    return JsonResponse({'analytics': {
        'totalAssigned': assigned, 'notStarted': max(assigned - in_progress - completed, 0),
        'inProgress': in_progress, 'completed': completed,
        'completionRate': round((completed / assigned * 100), 1) if assigned else 0,
        'ratingAverages': ratings,
        **question_analytics(family_ids),
        'lectures': lecture_analytics_options(family_ids),
    }})


@require_staff
def insights_dashboard(request):
    """Independent, read-only insights. Never sync attendance or initialize a draw."""
    if request.method != 'GET':
        return json_error('Method not allowed.', status=405)
    from .feedback_analytics import dashboard_forms, dashboard_groups, dashboard_modules
    from .feedback_insights import submission_period
    kind = request.GET.get('formType')
    form_id = request.GET.get('formId')
    classification = request.GET.get('classification')
    group = request.GET.get('groupId')
    module = request.GET.get('moduleId')
    if kind and kind not in FORM_TYPES:
        if (not re.fullmatch(r'[A-Za-z0-9_]{1,40}', kind)
                or not FeedbackForm.objects.filter(form_type=kind).exclude(
                    title__iregex=QUALITY_DASHBOARD_HIDDEN_FORM_TITLE_PATTERN).exists()):
            return json_error('Unknown feedback form type.', status=400)
    if form_id and (not form_id.isdecimal() or int(form_id) < 1):
        return json_error('Invalid feedback form.', status=400)
    if classification and classification not in {'positive', 'neutral', 'negative', 'unscored'}:
        return json_error('Unknown response classification.', status=400)
    if group and (len(group) > 255 or any(ord(character) < 32 for character in group)):
        return json_error('Invalid feedback group.', status=400)
    if module and (len(module) > 255 or any(ord(character) < 32 for character in module)):
        return json_error('Invalid feedback module.', status=400)
    try:
        period = submission_period(request.GET.get('submittedFrom'), request.GET.get('submittedTo'))
    except ValueError as error:
        return json_error(str(error), status=400)
    if form_id:
        selected = FeedbackForm.objects.filter(pk=int(form_id)).first()
        if not selected or re.search(QUALITY_DASHBOARD_HIDDEN_FORM_TITLE_PATTERN, selected.title, re.IGNORECASE) or (kind and selected.form_type != kind):
            return json_error('Feedback form is not available in this report.', status=400)
        family_ids = list(FeedbackForm.objects.filter(template_key=selected.template_key).values_list('id', flat=True))
    else:
        family_ids = list(FeedbackForm.objects.filter(form_type=kind).values_list('id', flat=True)) if kind else None
    if request.GET.get('classificationsOnly') == '1':
        analytics = question_analytics(
            family_ids, group_id=group, module_id=module, classification=classification,
            classifications_only=True, **period,
            excluded_form_title_pattern=QUALITY_DASHBOARD_HIDDEN_FORM_TITLE_PATTERN,
        )
        if request.GET.get('includeForms') == '1':
            # The ticket workspace needs filter choices, but no charts or assignment coverage.
            analytics['forms'] = dashboard_forms(excluded_form_title_pattern=QUALITY_DASHBOARD_HIDDEN_FORM_TITLE_PATTERN)
            analytics['groups'] = dashboard_groups(family_ids, excluded_form_title_pattern=QUALITY_DASHBOARD_HIDDEN_FORM_TITLE_PATTERN)
        return JsonResponse({'analytics': analytics})
    return JsonResponse({'analytics': {
        **question_analytics(family_ids, group_id=group, classification=classification, dashboard=True,
                             **({'module_id': module} if module else {}), **period,
                             excluded_form_title_pattern=QUALITY_DASHBOARD_HIDDEN_FORM_TITLE_PATTERN),
        'groups': dashboard_groups(family_ids, excluded_form_title_pattern=QUALITY_DASHBOARD_HIDDEN_FORM_TITLE_PATTERN),
        'modules': dashboard_modules(family_ids, group_id=group, excluded_form_title_pattern=QUALITY_DASHBOARD_HIDDEN_FORM_TITLE_PATTERN),
        **({'forms': dashboard_forms(excluded_form_title_pattern=QUALITY_DASHBOARD_HIDDEN_FORM_TITLE_PATTERN)}
           if request.GET.get('includeForms') == '1' else {}),
    }})


@require_staff
def question_analytics_detail(request):
    """Table-only reporting filters: deliberately no sync or write helpers."""
    if request.method != 'GET':
        return json_error('Method not allowed.', status=405)
    from .feedback_insights import submission_period
    try:
        period = submission_period(request.GET.get('submittedFrom'), request.GET.get('submittedTo'))
    except ValueError as error:
        return json_error(str(error), status=400)
    form_type = request.GET.get('formType')
    if form_type and form_type not in FORM_TYPES:
        return json_error('Unknown feedback form type.', status=400)
    identifiers = {}
    for name in ('formId', 'deliveryId'):
        raw = request.GET.get(name)
        if raw:
            if not raw.isascii() or not raw.isdecimal() or len(raw) > 19 or not 0 < int(raw) <= 9223372036854775807:
                return json_error(f'{name} must be a positive record ID.', status=400)
            identifiers[name] = int(raw)
    forms = _forms_queryset(current_only=True)
    if form_type:
        forms = forms.filter(form_type=form_type)
    family_ids = None
    if identifiers.get('formId'):
        selected = forms.filter(pk=identifiers['formId']).first()
        if selected is None:
            return json_error('Feedback form not found.', status=404)
        family_ids = (FeedbackForm.objects.filter(template_key=selected.template_key).values_list('id', flat=True)
                      if selected.form_type in {'post_lecture', *MODULE_FORM_TYPES} else [selected.id])
    elif form_type:
        family_ids = FeedbackForm.objects.filter(template_key__in=forms.values_list('template_key', flat=True)).values_list('id', flat=True)
    lectures = lecture_analytics_options(family_ids)
    module_id = request.GET.get('moduleId')
    available = [lecture for lecture in lectures if not module_id or lecture['moduleId'] == module_id]
    delivery_id = identifiers.get('deliveryId')
    if delivery_id is not None and not any(lecture['deliveryId'] == delivery_id for lecture in available):
        return json_error('Lecture not found in the selected feedback scope.', status=404)
    delivery_ids = [delivery_id] if delivery_id is not None else [lecture['deliveryId'] for lecture in available] if module_id else None
    return JsonResponse({'analytics': {
        **question_analytics(family_ids, delivery_ids=delivery_ids, **period),
    }})


def _assignment_for(form, learner_id):
    return form.assignments.filter(
        Q(target_type='all_learners') | Q(target_type='learner', target_id=str(learner_id)),
    ).order_by('assigned_at').first()


def _sync_review_feedback_deliveries(learner_id):
    return sync_review_feedback(learner_id)


def learner_forms(request):
    started = perf_counter()
    lecture_only = _learner_feedback_lecture_only(request)
    learner_id, error = learner_read_scope(request)
    if error:
        return error
    if request.method != 'GET':
        return json_error('Method not allowed.', status=405)
    if not learner_id:
        return json_error('Choose a learner to preview feedback.', status=400)
    if _learner_feedback_disabled(request):
        return JsonResponse({'forms': []})
    learner_id = str(learner_id)
    now = timezone.now()
    items = []
    accessible_modules = None

    def sync_learner_modules(member_id):
        # Keep eligibility local to this request. A throttled sync or one
        # without templates still needs the normal access check below.
        nonlocal accessible_modules
        accessible_modules = sync_module_feedback(member_id)

    if not lecture_only:
        scope_ready = perf_counter()
        run_sync('module', sync_learner_modules, learner_id)
        modules_ready = perf_counter()
        run_sync('review', _sync_review_feedback_deliveries, learner_id)
        reviews_ready = perf_counter()
        # Match _assignment_for's earliest applicable assignment in one read.
        # The list needs neither the question bank nor other learners' responses.
        assignments = FeedbackAssignment.objects.select_related('form').filter(
            Q(target_type='all_learners') | Q(target_type='learner', target_id=learner_id),
            Q(form__start_date__isnull=True) | Q(form__start_date__lte=now),
            form__status='published', form__form_type='general',
        ).only(
            'assigned_at', 'due_date', 'form__title', 'form__description', 'form__due_date',
        ).order_by('-form__updated_at', 'assigned_at', 'pk')
        first_assignments = {}
        for assignment in assignments:
            first_assignments.setdefault(assignment.form_id, assignment)
        responses = {r.form_id: r for r in FeedbackResponse.objects.filter(
            learner_id=learner_id, form_id__in=first_assignments, delivery__isnull=True, event_recipient__isnull=True,
            rsvp_recipient__isnull=True, review_delivery__isnull=True,
        )}
        for assignment in first_assignments.values():
            form = assignment.form
            response = responses.get(form.id)
            items.append({
                'id': form.id, 'deliveryId': None, 'eventRecipientId': None,
                'formType': 'general', 'moduleName': '',
                'title': form.title, 'description': form.description,
                'sessionTitle': '', 'sessionStartsAt': None,
                'assignedAt': _iso(assignment.assigned_at),
                'dueDate': _iso(assignment.due_date or form.due_date),
                'status': 'completed' if response and response.status == 'completed' else ('in_progress' if response else 'not_started'),
                'responseId': response.id if response else None,
            })
    # Each delivery has at most one response per learner. Keep the learner
    # condition on the LEFT JOIN so unanswered requests stay in the list.
    recipients = FeedbackDeliveryRecipient.objects.select_related('delivery__form').filter(
        learner_id=learner_id, revoked_at__isnull=True,
        delivery__status='open',
        delivery__form__status='published',
        delivery__form__form_type__in=['post_lecture'] if lecture_only else ['post_lecture', *MODULE_FORM_TYPES],
    ).filter(
        (Q(delivery__form__start_date__isnull=True) | Q(delivery__form__start_date__lte=now))
        & (Q(delivery__form__form_type='post_lecture', delivery__available_at__lte=now)
           | Q(delivery__form__form_type__in=MODULE_FORM_TYPES, available_at__lte=now)),
    ).only(
        'assigned_at', 'due_date', 'available_at', 'public_claimed_at', 'delivery__attendance_source',
        'delivery__starts_at', 'delivery__module_catalogue_id', 'delivery__module_name', 'delivery__session_title',
        'delivery__form__form_type', 'delivery__form__created_at', 'delivery__form__module_name',
        'delivery__form__title', 'delivery__form__description', 'delivery__form__due_date',
    ).alias(
        own_response=FilteredRelation('delivery__responses', condition=Q(delivery__responses__learner_id=learner_id)),
    ).annotate(
        response_id=F('own_response__id'), response_status=F('own_response__status'),
    ).order_by('-delivery__available_at', '-assigned_at')
    for recipient in recipients:
        delivery, form = recipient.delivery, recipient.delivery.form
        if form.form_type == 'post_lecture' and getattr(delivery, 'attendance_source', '') == QR_SCHEDULE_SOURCE:
            continue
        if form.form_type == 'post_lecture' and not lecture_after_form_creation(form, delivery.starts_at):
            continue
        if form.form_type == 'post_lecture' and getattr(recipient, 'public_claimed_at', None) is not None:
            if accessible_modules is None:
                accessible_modules = assigned_active_module_ids(learner_id)
            if delivery.module_catalogue_id not in accessible_modules:
                continue
        if form.form_type in MODULE_FORM_TYPES:
            if accessible_modules is None:
                accessible_modules = assigned_active_module_ids(learner_id)
            if delivery.module_catalogue_id not in accessible_modules:
                continue
        items.append({
            'id': form.id, 'deliveryId': delivery.id,
            'formType': form.form_type,
            'moduleName': delivery.module_name or form.module_name or '',
            'title': form.title, 'description': form.description,
            'sessionTitle': delivery.session_title,
            'sessionStartsAt': _iso(recipient.available_at if form.form_type in MODULE_FORM_TYPES else delivery.starts_at),
            'assignedAt': _iso(recipient.assigned_at),
            'dueDate': None if form.form_type in MODULE_FORM_TYPES else _iso(recipient.due_date or form.due_date),
            'status': recipient.response_status or 'not_started',
            'responseId': recipient.response_id,
            'eventRecipientId': None,
        })
    if lecture_only:
        return JsonResponse({'forms': items})
    review_deliveries = FeedbackReviewDelivery.objects.select_related('form').filter(
        learner_id=learner_id, form__status='published',
    ).filter(
        Q(form__start_date__isnull=True) | Q(form__start_date__lte=now),
    ).only(
        'review_name', 'review_type', 'completed_at', 'assigned_at', 'form__form_type',
        'form__title', 'form__description', 'form__due_date',
    ).alias(
        own_response=FilteredRelation('responses', condition=Q(responses__learner_id=learner_id)),
    ).annotate(
        response_id=F('own_response__id'), response_status=F('own_response__status'),
    ).order_by('-completed_at', '-assigned_at')
    for review_delivery in review_deliveries:
        form = review_delivery.form
        items.append({
            'id': form.id, 'deliveryId': None,
            'reviewDeliveryId': review_delivery.id, 'eventRecipientId': None,
            'formType': form.form_type, 'moduleName': '',
            'title': form.title, 'description': form.description,
            'sessionTitle': review_delivery.review_name or review_delivery.review_type,
            'sessionStartsAt': _iso(review_delivery.completed_at),
            'assignedAt': _iso(review_delivery.assigned_at),
            'dueDate': _iso(form.due_date),
            'status': review_delivery.response_status or 'not_started',
            'responseId': review_delivery.response_id,
        })
    open_campaigns = FeedbackEventCampaign.objects.select_related('form').filter(
        status='open', form__status='published', form__form_type='post_event',
    ).only('event_id', 'created_at', 'form__title', 'form__description', 'form__due_date').order_by('form__title', 'form_id')
    event_recipients = FeedbackEventRecipient.objects.select_related('event').filter(
        learner_id=learner_id, revoked_at__isnull=True,
        # Preparing an event roster is enough to assign its forms to an
        # authenticated learner. Only guests need the later email-publish step.
        invite_status__in=['pending', 'sent'],
        event__feedback_campaigns__status='open',
        event__feedback_campaigns__form__status='published',
        event__feedback_campaigns__form__form_type='post_event',
    ).only(
        'event__title', 'invitation_sent_at', 'updated_at', 'invite_status', 'created_at',
    ).distinct().order_by('-invitation_sent_at', '-updated_at').prefetch_related(
        Prefetch('event__feedback_campaigns', queryset=open_campaigns, to_attr='open_feedback_campaigns'),
        Prefetch('responses', queryset=FeedbackResponse.objects.filter(learner_id=learner_id), to_attr='learner_responses'),
    )
    for recipient in event_recipients:
        responses = {response.form_id: response for response in recipient.learner_responses}
        for campaign in recipient.event.open_feedback_campaigns:
            form = campaign.form
            response = responses.get(form.id)
            items.append({
                'id': form.id,
                'deliveryId': None,
                'eventRecipientId': recipient.id,
                'formType': 'post_event',
                'moduleName': '',
                'title': form.title,
                'description': form.description,
                'sessionTitle': recipient.event.title,
                'sessionStartsAt': None,
                'assignedAt': _iso(recipient.invitation_sent_at or recipient.updated_at),
                'eventAssignment': {
                    'confirmed': recipient.invite_status == 'sent',
                    'assignedAt': _iso(max(campaign.created_at, recipient.created_at)),
                },
                'dueDate': _iso(form.due_date),
                'status': 'completed' if response and response.status == 'completed' else ('in_progress' if response else 'not_started'),
                'responseId': response.id if response else None,
            })
    # These sources are queried independently. Keep newly assigned work at the
    # top instead of appending a new event below an older feedback backlog.
    attendee_recipients = list(FeedbackEventRecipient.objects.select_related('form').filter(
        learner_id=learner_id, revoked_at__isnull=True, form__form_type='attendee_feedback',
        form__status='published', form__is_current=True,
    ).filter(Q(form__start_date__isnull=True) | Q(form__start_date__lte=now)).only(
        'created_at', 'form__form_type', 'form__title', 'form__description', 'form__due_date',
    ))
    attendee_responses = {row.event_recipient_id: row for row in FeedbackResponse.objects.filter(
        learner_id=learner_id, form__form_type='attendee_feedback',
        event_recipient_id__in=[recipient.pk for recipient in attendee_recipients],
    )}
    for recipient in attendee_recipients:
        form, response = recipient.form, attendee_responses.get(recipient.id)
        items.append({
            'id': form.id, 'deliveryId': None, 'eventRecipientId': recipient.id,
            'formType': form.form_type, 'moduleName': '', 'title': form.title, 'description': form.description,
            'sessionTitle': '', 'sessionStartsAt': None, 'assignedAt': _iso(recipient.created_at),
            'dueDate': _iso(form.due_date), 'status': response.status if response else 'not_started',
            'responseId': response.id if response else None,
        })
    items.sort(key=lambda item: item.get('assignedAt') or '', reverse=True)
    response = JsonResponse({'forms': items})
    if settings.DEBUG:
        finished = perf_counter()
        total_ms = (finished - started) * 1000
        if total_ms >= settings.SLOW_REQUEST_THRESHOLD_MS:
            logger.info(
                'Slow learner feedback total_ms=%.0f scope_ms=%.0f modules_ms=%.0f reviews_ms=%.0f list_ms=%.0f',
                total_ms, (scope_ready - started) * 1000, (modules_ready - scope_ready) * 1000,
                (reviews_ready - modules_ready) * 1000, (finished - reviews_ready) * 1000,
            )
    return response


def _form_recipient_rows(form):
    """Return staff-visible recipients with a type-neutral assignment context."""
    family_ids = [form.id]
    if form.form_type in VERSIONED_FORM_TYPES:
        family_ids = list(FeedbackForm.objects.filter(
            template_key=form.template_key,
        ).values_list('id', flat=True))

    delivery_recipients = list(FeedbackDeliveryRecipient.objects.select_related(
        'delivery__form',
    ).filter(
        delivery__form_id__in=family_ids, revoked_at__isnull=True,
    ).order_by('-assigned_at', '-id'))
    manual_assignments = list(FeedbackAssignment.objects.filter(
        form_id__in=family_ids,
    ).order_by('-assigned_at', '-id'))
    event_recipients = []
    if form.form_type == 'post_event':
        event_recipients = list(FeedbackEventRecipient.objects.select_related(
            'event',
        ).filter(
            event__feedback_campaigns__form_id__in=family_ids,
            event__feedback_campaigns__status='open',
            revoked_at__isnull=True,
        ).distinct().order_by('-invitation_sent_at', '-updated_at', '-id'))
    elif form.form_type == 'attendee_feedback':
        event_recipients = list(form.attendee_recipients.filter(revoked_at__isnull=True).order_by('-created_at', '-id'))
    rsvp_recipients = []
    if form.form_type == 'event_rsvp':
        rsvp_recipients = list(EventRsvpRecipient.objects.select_related('campaign__event').filter(
            campaign__form=form, campaign__status='open', revoked_at__isnull=True,
        ).order_by('-created_at', '-id'))
    review_deliveries = []
    if form.form_type in ALL_REVIEW_FORM_TYPES:
        review_model = FeedbackEmployerReviewDelivery if form.form_type == EMPLOYER_REVIEW_FORM_TYPE else FeedbackReviewDelivery
        review_deliveries = list(review_model.objects.select_related('form').filter(
            form_id__in=family_ids,
        ).order_by('-completed_at', '-id'))

    learner_ids = {str(item.learner_id) for item in delivery_recipients}
    learner_ids.update(str(item.target_id) for item in manual_assignments if item.target_id)
    learner_ids.update(str(item.learner_id) for item in event_recipients if item.learner_id)
    learner_ids.update(str(item.learner_id) for item in rsvp_recipients if item.learner_id)
    learner_ids.update(str(item.learner_id) for item in review_deliveries)
    all_assignment = next((item for item in manual_assignments if item.target_type == 'all_learners'), None)
    # Created_users contains many large JSON/document columns.  The recipient
    # report only needs these four scalar fields; selecting the full model for
    # a busy lecture form can exceed the database statement timeout.
    learners_query = EnrolmentUser.all_learners.only('id', 'username', 'email', 'programme')
    if all_assignment is None:
        learners_query = learners_query.filter(id__in=learner_ids)
    learners = {str(item.id): item for item in learners_query}

    responses = list(FeedbackResponse.objects.filter(form_id__in=family_ids))
    delivery_status = {
        (item.delivery_id, str(item.learner_id)): item.status
        for item in responses if item.delivery_id is not None
    }
    manual_status = {
        str(item.learner_id): item.status
        for item in responses
        if item.delivery_id is None and getattr(item, 'event_recipient_id', None) is None
        and getattr(item, 'review_delivery_id', None) is None
    }
    event_status = {
        (item.form_id, item.event_recipient_id): item.status
        for item in responses if getattr(item, 'event_recipient_id', None) is not None
    }
    review_response_field = 'employer_review_delivery_id' if form.form_type == EMPLOYER_REVIEW_FORM_TYPE else 'review_delivery_id'
    review_status = {getattr(item, review_response_field): item.status
                     for item in responses if getattr(item, review_response_field, None) is not None}
    rows = []
    for recipient in delivery_recipients:
        learner_id = str(recipient.learner_id)
        learner = learners.get(learner_id)
        delivery = recipient.delivery
        is_module = delivery.form.form_type in MODULE_FORM_TYPES
        rows.append({
            'key': f'delivery-{delivery.id}-{learner_id}',
            'deliveryId': delivery.id,
            'occurrenceKey': delivery.occurrence_key,
            'learnerId': learner_id,
            'learnerName': recipient.learner_name or getattr(learner, 'username', '') or getattr(learner, 'email', '') or f'Learner {learner_id}',
            'email': getattr(learner, 'email', '') or '',
            'programme': recipient.programme or getattr(learner, 'programme', '') or '',
            'source': 'module_assignment' if is_module else 'attendance',
            'sourceKey': f'module:{delivery.id}' if is_module else f'lecture:{delivery.id}',
            'sourceType': 'module' if is_module else 'lecture',
            'sourceLabel': MODULE_FORM_TYPES[delivery.form.form_type] if is_module else 'Lecture attendance',
            'sourceTitle': delivery.session_title,
            'sourceSubtitle': delivery.module_name,
            'sourceStartsAt': _iso(recipient.available_at if is_module else delivery.starts_at),
            'programmeId': delivery.programme_id,
            'programmeName': delivery.programme_name,
            'cohortId': delivery.cohort_id,
            'cohortName': delivery.cohort_name,
            'groupId': delivery.group_id,
            'groupName': delivery.group_name,
            'moduleCatalogueId': delivery.module_catalogue_id,
            'sessionTitle': delivery.session_title,
            'sessionStartsAt': _iso(recipient.available_at if is_module else delivery.starts_at),
            'moduleName': delivery.module_name,
            'assignedAt': _iso(recipient.assigned_at),
            'dueDate': None if is_module else _iso(recipient.due_date),
            'responseStatus': delivery_status.get((delivery.id, learner_id), 'not_started'),
            'formVersion': delivery.form.version,
            '_assignmentEmailKey': ('delivery', recipient.pk, delivery.form_id, learner_id),
        })

    manual_by_learner = {}
    for assignment in manual_assignments:
        if assignment.target_type == 'all_learners':
            for learner_id, learner in learners.items():
                manual_by_learner.setdefault(learner_id, (learner, assignment))
        elif assignment.target_id:
            learner_id = str(assignment.target_id)
            learner = learners.get(learner_id)
            if learner:
                manual_by_learner.setdefault(learner_id, (learner, assignment))
    for learner_id, (learner, assignment) in manual_by_learner.items():
        rows.append({
            'key': f'manual-{form.id}-{learner_id}',
            'deliveryId': None, 'occurrenceKey': '',
            'learnerId': learner_id,
            'learnerName': learner.username or learner.email or f'Learner {learner_id}',
            'email': learner.email or '',
            'programme': learner.programme or '',
            'source': 'manual',
            'sourceKey': 'manual',
            'sourceType': 'manual',
            'sourceLabel': 'Manual assignment',
            'sourceTitle': 'Manual assignment',
            'sourceSubtitle': '',
            'sourceStartsAt': None,
            'sessionTitle': '', 'sessionStartsAt': None, 'moduleName': '',
            'assignedAt': _iso(assignment.assigned_at),
            'dueDate': _iso(assignment.due_date or form.due_date),
            'responseStatus': manual_status.get(learner_id, 'not_started'),
            'formVersion': form.version,
            '_assignmentEmailKey': ('general', assignment.form_id, assignment.form_id, learner_id),
        })
    for recipient in event_recipients:
        learner_id = str(recipient.learner_id or '')
        learner = learners.get(learner_id)
        event = recipient.event
        row = {
            'key': f'event-{event.id}-{recipient.id}' if event else f'attendee-{recipient.id}',
            'deliveryId': None, 'occurrenceKey': '',
            'learnerId': learner_id,
            'learnerName': recipient.attendee_name,
            'email': recipient.attendee_email,
            'programme': getattr(learner, 'programme', '') or '',
            'source': 'event_attendance',
            'sourceKey': f'event:{event.id}' if event else 'attendee_import',
            'sourceType': 'event',
            'sourceLabel': 'Event attendance' if event else 'Imported attendees',
            'sourceTitle': event.title if event else form.title,
            'sourceSubtitle': event.location if event else recipient.organization,
            'sourceStartsAt': _iso(event.event_date) if event else None,
            # Legacy lecture fields remain present while callers migrate to
            # the neutral source fields above.
            'sessionTitle': event.title if event else '', 'sessionStartsAt': None, 'moduleName': '',
            'assignedAt': _iso(recipient.invitation_sent_at or recipient.updated_at),
            'dueDate': _iso(form.due_date),
            'responseStatus': event_status.get((form.id, recipient.id), 'not_started'),
            'formVersion': form.version,
            'recipientType': 'learner' if learner_id else 'guest',
        }
        if learner_id:
            # Learner rows use the LMS assignment path. On these rows the
            # legacy invitation state can mean LMS access was enabled.
            row['_assignmentEmailKey'] = ('event' if event else 'attendee', recipient.pk, form.pk, learner_id)
        else:
            row['assignmentEmail'] = _invitation_email_status(recipient)
        rows.append(row)
    rsvp_status = ({item.rsvp_recipient_id: item.status for item in responses if item.rsvp_recipient_id is not None}
                   if rsvp_recipients else {})
    for recipient in rsvp_recipients:
        event = recipient.campaign.event
        learner_id = str(recipient.learner_id or '')
        rows.append({
            'key': f'rsvp-{recipient.pk}',
            'deliveryId': None, 'occurrenceKey': '',
            'learnerId': learner_id, 'learnerName': recipient.recipient_name,
            'email': recipient.recipient_email, 'programme': getattr(learners.get(learner_id), 'programme', '') or '',
            'source': 'event_rsvp', 'sourceKey': f'event:{event.id}', 'sourceType': 'event',
            'sourceLabel': 'Event RSVP', 'sourceTitle': event.title, 'sourceSubtitle': event.location,
            'sourceStartsAt': _iso(event.event_date),
            'sessionTitle': event.title, 'sessionStartsAt': None, 'moduleName': '',
            'assignedAt': _iso(recipient.created_at), 'dueDate': _iso(form.due_date),
            'responseStatus': rsvp_status.get(recipient.pk, 'not_started'),
            'formVersion': form.version, 'recipientType': 'learner' if learner_id else 'guest',
            'assignmentEmail': _invitation_email_status(recipient),
        })
    for review_delivery in review_deliveries:
        learner_id = str(review_delivery.learner_id)
        learner = learners.get(learner_id)
        is_employer = form.form_type == EMPLOYER_REVIEW_FORM_TYPE
        learner_name = review_delivery.learner_name or getattr(learner, 'username', '') or f'Learner {learner_id}'
        email_subject = review_delivery.employer_id if is_employer else learner_id
        rows.append({
            'key': f'review-{review_delivery.id}',
            'deliveryId': None, 'occurrenceKey': str(review_delivery.source_review_id),
            'learnerId': learner_id,
            'learnerName': (review_delivery.employer_name or 'Employer awaiting link') if is_employer else learner_name,
            'relatedLearnerName': learner_name,
            'recipientType': 'employer' if is_employer else 'learner',
            'pendingReason': review_delivery.pending_reason if is_employer else '',
            'email': review_delivery.employer_email if is_employer else getattr(learner, 'email', '') or '',
            'programme': getattr(learner, 'programme', '') or '',
            'source': 'completed_review',
            'sourceKey': f'review:{review_delivery.source_review_id}',
            'sourceType': 'review',
            'sourceLabel': 'Completed review',
            'sourceTitle': review_delivery.review_name or review_delivery.review_type,
            'sourceSubtitle': f'{review_delivery.review_type} · {learner_name}' if is_employer else review_delivery.review_type,
            'sourceStartsAt': _iso(review_delivery.completed_at),
            'sessionTitle': review_delivery.review_name or review_delivery.review_type,
            'sessionStartsAt': _iso(review_delivery.completed_at),
            'moduleName': '', 'assignedAt': _iso(review_delivery.assigned_at),
            'dueDate': _iso(review_delivery.form.due_date),
            'responseStatus': ('pending_link' if is_employer and review_delivery.employer_id is None else review_status.get(review_delivery.id, 'not_started')),
            'formVersion': review_delivery.form.version,
            '_assignmentEmailKey': ('employer' if is_employer else 'review', review_delivery.pk,
                                    review_delivery.form_id, str(email_subject or '')),
        })
    return rows


def _recipient_source_summaries(rows):
    """Summarise assignment origins without coupling the UI to form types."""
    sources = {}
    for row in rows:
        key = row.get('sourceKey')
        if not key:
            continue
        source = sources.setdefault(key, {
            'key': key,
            'type': row.get('sourceType') or 'manual',
            'label': row.get('sourceLabel') or 'Assignment',
            'title': row.get('sourceTitle') or '',
            'subtitle': row.get('sourceSubtitle') or '',
            'startsAt': row.get('sourceStartsAt'),
            'assignedCount': 0,
            'responseCount': 0,
        })
        if source['type'] == 'lecture':
            source.update({
                'programmeId': row.get('programmeId') or '',
                'programmeName': row.get('programmeName') or '',
                'cohortId': row.get('cohortId') or '',
                'cohortName': row.get('cohortName') or '',
                'groupId': row.get('groupId') or '',
                'groupName': row.get('groupName') or '',
                'moduleCatalogueId': row.get('moduleCatalogueId') or '',
            })
        source['assignedCount'] += 1
        if row.get('responseStatus') == 'completed':
            source['responseCount'] += 1
    return sorted(
        sources.values(),
        key=lambda source: (source['startsAt'] or '', source['key']),
        reverse=True,
    )


def _recipient_lecture_summaries(rows):
    lectures = {}
    for row in rows:
        delivery_id = row.get('deliveryId')
        if delivery_id is None or row.get('sourceType') == 'module':
            continue
        lecture = lectures.setdefault(delivery_id, {
            'deliveryId': delivery_id,
            'occurrenceKey': row.get('occurrenceKey') or '',
            'sessionTitle': row.get('sessionTitle') or '',
            'moduleName': row.get('moduleName') or '',
            'startsAt': row.get('sessionStartsAt'),
            'assignedCount': 0,
            'responseCount': 0,
        })
        lecture['assignedCount'] += 1
        if row.get('responseStatus') == 'completed':
            lecture['responseCount'] += 1
    return sorted(
        lectures.values(),
        key=lambda lecture: (lecture['startsAt'] or '', lecture['deliveryId']),
        reverse=True,
    )


def _invitation_email_status(recipient):
    sent_at = _iso(recipient.invitation_sent_at) if recipient.invite_status == 'sent' else None
    status = 'uncertain' if recipient.invite_status == 'sent' and sent_at is None else recipient.invite_status
    return {'status': status, 'sentAt': sent_at}


def _add_assignment_email_status(rows):
    queued_rows = {}
    for row in rows:
        key = row.pop('_assignmentEmailKey', None)
        row.setdefault('assignmentEmail', {'status': 'not_sent', 'sentAt': None})
        if key is not None and key[3].isdecimal():
            queued_rows[key] = row
    if not queued_rows:
        return

    # Read the outbox only for the current page. The complete key includes
    # the recipient's exact learner and pinned form version, even in a report
    # that combines several versions or lectures.
    try:
        with transaction.atomic():
            notices = list(FeedbackAssignmentNotice.objects.filter(
                kind__in={key[0] for key in queued_rows}, source_id__in={key[1] for key in queued_rows},
                form_id__in={key[2] for key in queued_rows}, subject_id__in={int(key[3]) for key in queued_rows},
            ).values_list('kind', 'source_id', 'form_id', 'subject_id', 'state', 'updated_at'))
    except DatabaseError as exc:
        logger.warning('Could not read feedback assignment email statuses (%s).', type(exc).__name__)
        for row in queued_rows.values():
            row['assignmentEmail'] = {'status': 'unavailable', 'sentAt': None}
        return

    for kind, source_id, form_id, subject_id, state, updated_at in notices:
        row = queued_rows.get((kind, source_id, form_id, str(subject_id)))
        if row is not None:
            row['assignmentEmail'] = {'status': state, 'sentAt': _iso(updated_at) if state == 'sent' else None}


@require_staff
def form_recipients(request, pk):
    if request.method != 'GET':
        return json_error('Method not allowed.', status=405)
    try:
        form = FeedbackForm.objects.get(pk=pk)
    except FeedbackForm.DoesNotExist:
        return json_error('Feedback form not found.', status=404)
    grouping = request.GET.get('groupBy')
    if grouping in {'coach', 'day'}:
        if form.form_type not in {'post_mcm_review', 'post_progress_review', EMPLOYER_REVIEW_FORM_TYPE}:
            return json_error('This grouping is available for MCM and Progress Review feedback only.')
        try:
            page = max(int(request.GET.get('page', 1)), 1)
            page_size = min(max(int(request.GET.get('pageSize', 25)), 1), 100)
        except (TypeError, ValueError):
            return json_error('Page values must be integers.')
        if grouping == 'day':
            from .recipient_daily import assignment_range, daily_mcm_recipients, report_date
            try:
                start, end = assignment_range(request.GET)
                day = _clean(request.GET.get('day'))
                if day:
                    report_date(day)
                day_page = max(int(request.GET.get('dayPage', 1)), 1)
            except (TypeError, ValueError) as exc:
                return json_error(str(exc))
        rows = _form_recipient_rows(form)
        if form.form_type == EMPLOYER_REVIEW_FORM_TYPE:
            # Only line manager deliveries belong in this report. Keep the
            # manager and the notification key pinned to each individual review.
            rows = [row for row in rows if row.get('recipientType') == 'employer']
        # One scoped scalar lookup, including both learner types. No ownership,
        # review history, assignment or response records are changed by this view.
        learner_ids = {row['learnerId'] for row in rows}
        coaches = {str(learner['id']): learner for learner in
                   EnrolmentUser.all_learners.filter(id__in=learner_ids).values('id', 'coach_name', 'coach_email')}
        if grouping == 'day':
            result = daily_mcm_recipients(
                rows, coaches, start=start, end=end, search=_clean(request.GET.get('search')),
                coach_key=_clean(request.GET.get('coach')), day=day, day_page=day_page,
                page=page, page_size=page_size,
            )
            _add_assignment_email_status(result['assignments'])
            return JsonResponse(result)
        from .recipient_coaches import group_mcm_recipients
        result = group_mcm_recipients(
            rows, coaches, search=_clean(request.GET.get('search')),
            coach_key=_clean(request.GET.get('coach')), page=page, page_size=page_size,
        )
        _add_assignment_email_status(review for learner in result['learners'] for review in learner['reviews'])
        return JsonResponse(result)
    if form.form_type in MODULE_FORM_TYPES:
        run_sync('module', sync_module_feedback)
    rows = _form_recipient_rows(form)
    lectures = _recipient_lecture_summaries(rows)
    sources = _recipient_source_summaries(rows)
    source_key = _clean(request.GET.get('source'))
    default_first = request.GET.get('defaultSource') == 'first'
    if default_first and not source_key and sources and (len(sources) > 1 or sources[0]['type'] != 'manual'):
        source_key = sources[0]['key']
    if source_key:
        rows = [row for row in rows if row.get('sourceKey') == source_key]
    delivery_id = _clean(request.GET.get('deliveryId'))
    if delivery_id:
        try:
            selected_delivery_id = int(delivery_id)
        except (TypeError, ValueError):
            return json_error('Lecture must be a valid delivery id.')
        rows = [row for row in rows if row.get('deliveryId') == selected_delivery_id]
    search = _clean(request.GET.get('search')).casefold()
    if search:
        fields = ('learnerName', 'email', 'programme', 'sourceTitle', 'sourceSubtitle')
        rows = [row for row in rows if any(search in str(row.get(field, '')).casefold() for field in fields)]
    try:
        page = max(int(request.GET.get('page', 1)), 1)
        page_size = min(max(int(request.GET.get('pageSize', 50)), 1), 100)
    except (TypeError, ValueError):
        return json_error('Page values must be integers.')
    total = len(rows)
    start = (page - 1) * page_size
    page_rows = rows[start:start + page_size]
    _add_assignment_email_status(page_rows)
    return JsonResponse({
        'recipients': page_rows,
        'lectures': lectures,
        'sources': sources,
        **({'selectedSource': source_key} if default_first else {}),
        'total': total, 'page': page, 'pageSize': page_size,
    })


def _learner_feedback_context(
    learner_id, *, form_id=None, delivery_id=None, event_recipient_id=None,
    review_delivery_id=None, lecture_only=False,
):
    if lecture_only and (delivery_id is None or event_recipient_id is not None or review_delivery_id is not None):
        return None, None, None
    now = timezone.now()
    if review_delivery_id is not None:
        try:
            review_delivery = FeedbackReviewDelivery.objects.select_related('form').get(
                pk=review_delivery_id, learner_id=learner_id, form__status='published',
            )
        except FeedbackReviewDelivery.DoesNotExist:
            return None, None, None
        form = review_delivery.form
        if form.start_date and form.start_date > now:
            return None, None, None
        return form, None, review_delivery
    if event_recipient_id is not None:
        independent = FeedbackEventRecipient.objects.select_related('form').filter(
            pk=event_recipient_id, learner_id=learner_id, revoked_at__isnull=True,
            form_id=form_id, form__form_type='attendee_feedback', form__status='published', form__is_current=True,
        ).first()
        if independent is not None:
            if independent.form.start_date and independent.form.start_date > now:
                return None, None, None
            return independent.form, None, independent
        try:
            recipient = FeedbackEventRecipient.objects.select_related('event').get(
                pk=event_recipient_id, learner_id=learner_id,
                revoked_at__isnull=True, invite_status='sent',
            )
            campaign = FeedbackEventCampaign.objects.select_related('form').get(
                event=recipient.event, form_id=form_id, status='open',
                form__status='published', form__form_type='post_event',
            )
        except (FeedbackEventRecipient.DoesNotExist, FeedbackEventCampaign.DoesNotExist):
            return None, None, None
        return campaign.form, None, recipient
    if delivery_id is not None:
        try:
            recipient = FeedbackDeliveryRecipient.objects.select_related('delivery__form').get(
                delivery_id=delivery_id, learner_id=learner_id, revoked_at__isnull=True,
                delivery__status='open',
                delivery__form__status='published',
                **({'delivery__form__form_type': 'post_lecture'} if lecture_only else {}),
            )
        except FeedbackDeliveryRecipient.DoesNotExist:
            return None, None, None
        form, delivery = recipient.delivery.form, recipient.delivery
        if form.form_type == 'post_lecture' and getattr(delivery, 'attendance_source', '') == QR_SCHEDULE_SOURCE:
            return None, None, None
        if lecture_only and form.form_type != 'post_lecture':
            return None, None, None
        if form.form_type in MODULE_FORM_TYPES and not module_delivery_accessible(delivery, learner_id):
            return None, None, None
        if form.form_type in MODULE_FORM_TYPES:
            sync_module_feedback(learner_id)
            recipient.refresh_from_db(fields=['available_at', 'revoked_at'])
            if recipient.revoked_at is not None or recipient.available_at is None or recipient.available_at > now:
                return None, None, None
        elif delivery.available_at > now:
            return None, None, None
        if form.start_date and form.start_date > now:
            return None, None, None
        if form.form_type == 'post_lecture':
            if not lecture_after_form_creation(form, delivery.starts_at):
                return None, None, None
            if getattr(recipient, 'public_claimed_at', None) is not None and delivery.module_catalogue_id not in assigned_active_module_ids(learner_id):
                return None, None, None
            ensure_delivery_questions(delivery)
        return form, delivery, recipient
    try:
        form = _forms_queryset().get(pk=form_id, status='published')
    except FeedbackForm.DoesNotExist:
        return None, None, None
    if (form.start_date and form.start_date > now) or not _assignment_for(form, learner_id):
        return None, None, None
    if form.form_type == EMPLOYER_REVIEW_FORM_TYPE:
        return None, None, None
    return form, None, None


def _selected_delivery_question_ids(delivery, recipient=None, response=None):
    if delivery is None or not getattr(delivery, 'question_set_pinned', False):
        return None  # Existing deliveries predate the bank and retain every question.
    selected = set(delivery.selected_questions.values_list('question_id', flat=True))
    if recipient is None:
        return selected
    replacements = FeedbackDeliveryQuestionOverride.objects.filter(
        recipient_id=recipient.id,
    ).values_list('original_question_id', 'replacement_question_id', 'effective_at')
    return effective_question_ids(selected, replacements, response.started_at if response else None,
                                  as_of=timezone.now())


def learner_form_detail(request, pk=None, delivery_id=None, event_recipient_id=None, review_delivery_id=None):
    learner_id, error = learner_read_scope(request)
    if error:
        return error
    if request.method != 'GET':
        return json_error('Method not allowed.', status=405)
    disabled = _learner_feedback_disabled_response(request)
    if disabled:
        return disabled
    if not learner_id:
        return json_error('Choose a learner to preview feedback.', status=400)
    learner_id = str(learner_id)
    form, delivery, recipient = _learner_feedback_context(
        learner_id, form_id=pk, delivery_id=delivery_id, event_recipient_id=event_recipient_id,
        review_delivery_id=review_delivery_id, lecture_only=_learner_feedback_lecture_only(request),
    )
    if form is None:
        return json_error('Feedback form not found.', status=404)
    disabled = _learner_feedback_disabled_response(request, form=form, delivery=delivery)
    if disabled:
        return disabled
    response_filter = {'form': form, 'learner_id': learner_id}
    if event_recipient_id is not None:
        response_filter['event_recipient'] = recipient
    elif review_delivery_id is not None:
        response_filter['review_delivery'] = recipient
    else:
        response_filter.update({
            'delivery': delivery, 'event_recipient__isnull': True,
            'rsvp_recipient__isnull': True, 'review_delivery__isnull': True,
        })
    response = FeedbackResponse.objects.filter(**response_filter).prefetch_related('answers').first()
    answers = {str(a.question_id): a.answer for a in response.answers.all()} if response else {}
    data = form_dict(form, include_structure=True)
    selected_ids = _selected_delivery_question_ids(delivery, recipient, response)
    if selected_ids is not None:
        for section in data['sections']:
            section['questions'] = [question for question in section['questions'] if question['id'] in selected_ids]
    data['delivery'] = None if delivery is None else {
        'id': delivery.id, 'occurrenceKey': delivery.occurrence_key,
        'sessionTitle': delivery.session_title,
        'startsAt': _iso(recipient.available_at if form.form_type in MODULE_FORM_TYPES else delivery.starts_at),
        'endsAt': _iso(delivery.ends_at),
    }
    data['reviewDelivery'] = None if review_delivery_id is None else {
        'id': recipient.id, 'reviewType': recipient.review_type,
        'reviewName': recipient.review_name, 'completedAt': _iso(recipient.completed_at),
    }
    data['response'] = {
        'id': response.id if response else None,
        'status': response.status if response else 'not_started',
        'answers': answers, 'submittedAt': _iso(response.submitted_at) if response else None,
    }
    return JsonResponse({'form': data})


def _valid_answer(question, value):
    if value in EMPTY_ANSWERS:
        return True
    config = question.config or {}
    if question.question_type in {'short_text', 'long_text', 'date'}:
        return isinstance(value, str) and (question.question_type != 'date' or parse_date(value) is not None)
    if question.question_type == 'name':
        return isinstance(value, dict) and all(isinstance(value.get(key, ''), str) for key in ('firstName', 'lastName'))
    if question.question_type == 'email':
        if not isinstance(value, str):
            return False
        try:
            validate_email(value)
            return True
        except ValidationError:
            return False
    if question.question_type == 'photo_upload':
        return isinstance(value, dict) and isinstance(value.get('uploadId'), str)
    if question.question_type == 'yes_no':
        return value in (True, False, 'yes', 'no')
    if question.question_type == 'yes_no_link':
        return type(value) is bool or (isinstance(value, str) and value in ('yes', 'no'))
    if question.question_type in {'single_choice', 'dropdown', 'likert'}:
        return isinstance(value, str) and value in config.get('options', [])
    if question.question_type == 'multiple_choice':
        return isinstance(value, list) and all(isinstance(v, str) and v in config.get('options', []) for v in value)
    if question.question_type == 'number':
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if question.question_type == 'rating':
        return isinstance(value, (int, float)) and config.get('min', 1) <= value <= config.get('max', 5)
    return False


def _answer_empty(question, value):
    if value in EMPTY_ANSWERS:
        return True
    if question.question_type == 'name':
        return not str(value.get('firstName', '')).strip() or not str(value.get('lastName', '')).strip()
    if question.question_type == 'email':
        return not str(value).strip()
    if question.question_type == 'photo_upload':
        return not value.get('uploadId')
    return False


def _module_recipient_open_for_write(form, recipient):
    """Called inside atomic: serialize first responses with schedule updates."""
    if form.form_type not in MODULE_FORM_TYPES:
        return True
    locked = FeedbackDeliveryRecipient.objects.select_for_update().get(pk=recipient.pk)
    return locked.revoked_at is None and locked.available_at is not None and locked.available_at <= timezone.now()


def learner_response_save(request, pk=None, delivery_id=None, event_recipient_id=None, review_delivery_id=None):
    learner_id, learner_name, error = require_learner_identity(request)
    if error:
        return error
    if request.method != 'POST':
        return json_error('Method not allowed.', status=405)
    disabled = _learner_feedback_disabled_response(request)
    if disabled:
        return disabled
    form, delivery, recipient = _learner_feedback_context(
        learner_id, form_id=pk, delivery_id=delivery_id, event_recipient_id=event_recipient_id,
        review_delivery_id=review_delivery_id, lecture_only=_learner_feedback_lecture_only(request),
    )
    if form is None:
        return json_error('Feedback form not found.', status=404)
    disabled = _learner_feedback_disabled_response(request, form=form, delivery=delivery)
    if disabled:
        return disabled
    return save_owned_response(
        request, learner_id=learner_id, learner_name=learner_name, form=form,
        delivery=delivery, recipient=recipient, event_recipient_id=event_recipient_id,
        review_delivery_id=review_delivery_id,
    )


def save_owned_response(request, *, learner_id, learner_name, form, delivery, recipient,
                        event_recipient_id=None, review_delivery_id=None, employer_review_delivery_id=None):
    """Shared validation/persistence after a role-specific endpoint verifies ownership."""
    payload = json_body(request) or {}
    answers = payload.get('answers')
    submit = bool(payload.get('submit'))
    if not submit and not form.allow_save_continue:
        return json_error('This form does not allow saving before submission.', status=409)
    if not isinstance(answers, dict):
        return json_error('Answers must be an object keyed by question ID.')
    response_filter = {'form': form, 'learner_id': learner_id}
    if employer_review_delivery_id is not None:
        response_filter['employer_review_delivery'] = recipient
    elif event_recipient_id is not None:
        response_filter['event_recipient'] = recipient
    elif review_delivery_id is not None:
        response_filter['review_delivery'] = recipient
    else:
        response_filter.update({
            'delivery': delivery, 'event_recipient__isnull': True,
            'rsvp_recipient__isnull': True, 'review_delivery__isnull': True,
        })
    existing_response = FeedbackResponse.objects.filter(**response_filter).prefetch_related('answers').first()
    selected_ids = _selected_delivery_question_ids(delivery, recipient, existing_response)
    questions = {str(q.id): q for q in FeedbackQuestion.objects.filter(section__form=form)
                 if selected_ids is None or q.id in selected_ids}
    if any(str(question_id) not in questions for question_id in answers):
        return json_error('One or more question IDs do not belong to this form.')
    for question_id, value in answers.items():
        if not _valid_answer(questions[str(question_id)], value):
            return json_error(f'Invalid answer for question {question_id}.')
    if existing_response and existing_response.status == 'completed' and not form.allow_edit_after_submission:
        return json_error('This response has already been submitted.', status=409)
    effective_answers = {str(a.question_id): a.answer for a in existing_response.answers.all()} if existing_response else {}
    effective_answers.update(answers)
    for question_id, value in answers.items():
        question = questions[str(question_id)]
        if question.question_type == 'photo_upload' and not FeedbackUpload.objects.filter(
            id=value['uploadId'], response=existing_response, question=question,
        ).exists():
            return json_error(f'Invalid photo upload for question {question_id}.')
    if submit:
        missing = [q.id for q in questions.values() if q.required and _answer_empty(q, effective_answers.get(str(q.id)))]
        if missing:
            return json_error('Complete all required questions before submitting.', fields=missing)
    try:
        learner = EnrolmentUser.all_learners.get(pk=learner_id)
    except EnrolmentUser.DoesNotExist:
        return json_error('Learner account not found.', status=404)
    with transaction.atomic():
        if not _module_recipient_open_for_write(form, recipient):
            return json_error('Feedback form not found.', status=404)
        create_identity = {'form': form, 'learner_id': learner_id}
        if employer_review_delivery_id is not None:
            create_identity['employer_review_delivery'] = recipient
        elif event_recipient_id is not None:
            create_identity['event_recipient'] = recipient
        elif review_delivery_id is not None:
            create_identity['review_delivery'] = recipient
        else:
            create_identity['delivery'] = delivery
        response, _ = FeedbackResponse.objects.select_for_update().get_or_create(
            **create_identity,
            defaults={'learner_name': learner_name or learner.username or '', 'programme': learner.programme or ''},
        )
        if response.status == 'completed' and not form.allow_edit_after_submission:
            return json_error('This response has already been submitted.', status=409)
        for question_id, value in answers.items():
            FeedbackAnswer.objects.update_or_create(
                response=response, question_id=int(question_id), defaults={'answer': value},
            )
        if submit:
            response.status = 'completed'
            response.submitted_at = timezone.now()
            response.save(update_fields=['status', 'submitted_at', 'updated_at'])
        else:
            response.save(update_fields=['updated_at'])
    # The completion signal captures a durable job in this transaction and runs
    # it after commit for every submission entry point, including guests/RSVP.
    return JsonResponse({'response': {
        'id': response.id, 'status': response.status,
        'submittedAt': _iso(response.submitted_at), 'updatedAt': _iso(response.updated_at),
    }})


def learner_photo_upload(request, pk=None, question_id=None, delivery_id=None, review_delivery_id=None):
    """Store one normalised, private image answer for the signed-in learner."""
    learner_id, learner_name, error = require_learner_identity(request)
    if error:
        return error
    if request.method != 'POST':
        return json_error('Method not allowed.', status=405)
    disabled = _learner_feedback_disabled_response(request)
    if disabled:
        return disabled
    form, delivery, recipient = _learner_feedback_context(
        learner_id, form_id=pk, delivery_id=delivery_id,
        review_delivery_id=review_delivery_id, lecture_only=_learner_feedback_lecture_only(request),
    )
    if form is None:
        return json_error('Feedback form not found.', status=404)
    disabled = _learner_feedback_disabled_response(request, form=form, delivery=delivery)
    if disabled:
        return disabled
    return upload_owned_photo(
        request, learner_id=learner_id, learner_name=learner_name, form=form,
        delivery=delivery, recipient=recipient, question_id=question_id, review_delivery_id=review_delivery_id,
    )


def upload_owned_photo(request, *, learner_id, learner_name, form, delivery, recipient, question_id,
                       review_delivery_id=None, employer_review_delivery_id=None):
    """Store a photo after the learner/employer endpoint checks its assigned owner."""
    try:
        question = FeedbackQuestion.objects.get(pk=question_id, section__form=form, question_type='photo_upload')
    except FeedbackQuestion.DoesNotExist:
        return json_error('Feedback form or photo question not found.', status=404)
    existing_response = (FeedbackResponse.objects.filter(
        form=form, delivery=delivery, learner_id=learner_id,
    ).first() if delivery is not None else None)
    selected_ids = _selected_delivery_question_ids(delivery, recipient, existing_response)
    if selected_ids is not None and question.id not in selected_ids:
        return json_error('Feedback form or photo question not found.', status=404)
    if not evidence_storage.azure_configured():
        return json_error('Photo storage is not configured.', status=503)
    upload = request.FILES.get('photo')
    if upload is None:
        return json_error('Choose a photo to upload.')
    try:
        content = normalize_photo(upload)
        learner = EnrolmentUser.all_learners.get(pk=learner_id)
    except ValueError as exc:
        return json_error(str(exc))
    except EnrolmentUser.DoesNotExist:
        return json_error('Learner account not found.', status=404)
    response_identity = {'form': form, 'delivery': delivery, 'learner_id': learner_id}
    if review_delivery_id is not None:
        response_identity['review_delivery'] = recipient
    if employer_review_delivery_id is not None:
        response_identity['employer_review_delivery'] = recipient
    with transaction.atomic():
        if not _module_recipient_open_for_write(form, recipient):
            return json_error('Feedback form not found.', status=404)
        response, _ = FeedbackResponse.objects.get_or_create(
            **response_identity,
            defaults={'learner_name': learner_name or learner.username or '', 'programme': learner.programme or ''},
        )
    if response.status == 'completed' and not form.allow_edit_after_submission:
        return json_error('This response has already been submitted.', status=409)
    container = getattr(settings, 'AZURE_FEEDBACK_UPLOADS_CONTAINER', 'feedback-uploads')
    blob_name = f'responses/{response.id}/questions/{question.id}/{uuid.uuid4()}.jpg'
    old_upload = FeedbackUpload.objects.filter(response=response, question=question).first()
    try:
        with evidence_storage._service_client(retry_total=0) as service:
            try:
                service.get_container_client(container).create_container()
            except ResourceExistsError:
                pass
            service.get_blob_client(container=container, blob=blob_name).upload_blob(
                BytesIO(content), overwrite=False, max_concurrency=1,
                content_settings=ContentSettings(content_type='image/jpeg', cache_control='private, no-store'),
                connection_timeout=10, read_timeout=30,
            )
        with transaction.atomic():
            if old_upload:
                old_blob_name = old_upload.blob_name
                old_upload.blob_name = blob_name
                old_upload.original_name = PurePath(upload.name or 'photo').name[:255]
                old_upload.content_type = 'image/jpeg'
                old_upload.size = len(content)
                old_upload.save(update_fields=['blob_name', 'original_name', 'content_type', 'size'])
                saved_upload = old_upload
            else:
                old_blob_name = None
                saved_upload = FeedbackUpload.objects.create(
                    response=response, question=question, blob_name=blob_name,
                    original_name=PurePath(upload.name or 'photo').name[:255],
                    content_type='image/jpeg', size=len(content),
                )
            answer_value = {'uploadId': str(saved_upload.id), 'filename': saved_upload.original_name}
            FeedbackAnswer.objects.update_or_create(
                response=response, question=question, defaults={'answer': answer_value},
            )
        if old_blob_name:
            try:
                evidence_storage.delete_blob(container, old_blob_name)
            except AzureError:
                logger.warning('Could not remove replaced feedback upload %s', old_blob_name)
    except (AzureError, RuntimeError, DatabaseError):
        try:
            evidence_storage.delete_blob(container, blob_name)
        except Exception:  # noqa: BLE001 - cleanup must not hide the safe API response
            pass
        logger.warning('Feedback photo storage unavailable for response %s', response.id)
        return json_error('Your photo could not be saved. Please try again.', status=503)
    return JsonResponse({'answer': answer_value}, status=201)


def feedback_upload_content(request, upload_id):
    """Serve a private upload only to its owner or an authorised staff user."""
    if request.method != 'GET':
        return json_error('Method not allowed.', status=405)
    disabled = _learner_feedback_disabled_response(request)
    if disabled:
        return disabled
    try:
        upload = FeedbackUpload.objects.select_related('response__form', 'response__delivery', 'response__employer_review_delivery').get(pk=upload_id)
    except FeedbackUpload.DoesNotExist:
        return json_error('Photo not found.', status=404)
    disabled = _learner_feedback_disabled_response(
        request, form=upload.response.form, delivery=upload.response.delivery,
    )
    if disabled:
        return disabled
    if getattr(upload.response, 'employer_review_delivery_id', None) is not None:
        from .employer_feedback import employer_scope
        _, error = employer_scope(request, upload.response.employer_review_delivery.employer_id)
    else:
        error = require_self_or_staff(request, upload.response.learner_id)
    if error:
        return error
    if not evidence_storage.azure_configured():
        return json_error('Photo storage is not configured.', status=503)
    container = getattr(settings, 'AZURE_FEEDBACK_UPLOADS_CONTAINER', 'feedback-uploads')
    try:
        content = evidence_storage.download_blob_bytes(container, upload.blob_name, max_bytes=1024 * 1024)
    except (AzureError, ValueError):
        return json_error('Photo could not be loaded.', status=503)
    response = HttpResponse(content, content_type='image/jpeg')
    response['Cache-Control'] = 'private, no-store'
    response['X-Content-Type-Options'] = 'nosniff'
    return response
