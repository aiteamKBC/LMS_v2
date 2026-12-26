"""Durable future-submission automation; no mail, Graph or historical backfill."""
from datetime import timedelta
import logging

from django.db import DatabaseError, connections, transaction
from django.db.models.signals import post_save
from django.dispatch import receiver
from django.utils import timezone

from learner_api import assistant_conversations, support_tickets
from .models import FeedbackQualityTicket, FeedbackResponse
from .quality_ticket_schema import automation_schema_ready, support_ticket_owner_sql
from .quality_tickets import CLASSIFICATION_KEY, is_test_form, quality_ticket_id

logger = logging.getLogger(__name__)


def create_general_ticket(response, *, ticket, actor):
    using = response._state.db or 'default'
    if not automation_schema_ready(using=using):
        raise support_tickets.TicketError('Quality ticket automation is awaiting database setup.', 503)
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


def _backoff(attempts):
    return timezone.now() + timedelta(seconds=min(30 * 2 ** min(max(attempts, 1) - 1, 6), 1800))


def process_response(response_id, *, using='default'):
    """Process one locked job. Remote/local retries retain the original ticket UUID.

    Never raises for a ticket problem: every failure is recorded on the job with
    backoff so one bad response cannot stall the worker.
    """
    from .feedback import ensure_quality_ticket_for_response, quality_ticket_classification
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
                    job.ticket_data = {key: value for key, value in saved.items() if key != CLASSIFICATION_KEY}
                elif job.ticket_data:
                    # A ticket already exists but the response no longer qualifies.
                    job.ticket_data = {**job.ticket_data, CLASSIFICATION_KEY: quality_ticket_classification(response)}
            job.state = 'synced' if saved or job.ticket_data else 'not_required'
            job.error = ''
        except (support_tickets.TicketError, assistant_conversations.AssistantConversationSyncError) as error:
            job.state, job.error = 'failed', str(error)
        except DatabaseError:
            job.state, job.error = 'failed', 'Quality ticket synchronization is pending. Please retry.'
        except Exception:  # noqa: BLE001 - recorded with backoff instead of crashing the worker.
            logger.exception('Unexpected Feedback Quality ticket failure (response %s).', response_id)
            job.state, job.error = 'failed', 'Quality ticket creation failed unexpectedly. It will be retried automatically.'
        if job.state == 'failed':
            job.next_attempt_at = _backoff(job.attempts)
            logger.warning('Feedback Quality ticket synchronization pending (response %s).', response_id)
        job.save(using=using, update_fields=['state', 'attempts', 'error', 'ticket_data', 'next_attempt_at', 'updated_at'])
        return job.state


@receiver(post_save, sender=FeedbackResponse, dispatch_uid='feedback_quality_ticket_submission')
def response_saved(sender, instance, using, raw=False, update_fields=None, **kwargs):
    """Queue only. Ticket creation runs in the worker, never in the learner's request."""
    if raw or instance.status != 'completed' or (update_fields is not None and 'status' not in update_fields):
        return
    try:
        if is_test_form(instance.form):
            return
        # A savepoint keeps any queueing problem from failing the submission.
        with transaction.atomic(using=using):
            if not automation_schema_ready(using=using):
                logger.warning('Feedback Quality ticket automation table is missing; response %s was not queued.', instance.pk)
                return
            job, created = FeedbackQualityTicket.objects.using(using).get_or_create(
                response_id=instance.pk, defaults={'ticket_id': quality_ticket_id(instance.pk)},
            )
            if job.state == 'synced':
                # Never re-run remote creation for an existing ticket. Only record
                # whether the edited response still needs review.
                _record_classification(job, instance, using)
                return
            if not created:
                job.state, job.error, job.next_attempt_at = 'pending', '', timezone.now()
                job.save(using=using, update_fields=['state', 'error', 'next_attempt_at', 'updated_at'])
        from .quality_ticket_runtime import wake_worker
        transaction.on_commit(wake_worker, using=using)
    except Exception:  # noqa: BLE001 - a submission must never fail because of ticket queueing.
        logger.exception('Feedback Quality ticket job could not be queued (response %s).', instance.pk)


def _record_classification(job, instance, using):
    from .feedback import quality_ticket_classification
    classification = quality_ticket_classification(instance)
    # Lock and re-read so a concurrent staff note/assignment is never overwritten.
    job = FeedbackQualityTicket.objects.using(using).select_for_update().get(pk=job.pk)
    if job.ticket_data and job.ticket_data.get(CLASSIFICATION_KEY) != classification:
        job.ticket_data = {**job.ticket_data, CLASSIFICATION_KEY: classification}
        job.save(using=using, update_fields=['ticket_data', 'updated_at'])


