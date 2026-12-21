"""Staff response endpoints: list, detail and quality ticket.

Moved from engagement_api/feedback.py unchanged.
"""
import logging
import re

from django.db import DatabaseError, ProgrammingError
from django.db.models import Prefetch, Q
from django.http import JsonResponse
from engagement_api.feedback_forms.application.quality_tickets import (
    ensure_quality_ticket_for_response,
)
from engagement_api.feedback_forms.infrastructure.response_reads import (
    _response_dict,
    _response_review_coaches,
)
from engagement_api.helpers import json_error
from engagement_api.models import (
    FeedbackAssignment,
    FeedbackDeliveryRecipient,
    FeedbackEventCampaign,
    FeedbackForm,
    FeedbackResponse,
)
from engagement_api.permissions import actor_name, require_staff
from engagement_api.quality_tickets import is_test_form as _quality_is_test_form
from engagement_api.quality_tickets import quality_ticket_id as _quality_ticket_id
from learner_api import support_tickets
from learner_api.constants import ACCESS_CURRICULUM as _ACCESS_CURRICULUM
from login.permissions import require_access as _require_access

logger = logging.getLogger('engagement_api.feedback')


@require_staff
def responses_collection(request):
    if request.method != 'GET':
        return json_error('Method not allowed.', status=405)
    from engagement_api.feedback_insights import submission_period
    try:
        period = submission_period(request.GET.get('submittedFrom'), request.GET.get('submittedTo'))
    except ValueError as error:
        return json_error(str(error), status=400)
    responses = FeedbackResponse.objects.select_related(
        'form', 'delivery', 'review_delivery', 'employer_review_delivery',
        'event_recipient__event', 'rsvp_recipient__campaign__event',
    ).only(
        'id', 'form_id', 'delivery_id', 'review_delivery_id', 'employer_review_delivery_id',
        'event_recipient_id', 'rsvp_recipient_id', 'enrolment_id', 'learner_name', 'programme',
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
            'delivery_id', 'enrolment_id', 'assigned_at'), to_attr='response_assignment_recipients'),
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
        from engagement_api.qr_feedback import is_missing_qr_storage, response_summaries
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
