"""Identity shared by feedback ticket creation and email follow-up."""
import re
import uuid

from django.db import transaction
from django.utils import timezone

from learner_api import assistant_conversations, support_tickets

# Quality dashboards hide "(T)" test forms; they must never open real tickets.
TEST_FORM_TITLE_PATTERN = r'\(\s*t\s*\)'
EMPLOYER_REVIEW_FORM_TYPE = 'post_progress_review_employer'
# Stored on a job's ticket_data when a ticketed response is later re-scored.
CLASSIFICATION_KEY = '_responseClassification'

NO_TICKET_NOTE = 'No Quality ticket is linked to this response, so nothing was closed.'
CREATION_PENDING_NOTE = 'The Quality ticket is still being created, so it was not closed. Close it from Feedbacks once it appears.'
NOT_REQUESTED_NOTE = 'The Quality ticket was left open because closure was not requested for this email.'


def quality_ticket_id(response_id):
    return uuid.uuid5(uuid.NAMESPACE_URL, f'lms-feedback-quality:{response_id}')


def is_test_form(form):
    return bool(re.search(TEST_FORM_TITLE_PATTERN, str(getattr(form, 'title', '') or ''), re.IGNORECASE))


def respondent_is_learner(response):
    """Employer reviews carry the apprentice's learner_id but are not the learner's words."""
    form = getattr(response, 'form', None)
    return (getattr(form, 'form_type', '') != EMPLOYER_REVIEW_FORM_TYPE
            and getattr(response, 'employer_review_delivery_id', None) is None)


def not_open_note(status):
    return f'The Quality ticket is "{status or "unknown"}", not Open, so this email did not change it.'


def sync_support_closure(ticket, *, learner_id):
    """Close the portal copy only after proving this support row links to feedback.

    Called under the support row lock before its local close is saved. If the
    remote commit succeeds but the local commit fails, normal reconciliation
    finishes the local closure without creating another ticket.
    """
    if ticket.get('assignedTeam') != 'Quality Team':
        return False
    from .models import FeedbackResponse
    response_ids = FeedbackResponse.objects.filter(
        enrolment_id=str(learner_id), status='completed',
    ).values_list('pk', flat=True)
    if not any(str(quality_ticket_id(pk)) == ticket.get('id') for pk in response_ids):
        return False
    try:
        status = assistant_conversations.close_open_quality_ticket(ticket_id=ticket['id'], include_pending=True)
    except assistant_conversations.AssistantConversationSyncError as exc:
        raise support_tickets.TicketError(str(exc), 503) from exc
    if status != 'Closed':
        raise support_tickets.TicketError('The linked Quality ticket could not be confirmed Closed. Please refresh and retry.', 503)
    return True


def close_response_ticket(response, *, actor_name):
    """Close the linked ticket. Returns (ticket_close_status, explanatory note)."""
    ticket_id = str(quality_ticket_id(response.pk))
    learner_id = str(response.enrolment_id or '')
    if learner_id.isdecimal() and respondent_is_learner(response):
        outcome, status = support_tickets.close_feedback_ticket(
            ticket_id=ticket_id, enrolment_id=int(learner_id), actor_name=actor_name,
        )
        if outcome == 'closed':
            return 'closed', ''
        if outcome == 'not_open':
            return 'not_required', not_open_note(status)
    return _close_general_ticket(response, ticket_id, actor_name)


def _close_general_ticket(response, ticket_id, actor_name):
    from .models import FeedbackQualityTicket
    from .quality_ticket_schema import automation_schema_ready
    if not automation_schema_ready():
        return 'not_required', NO_TICKET_NOTE
    with transaction.atomic():
        job = FeedbackQualityTicket.objects.select_for_update().filter(response_id=response.pk).first()
        if job is None:
            return 'not_required', NO_TICKET_NOTE
        ticket = job.ticket_data or {}
        if ticket.get('feedbackStorage') != 'feedback':
            if job.state in {'pending', 'failed'}:
                return 'not_required', CREATION_PENDING_NOTE
            return 'not_required', NO_TICKET_NOTE
        if ticket.get('id') != ticket_id or ticket.get('feedbackResponseId') != response.pk:
            raise support_tickets.TicketError('The linked Quality ticket does not match this feedback response.', 409)
        remote = assistant_conversations.close_open_quality_ticket(ticket_id=ticket_id)
        if remote != 'Closed':
            return 'not_required', not_open_note(remote)
        if ticket.get('status') != 'closed':
            now = timezone.now().isoformat()
            ticket['status'], ticket['lastUpdate'] = 'closed', now
            ticket.setdefault('timeline', []).append({
                'event': 'Closed', 'timestamp': now,
                'detail': f'{actor_name}: feedback follow-up email accepted for sending.',
            })
            job.ticket_data = ticket
            job.save(update_fields=['ticket_data', 'updated_at'])
        return 'closed', ''
