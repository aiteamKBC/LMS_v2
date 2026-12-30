"""Staff analytics, insights dashboard and question analytics endpoints.

Moved from engagement_api/feedback.py unchanged.
"""
import re

from django.http import JsonResponse
from engagement_api.feedback_analytics import lecture_analytics_options, question_analytics
from engagement_api.feedback_forms.domain.form_rules import (
    FORM_TYPES,
    QUALITY_DASHBOARD_HIDDEN_FORM_TITLE_PATTERN,
    VERSIONED_FORM_TYPES,
)
from engagement_api.feedback_forms.infrastructure.form_store import _forms_queryset
from engagement_api.form_reporting import form_report_counts
from engagement_api.helpers import json_error
from engagement_api.models import FeedbackAnswer, FeedbackForm, FeedbackQuestion, FeedbackResponse
from engagement_api.module_feedback import MODULE_FORM_TYPES, sync_module_feedback
from engagement_api.permissions import require_staff
from engagement_api.review_feedback import EMPLOYER_REVIEW_FORM_TYPE
from engagement_api.sync_throttle import run_sync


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
    from engagement_api.feedback_analytics import dashboard_forms, dashboard_groups, dashboard_modules
    from engagement_api.feedback_insights import submission_period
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
    from engagement_api.feedback_insights import submission_period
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