def retry_pending(*, limit=100, using='default'):
    ids = list(FeedbackQualityTicket.objects.using(using).filter(state__in=['pending', 'failed'],
        next_attempt_at__lte=timezone.now()).order_by('next_attempt_at', 'response_id').values_list('response_id', flat=True)[:limit])
    result = {'synced': 0, 'not_required': 0, 'failed': 0, 'busy': 0}
    for response_id in ids:
        try:
            state = process_response(response_id, using=using)
        except Exception:  # noqa: BLE001 - e.g. the job lock query itself failed; keep going.
            logger.exception('Feedback Quality ticket job could not be processed (response %s).', response_id)
            state = 'failed'
        result[state if state in result else 'busy'] += 1
    return result


def _ack(ticket, pending):
    ticket.setdefault('_qualityManagement', {}).setdefault('requests', {})[pending['requestId']] = pending['hash']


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
        _ack(ticket, pending)
    ticket['lastUpdate'] = now
    return True


def adopt_portal_status(ticket, portal, *, detail=None):
    """Clear an unacknowledged LMS status marker by adopting the portal's status.

    Used when the marker can no longer be finished as requested (the portal
    status or the LMS ticket changed meanwhile). Notes, assignment and replies
    are untouched. Returns True when the ticket changed.
    """
    pending = portal.get('pending') or {}
    requests = ticket.get('_qualityManagement', {}).get('requests', {})
    if not pending.get('requestId') or pending['requestId'] in requests:
        return False
    status = str(portal.get('status') or '')
    now = timezone.now().isoformat()
    ticket['status'] = status.lower()
    ticket.setdefault('timeline', []).append({'event': status or 'Status synchronized', 'timestamp': now,
        'detail': detail or (f'Pending LMS change to {pending.get("status")} was not confirmed; '
                             f'adopted the Ticketing system status {status}.')})
    _ack(ticket, pending)
    ticket['lastUpdate'] = now
    return True


def _needs_write(ticket, portal):
    pending = (portal or {}).get('pending') or {}
    requests = ticket.get('_qualityManagement', {}).get('requests', {})
    stale = bool(pending.get('requestId') and pending['requestId'] not in requests)
    return stale or str((portal or {}).get('status', '')).casefold() == 'closed'


def _merge_remote(ticket, latest):
    """Closed portal tickets close locally; any other unacknowledged marker adopts the portal status."""
    if str(latest.get('status', '')).casefold() == 'closed':
        return _apply_remote_closure(ticket, latest)
    return adopt_portal_status(ticket, latest)


def _lock_local(previous, learner_id):
    if previous.get('feedbackStorage') == 'feedback':
        job = FeedbackQualityTicket.objects.select_for_update().get(ticket_id=previous['id'])
        ticket = job.ticket_data
        if (ticket.get('feedbackResponseId') != job.response_id
                or ticket['id'] != str(quality_ticket_id(job.response_id))):
            raise support_tickets.TicketError('The general Quality ticket identity changed.', 409)
        return ticket
    with connections['enrolment'].cursor() as cursor:
        owner, join = support_ticket_owner_sql()
        cursor.execute(f'SELECT t.data,{owner} FROM {support_tickets.TABLE} t{join} WHERE t.id=%s FOR UPDATE OF t', [previous['id']])
        row = cursor.fetchone()
    if row is None or str(row[1]) != str(learner_id):
        raise support_tickets.TicketError('The linked Quality ticket owner changed.', 409)
    return support_tickets.unpack(row)


def _reconcile_candidates(candidates):
    """Per-ticket: one bad record is logged and skipped; the rest continue."""
    from .quality_ticket_management import _portal_rows, _save_local
    portal = _portal_rows([ticket['id'] for ticket, _ in candidates])
    synced = unavailable = skipped = 0
    for previous, learner_id in candidates:
        remote = portal.get(previous['id'])
        if remote is None:
            unavailable += 1
            continue
        if not _needs_write(previous, remote):
            continue
        try:
            with transaction.atomic(using='default'), transaction.atomic(using='enrolment'):
                ticket = _lock_local(previous, learner_id)
                if ticket['id'] != previous['id'] or ticket.get('assignedTeam') != 'Quality Team':
                    raise support_tickets.TicketError('The linked Quality ticket identity changed.', 409)
                # Recheck while holding the local lock so an explicit concurrent
                # reopen from Feedbacks is not overwritten by an earlier read.
                latest = _portal_rows([ticket['id']]).get(ticket['id'])
                if latest and _merge_remote(ticket, latest):
                    _save_local(ticket)
                    synced += 1
        except Exception as error:  # noqa: BLE001 - one bad ticket must not stop the pass.
            skipped += 1
            logger.warning('Quality ticket %s was skipped during reconciliation: %s', previous.get('id'), error)
    return synced, unavailable, skipped


