"""Staff form endpoints: curriculum options, list/create, detail, versions, status, duplicate, learners and assignments.

Moved from engagement_api/feedback.py unchanged.
"""
from copy import deepcopy

from django.db import IntegrityError, transaction
from django.db.models import Q
from django.http import JsonResponse
from django.utils import timezone
from engagement_api.assignment_notices import queue_general_assignment
from engagement_api.feedback_forms.application.form_metadata import _apply_metadata
from engagement_api.feedback_forms.domain.form_rules import (
    CurriculumScopeUnavailable,
    VERSIONED_FORM_TYPES,
    _module_scope_conflict,
)
from engagement_api.feedback_forms.domain.record_payloads import assignment_dict
from engagement_api.feedback_forms.domain.value_parsing import _curriculum_scope_changed, _dt
from engagement_api.feedback_forms.infrastructure.curriculum_scope import _curriculum_scope_options
from engagement_api.feedback_forms.infrastructure.form_payloads import _form_version_dict, form_dict
from engagement_api.feedback_forms.infrastructure.form_store import (
    _form_has_history,
    _forms_queryset,
    _post_lecture_publish_conflict,
    _replace_structure,
    _review_publish_conflict,
    _validate_published_scoring,
)
from engagement_api.form_reporting import form_report_counts
from engagement_api.helpers import json_body, json_error
from engagement_api.models import (
    FeedbackAssignment,
    FeedbackDelivery,
    FeedbackForm,
    FeedbackQuestion,
    FeedbackResponse,
)
from engagement_api.module_feedback import MODULE_FORM_TYPES, sync_module_feedback
from engagement_api.permissions import actor_name, require_staff
from engagement_api.review_feedback import ALL_REVIEW_FORM_TYPES, EMPLOYER_REVIEW_FORM_TYPE
from engagement_api.sync_throttle import run_sync
from learner_api.models import EnrolmentUser


@require_staff
def curriculum_scope_options(request):
    if request.method != 'GET':
        return json_error('Method not allowed.', status=405)
    try:
        return JsonResponse(_curriculum_scope_options())
    except CurriculumScopeUnavailable:
        return json_error('Curriculum options are temporarily unavailable.', status=503)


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
