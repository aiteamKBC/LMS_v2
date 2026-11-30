"""Durable future-submission automation; no mail, Graph or historical backfill."""
from datetime import timedelta
import logging

from django.db import DatabaseError, connections, transaction
from django.db.models.signals import post_save
from django.dispatch import receiver
from django.utils import timezone

from learner_api import assistant_conversations, support_tickets
from .models import FeedbackQualityTicket, FeedbackResponse
from .quality_tickets import quality_ticket_id

logger = logging.getLogger(__name__)


def create_general_ticket(response, *, ticket, actor):
    using = response._state.db or 'default'
    job, _ = FeedbackQualityTicket.objects.using(using).get_or_create(
        response_id=response.pk, defaults={'ticket_id': quality_ticket_id(response.pk)},
    )
    if job.ticket_data:
        data = job.ticket_data
    else:
        stamp = job.requested_at.isoformat()
        data = {**ticket, 'feedbackStorage': 'feedback', 'feedbackResponseId': response.pk,
            'anonymous': bool(response.form.anonymous_responses),
            'requester': 'Anonymous respondent' if response.form.anonymous_responses else response.learner_name or 'Guest respondent',
            'status': 'open', 'submitted': stamp, 'lastUpdate': stamp, 'assignedTo': '', 'assignedTeam': 'Quality Team',
            'messages': 0, 'replies': [], 'attachments': [],
            'timeline': [{'event': 'Opened', 'timestamp': stamp, 'detail': actor}]}
        job.ticket_data = data
        job.save(using=using, update_fields=['ticket_data', 'updated_at'])
    try:
        assistant_conversations.record_general_quality_ticket(ticket=data)
    except assistant_conversations.AssistantConversationSyncError as exc:
        raise support_tickets.TicketError(str(exc), 503) from exc
    return data


def process_response(response_id, *, using='default'):
    """Process one locked job. Remote/local retries retain the original ticket UUID."""
    from .feedback import ensure_quality_ticket_for_response
    with transaction.atomic(using=using):
        job = FeedbackQualityTicket.objects.using(using).select_for_update(skip_locked=True).filter(response_id=response_id).first()
        if job is None or job.state not in {'pending', 'failed'}:
            return None
        job.attempts += 1
        try:
            # Savepoint keeps a failed source query from poisoning the durable
            # error update. External commits are reconciled by the same UUID.
            with transaction.atomic(using=using):
                response = FeedbackResponse.objects.using(using).select_related('form', 'delivery').get(pk=response_id)
                saved = ensure_quality_ticket_for_response(response)
            job.refresh_from_db(using=using, fields=['ticket_data'])
            if saved:
                job.ticket_data = saved
            job.state = 'synced' if saved or job.ticket_data else 'not_required'
            job.error = ''
        except (support_tickets.TicketError, DatabaseError, assistant_conversations.AssistantConversationSyncError) as error:
            job.state = 'failed'
            job.error = (str(error) if isinstance(error, (support_tickets.TicketError, assistant_conversations.AssistantConversationSyncError))
                         else 'Quality ticket synchronization is pending. Please retry.')
            job.next_attempt_at = timezone.now() + timedelta(seconds=min(30 * 2 ** min(job.attempts - 1, 6), 1800))
            logger.warning('Feedback Quality ticket synchronization pending (response %s).', response_id)
        job.save(using=using, update_fields=['state', 'attempts', 'error', 'ticket_data', 'next_attempt_at', 'updated_at'])
        return job.state


@receiver(post_save, sender=FeedbackResponse, dispatch_uid='feedback_quality_ticket_submission')
def response_saved(sender, instance, using, raw=False, update_fields=None, **kwargs):
    if raw or instance.status != 'completed' or (update_fields is not None and 'status' not in update_fields):
        return
    # Captured inside the submission transaction, after its answers are saved.
    # Loading dashboards never inserts jobs for old Neutral/Negative responses.
    job, created = FeedbackQualityTicket.objects.using(using).get_or_create(
        response_id=instance.pk, defaults={'ticket_id': quality_ticket_id(instance.pk)},
    )
    if not created:
        job.state, job.error, job.next_attempt_at = 'pending', '', timezone.now()
        job.save(using=using, update_fields=['state', 'error', 'next_attempt_at', 'updated_at'])

    def after_commit():
        try:
            process_response(instance.pk, using=using)
        except DatabaseError:
            logger.warning('Feedback Quality ticket job remains pending (response %s).', instance.pk)
    transaction.on_commit(after_commit, using=using)