def reconcile_closures(*, limit=100, after_id='', ticket_ids=None):
    """Bounded, read-remote/write-local pass over durable feedback links. No new tickets."""
    # A Quality Team assignment alone is not proof of feedback ownership.
    # Only this workflow's durable response links admit tickets to the worker.
    query = FeedbackQualityTicket.objects.exclude(ticket_data={}).order_by('ticket_id')
    if ticket_ids is not None:
        query = query.filter(ticket_id__in=ticket_ids)
    if after_id:
        query = query.filter(ticket_id__gt=after_id)
    jobs = list(query.select_related('response').only('response_id', 'ticket_id', 'ticket_data', 'response__enrolment_id')[:limit])
    candidates, skipped = [], 0
    for job in jobs:
        ticket = job.ticket_data
        if ticket.get('id') != str(quality_ticket_id(job.response_id)) or ticket.get('id') != str(job.ticket_id):
            skipped += 1
            logger.warning('Quality ticket job for response %s has a changed identity; skipped.', job.response_id)
            continue
        candidates.append((ticket, job.response.enrolment_id))
    synced, unavailable, failed = _reconcile_candidates(candidates)
    return {'scanned': len(jobs), 'closedSynced': synced, 'unavailable': unavailable, 'skipped': skipped + failed,
            'nextCursor': str(jobs[-1].ticket_id) if len(jobs) == limit else ''}


def reconcile_legacy_closures(*, limit=100, after_id='', ticket_ids=None):
    """Learner-owned Quality tickets created without a job row (explicit escalation).

    Ownership is proven by recomputing the deterministic ticket UUID from the
    owner's own completed feedback responses; anything else is not touched.
    """
    params = [limit]
    where = "t.data->>'assignedTeam'='Quality Team'"
    if ticket_ids is not None:
        where += ' AND t.id=ANY(%s::uuid[])'
        params.insert(0, list(ticket_ids))
    if after_id:
        where += ' AND t.id > %s::uuid'
        params.insert(0, after_id)
    with connections['enrolment'].cursor() as cursor:
        owner, join = support_ticket_owner_sql()
        cursor.execute(f'SELECT t.id::text, t.data, {owner} FROM {support_tickets.TABLE} t{join} WHERE {where} ORDER BY t.id LIMIT %s', params)
        rows = cursor.fetchall()
    learners = {str(row[2]) for row in rows if row[2] is not None}
    linked = {str(quality_ticket_id(pk)): learner for pk, learner in FeedbackResponse.objects.filter(
        enrolment_id__in=learners, status='completed').values_list('pk', 'enrolment_id')} if learners else {}
    with_jobs = {str(value) for value in FeedbackQualityTicket.objects.filter(
        ticket_id__in=list(linked)).values_list('ticket_id', flat=True)} if linked else set()
    candidates = []
    for identity, data, enrolment_id in rows:
        if identity in with_jobs or linked.get(identity) != str(enrolment_id):
            continue
        ticket = support_tickets.unpack((data,))
        if ticket.get('id') == identity:
            candidates.append((ticket, enrolment_id))
    synced, unavailable, skipped = _reconcile_candidates(candidates)
    return {'scanned': len(candidates), 'closedSynced': synced, 'unavailable': unavailable, 'skipped': skipped,
            'nextCursor': rows[-1][0] if len(rows) == limit else ''}


def reconcile_all(*, limit=100, after_id=''):
    """Page through every linked ticket (job-linked, then legacy learner-owned)."""
    total = {'scanned': 0, 'closedSynced': 0, 'unavailable': 0, 'skipped': 0, 'pages': 0}
    for scan in (reconcile_closures, reconcile_legacy_closures):
        cursor = after_id if scan is reconcile_closures else ''
        while True:
            page = scan(limit=limit, after_id=cursor)
            total['pages'] += 1
            for key in ('scanned', 'closedSynced', 'unavailable', 'skipped'):
                total[key] += page[key]
            cursor = page['nextCursor']
            if not cursor:
                break
    return total
