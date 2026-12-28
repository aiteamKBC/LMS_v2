"""Learner endpoints: my forms, form detail, response save, photo upload and upload content.

Moved from engagement_api/feedback.py unchanged.
"""
import logging
from time import perf_counter

from azure.core.exceptions import AzureError

from django.conf import settings
from django.db.models import F, FilteredRelation, Prefetch, Q
from django.http import HttpResponse, JsonResponse
from django.utils import timezone
from engagement_api.feedback_delivery import QR_SCHEDULE_SOURCE, lecture_after_form_creation
from engagement_api.feedback_forms.api.access import (
    _learner_feedback_disabled,
    _learner_feedback_disabled_response,
    _learner_feedback_lecture_only,
)
from engagement_api.feedback_forms.application.owned_responses import (
    save_owned_response,
    upload_owned_photo,
)
from engagement_api.feedback_forms.domain.value_parsing import _iso
from engagement_api.feedback_forms.infrastructure.form_payloads import form_dict
from engagement_api.feedback_forms.infrastructure.form_store import _forms_queryset
from engagement_api.feedback_forms.infrastructure.learner_context import (
    _assignment_for,
    _learner_feedback_context,
    _sync_review_feedback_deliveries,
)
from engagement_api.feedback_forms.infrastructure.response_reads import (
    _selected_delivery_question_ids,
)
from engagement_api.helpers import json_error
from engagement_api.models import (
    FeedbackAssignment,
    FeedbackDeliveryRecipient,
    FeedbackEventCampaign,
    FeedbackEventRecipient,
    FeedbackResponse,
    FeedbackReviewDelivery,
    FeedbackUpload,
)
from engagement_api.module_feedback import (
    MODULE_FORM_TYPES,
    assigned_active_module_ids,
    sync_module_feedback,
)
from engagement_api.permissions import (
    learner_read_scope,
    require_learner_identity,
    require_self_or_staff,
)
from engagement_api.sync_throttle import run_sync
from learner_api import evidence_storage

logger = logging.getLogger('engagement_api.feedback')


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
            enrolment_id=learner_id, form_id__in=first_assignments, delivery__isnull=True, event_recipient__isnull=True,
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
        enrolment_id=learner_id, revoked_at__isnull=True,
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
        own_response=FilteredRelation('delivery__responses', condition=Q(delivery__responses__enrolment_id=learner_id)),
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
        enrolment_id=learner_id, form__status='published',
    ).filter(
        Q(form__start_date__isnull=True) | Q(form__start_date__lte=now),
    ).only(
        'review_name', 'review_type', 'completed_at', 'assigned_at', 'form__form_type',
        'form__title', 'form__description', 'form__due_date',
    ).alias(
        own_response=FilteredRelation('responses', condition=Q(responses__enrolment_id=learner_id)),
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
        enrolment_id=learner_id, revoked_at__isnull=True,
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
        Prefetch('responses', queryset=FeedbackResponse.objects.filter(enrolment_id=learner_id), to_attr='learner_responses'),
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
        enrolment_id=learner_id, revoked_at__isnull=True, form__form_type='attendee_feedback',
        form__status='published', form__is_current=True,
    ).filter(Q(form__start_date__isnull=True) | Q(form__start_date__lte=now)).only(
        'created_at', 'form__form_type', 'form__title', 'form__description', 'form__due_date',
    ))
    attendee_responses = {row.event_recipient_id: row for row in FeedbackResponse.objects.filter(
        enrolment_id=learner_id, form__form_type='attendee_feedback',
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
    response_filter = {'form': form, 'enrolment_id': learner_id}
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
        from engagement_api.employer_feedback import employer_scope
        _, error = employer_scope(request, upload.response.employer_review_delivery.employer_id)
    else:
        error = require_self_or_staff(request, upload.response.enrolment_id)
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