def retry_pending(*, limit=100, using='default'):
    ids = list(FeedbackQualityTicket.objects.using(using).filter(state__in=['pending', 'failed'],
        next_attempt_at__lte=timezone.now()).order_by('next_attempt_at', 'response_id').values_list('response_id', flat=True)[:limit])
    result = {'synced': 0, 'not_required': 0, 'failed': 0, 'busy': 0}
    for response_id in ids:
        state = process_response(response_id, using=using)
        result[state if state in result else 'busy'] += 1
    return result


def _apply_remote_closure(ticket, portal):
    """Merge just closure/its acknowledgement; retain notes, assignee and replies."""
    pending = portal.get('pending') or {}
    requests = ticket.get('_qualityManagement', {}).get('requests', {})
    acknowledge = bool(pending.get('requestId') and pending['requestId'] not in requests)
    changed = ticket.get('status') != 'closed'
    if not changed and not acknowledge:
        return False
    now = timezone.now().isoformat()
    if changed:
        ticket['status'] = 'closed'
        ticket.setdefault('timeline', []).append({'event': 'Closed', 'timestamp': now,
            'detail': 'Closure synchronized from the Ticketing system.'})
    if acknowledge:
        ticket.setdefault('_qualityManagement', {}).setdefault('requests', {})[pending['requestId']] = pending['hash']
    ticket['lastUpdate'] = now
    return True


def reconcile_closures(*, limit=100, after_id=''):
    """Bounded, read-remote/write-local pass. No new historical tickets are created."""
    from .quality_ticket_management import _portal_rows, _save_local
    # A Quality Team assignment alone is not proof of feedback ownership.
    # Only this workflow's durable response links admit tickets to the worker.
    query = FeedbackQualityTicket.objects.exclude(ticket_data={}).order_by('ticket_id')
    if after_id:
        query = query.filter(ticket_id__gt=after_id)
    jobs = query.select_related('response').only('response_id', 'ticket_id', 'ticket_data', 'response__enrolment_id')[:limit]
    candidates = []
    for job in jobs:
        ticket = job.ticket_data
        if ticket.get('id') != str(quality_ticket_id(job.response_id)) or ticket.get('id') != str(job.ticket_id):
            raise support_tickets.TicketError('The linked feedback ticket identity changed.', 409)
        candidates.append((ticket, job.response.enrolment_id))
    portal = _portal_rows([ticket['id'] for ticket, _ in candidates])
    synced = unavailable = 0
    for previous, learner_id in candidates:
        remote = portal.get(previous['id'])
        if remote is None:
            unavailable += 1
            continue
        if remote['status'].casefold() != 'closed':
            continue
        with transaction.atomic(using='default'), transaction.atomic(using='enrolment'):
            if previous.get('feedbackStorage') == 'feedback':
                job = FeedbackQualityTicket.objects.select_for_update().get(ticket_id=previous['id'])
                ticket = job.ticket_data
                if (ticket.get('feedbackResponseId') != job.response_id
                        or ticket['id'] != str(quality_ticket_id(job.response_id))):
                    raise support_tickets.TicketError('The general Quality ticket identity changed.', 409)
            else:
                with connections['enrolment'].cursor() as cursor:
                    cursor.execute(f'SELECT data,enrolment_id FROM {support_tickets.TABLE} WHERE id=%s FOR UPDATE', [previous['id']])
                    row = cursor.fetchone()
                if row is None or str(row[1]) != str(learner_id):
                    raise support_tickets.TicketError('The linked Quality ticket owner changed.', 409)
                ticket = support_tickets.unpack(row)
            if ticket['id'] != previous['id'] or ticket.get('assignedTeam') != 'Quality Team':
                raise support_tickets.TicketError('The linked Quality ticket identity changed.', 409)
            # Recheck while holding the local lock so an explicit concurrent
            # reopen from Feedbacks is not overwritten by an earlier read.
            latest = _portal_rows([ticket['id']]).get(ticket['id'])
            if latest and latest['status'].casefold() == 'closed' and _apply_remote_closure(ticket, latest):
                _save_local(ticket)
                synced += 1
    return {'scanned': len(candidates), 'closedSynced': synced, 'unavailable': unavailable,
            'nextCursor': candidates[-1][0]['id'] if len(candidates) == limit else ''}
