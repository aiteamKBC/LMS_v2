"""Quality Team tickets owned by saved Quality reviews, never Feedback responses.

A saved coaching review that is completed with at least one Red or Amber rating gets
one durable ticket job (teaching/lecture reviews never do). Historical
completed reviews can also be backfilled by the explicit management command.
The job lives with the review so failed Ticketing synchronization is visible
and retryable without creating another ticket or changing the review.

Once a ticket exists it stays visible and manageable whatever happens to the
review later (edited, Red removed, saved back to draft). Tickets are never
closed or reopened automatically; staff close them.
"""
from datetime import datetime, timedelta, timezone
import json
import logging
import threading
import time
from uuid import UUID
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db import DatabaseError, connections, transaction
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_protect

from engagement_api.quality_ticket_management import PRIVATE_KEY, PORTAL_TABLE, _hash, _portal_rows, _summary
from learner_api import assistant_conversations, support_tickets as support
from learner_api.constants import ACCESS_CURRICULUM
from login.models import LoginAccount
from login.permissions import authenticate_request, require_access

<<<<<<< HEAD:backend/coach_api/quality/api/quality_review_tickets.py
from coach_api.quality.infrastructure.quality_review_store import ReviewUnavailable, connect
=======
from .quality_review_store import ReviewConflict, ReviewUnavailable, connect, save_evidence
>>>>>>> 0dfd3406ad55ddced22b09809a80ee36cd89a32a:backend/coach_api/quality_review_tickets.py

logger = logging.getLogger("coach_api.quality_review_tickets")

BUSINESS_ZONE = ZoneInfo('Europe/London')
COACHING_SQL = "coalesce(r.payload->>'scope','coaching')='coaching'"
# JSON null or a non-object criteria value never qualifies (and never errors).
RED_SQL = """EXISTS (SELECT 1 FROM jsonb_each(CASE WHEN jsonb_typeof(r.payload->'form'->'criteria')='object'
    THEN r.payload->'form'->'criteria' ELSE '{}'::jsonb END) AS c(key,value) WHERE c.value->>'rating'='red')"""
CONCERN_SQL = """EXISTS (SELECT 1 FROM jsonb_each(CASE WHEN jsonb_typeof(r.payload->'form'->'criteria')='object'
    THEN r.payload->'form'->'criteria' ELSE '{}'::jsonb END) AS c(key,value) WHERE c.value->>'rating' IN ('red','amber'))"""


# Ticket attachments live with the review's evidence files under their own section.
TICKET_FILE_SECTION = 'ticket'
TICKET_FILE_MAX_BYTES = 25 * 1024 * 1024
WRITE_DENIED = 'Only the assigned staff member or an admin can add notes and attachments to this ticket.'
UNAVAILABLE_MESSAGE ='The Ticketing system copy of this ticket is unavailable. Please retry.'


def _meeting_date(value):
    try:
        moment = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    except (TypeError, ValueError):
        return 'Not recorded'
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(BUSINESS_ZONE).strftime('%d %b %Y %H:%M') + ' (UK time)'


def _ticket(row):
    """Build one stable general ticket from the server-owned review snapshot."""
    review = row['payload']
    if isinstance(review, str):
        review = json.loads(review)
    stamp = row['requested_at'].isoformat()
    title = (review.get('definition') or {}).get('title') or 'Quality audit'
    meeting = review.get('meeting') or {}
    learner = review.get('learner') or {}
    coach = review.get('coach') or {}
    learner_name = learner.get('name') or 'Not recorded'
    return {
        'id': str(row['ticket_id']), 'qualityStorage': 'quality_review',
        'qualityReviewId': str(row['review_id']),
        'title': (f'Quality review: {title} · {learner_name}' if learner.get('name') else f'Quality review: {title}')[:200],
        'description': (f'Completed Quality audit with at least one Red or Amber rating requires Quality Team review.\n\n'
                        f'Quality form: {title}\nLearner: {learner_name}\n'
                        f'Coach: {coach.get("name") or coach.get("email") or "Not recorded"}\n'
                        f'Meeting: {meeting.get("title") or "Not recorded"}\n'
                        f'Meeting date: {_meeting_date(meeting.get("startsAt"))}\n'
                        f'Review ID: {row["review_id"]}'),
        'category': 'Learning Support', 'priority': 'high',
        'anonymous': False, 'requester': 'Quality reviewer',
        'status': 'open', 'submitted': stamp, 'lastUpdate': stamp,
        'assignedTo': '', 'assignedTeam': 'Quality Team',
        'messages': 0, 'replies': [], 'attachments': [],
        'timeline': [{'event': 'Opened', 'timestamp': stamp, 'detail': 'Quality audit automation'}],
    }


def _pending(row):
    return {
        'id': str(row['ticket_id']), 'publicId': '', 'status': 'Pending synchronization',
        'assignedTo': '', 'assignedAccountId': None, 'notesCount': 0, 'notes': [], 'files': [], 'filesCount': 0,
        'lastUpdate': row['updated_at'].isoformat(),
        'version': _hash([str(row['review_id']), row['state'], row['attempts'], row['updated_at']]),
        'syncPending': True, 'automationPending': True, 'automationError': row['error'],
    }


def _unavailable(row, message=UNAVAILABLE_MESSAGE):
    """One ticket whose Ticketing copy cannot be read; other tickets still load."""
    ticket = row.get('ticket_data') if isinstance(row.get('ticket_data'), dict) else {}
    private = ticket.get(PRIVATE_KEY) if isinstance(ticket.get(PRIVATE_KEY), dict) else {}
    return {
        'id': str(row['ticket_id']), 'publicId': ticket.get('publicId', '') or '', 'status': 'unavailable',
        'assignedTo': ticket.get('assignedTo', '') or '', 'assignedAccountId': private.get('assignedAccountId'),
        'notesCount': len(private.get('notes', []) or []), 'notes': [], 'files': [],
        'filesCount': len(private.get('files', []) or []), 'lastUpdate': ticket.get('lastUpdate'),
        'version': _hash([str(row['review_id']), 'unavailable', str(row.get('updated_at'))]),
        'syncPending': False, 'unavailable': True, 'error': message,
    }


def _private_list(ticket, key):
    private = ticket.get(PRIVATE_KEY) if isinstance(ticket.get(PRIVATE_KEY), dict) else {}
    value = private.get(key)
    return value if isinstance(value, list) else []


def _full(ticket, summary):
    """Ticket summary plus the staff-only notes and attachments the assignee added."""
    files = _private_list(ticket, 'files')
    return {**summary, 'notes': _private_list(ticket, 'notes'), 'files': files, 'filesCount': len(files)}


def can_write(actor, assigned_account_id):
    """Notes and attachments: the assigned staff member, or an admin covering for them."""
    if actor is None:
        return False
    if getattr(actor, 'role', None) == 'admin':
        return True
    return assigned_account_id is not None and getattr(actor, 'pk', None) == assigned_account_id


def _flags(row, summary):
    """Review facts shown beside the ticket; they never change the ticket."""
    return {**summary, 'reviewStatus': row.get('review_status'),
            'redCleared': row.get('has_red') is False,
            'concernCleared': row.get('has_concern') is False}


def _decoded_ticket(row):
    if not row:
        return row
    value = row['ticket_data']
    for _ in range(8):
        if isinstance(value, dict):
            row['ticket_data'] = value
            return row
        if not isinstance(value, str):
            break
        try:
            value = json.loads(value)
        except ValueError:
            break
    raise ReviewUnavailable('A saved Quality ticket has invalid data. Please contact support.')


def _job(connection, review_id, *, lock=False, skip_locked=False, decode=True):
    row = connection.execute('''SELECT t.review_id,t.ticket_id,t.state,t.attempts,t.error,t.ticket_data,
        t.requested_at,t.updated_at,r.payload,r.status AS review_status,
        coalesce(r.payload->>'scope','coaching') AS review_scope,''' + RED_SQL + ''' AS has_red,
        ''' + CONCERN_SQL + ''' AS has_concern
        FROM lms_quality.review_ticket t JOIN lms_quality.review r ON r.id=t.review_id
        WHERE t.review_id=%s''' + (' FOR UPDATE OF t' + (' SKIP LOCKED' if skip_locked else '') if lock else ''),
        [review_id]).fetchone()
    return _decoded_ticket(row) if decode else row


def _save(connection, row, ticket, *, state=None, error=None, attempts=None):
    from psycopg.types.json import Jsonb
    connection.execute('''UPDATE lms_quality.review_ticket SET ticket_data=%s,state=%s,error=%s,
        attempts=%s,updated_at=CURRENT_TIMESTAMP WHERE review_id=%s AND ticket_id=%s''',
        [Jsonb(ticket), state or row['state'], row['error'] if error is None else error,
         row['attempts'] if attempts is None else attempts, row['review_id'], row['ticket_id']])


def process(review_id):
    """Retry-safe creation; a failed external write leaves a durable job.

    Returns 'synced', 'failed', 'busy' (another worker holds the job right
    now), 'skipped' (not a coaching review) or None (no job).
    """
    with connect(write=True) as connection:
        # Never wait on another worker's lock: report it as busy instead.
        row = _job(connection, str(review_id), lock=True, skip_locked=True)
        if not row:
            return 'busy' if _job(connection, str(review_id), decode=False) else None
        if row.get('review_scope', 'coaching') != 'coaching':
            return 'skipped'
        if row['state'] not in {'pending', 'failed'}:
            return row['state']
        attempts = row['attempts'] + 1
        # Not in Ticketing yet: always send the latest saved review snapshot.
        ticket = _ticket(row)
        try:
            assistant_conversations.record_general_quality_ticket(ticket=ticket)
        except assistant_conversations.AssistantConversationSyncError:
            from psycopg.types.json import Jsonb
            connection.execute('''UPDATE lms_quality.review_ticket SET ticket_data=%s,state='failed',
                attempts=%s,error='Ticketing synchronization is pending. Please retry.',
                next_attempt_at=%s,updated_at=CURRENT_TIMESTAMP WHERE review_id=%s''',
                [Jsonb(ticket), attempts,
                 datetime.now(timezone.utc) + timedelta(seconds=min(30 * 2 ** min(attempts - 1, 6), 1800)),
                 review_id])
            return 'failed'
        _save(connection, row, ticket, state='synced', error='', attempts=attempts)
        return 'synced'


def retry_pending(*, limit=100, min_age_seconds=0, budget_seconds=None):
    """Process due jobs one by one; one job's error never stops the batch."""
    if not 1 <= limit <= 1000:
        raise ValueError('Use a limit of 1–1000.')
    with connect() as connection:
        rows = connection.execute('''SELECT t.review_id FROM lms_quality.review_ticket t
            JOIN lms_quality.review r ON r.id=t.review_id
            WHERE t.state IN ('pending','failed') AND t.next_attempt_at<=CURRENT_TIMESTAMP
            AND t.updated_at<=CURRENT_TIMESTAMP - (%s * interval '1 second')
            AND ''' + COACHING_SQL + '''
            ORDER BY t.next_attempt_at,t.review_id LIMIT %s''', [min_age_seconds, limit]).fetchall()
    result = {'synced': 0, 'failed': 0, 'busy': 0, 'deferred': 0}
    started = time.monotonic()
    for row in rows:
        if budget_seconds is not None and time.monotonic() - started >= budget_seconds:
            result['deferred'] += 1
            continue
        try:
            state = process(row['review_id'])
        except (ReviewUnavailable, DatabaseError, support.TicketError):
            logger.warning('Quality review ticket retry failed for one job (%s).', row['review_id'])
            state = 'failed'
        if state in {'synced', 'failed'}:
            result[state] += 1
        elif state == 'busy':
            result['busy'] += 1
    return result


_retry_lock = threading.Lock()
_retry_state = {'last': None}
RETRY_INTERVAL_SECONDS = 60


def _retry_soon():
    """Opportunistic, bounded retry after a ticket list is read.

    There is no scheduler for this app, so loading ticket states nudges due
    jobs in a background thread: at most one run per process per minute, five
    jobs and a 20 second budget, and never on the request's own time.
    """
    if not getattr(settings, 'QUALITY_REVIEW_TICKET_AUTO_RETRY', True):
        return
    last = _retry_state['last']
    if last is not None and time.monotonic() - last < RETRY_INTERVAL_SECONDS:
        return
    if not _retry_lock.acquire(blocking=False):
        return
    _retry_state['last'] = time.monotonic()

    def run():
        try:
            retry_pending(limit=5, min_age_seconds=30, budget_seconds=20)
        except Exception:  # noqa: BLE001 - a background nudge must never crash the worker
            logger.warning('Background Quality review ticket retry failed.', exc_info=True)
        finally:
            connections.close_all()
            _retry_lock.release()

    try:
        threading.Thread(target=run, name='quality-review-ticket-retry', daemon=True).start()
    except RuntimeError:
        _retry_lock.release()


def _validate(row):
    ticket = row['ticket_data'] or {}
    if (ticket.get('id') != str(row['ticket_id']) or
            ticket.get('qualityReviewId') != str(row['review_id']) or
            ticket.get('qualityStorage') != 'quality_review' or
            ticket.get('assignedTeam') != 'Quality Team'):
        raise support.TicketError('The linked Quality audit ticket identity changed.', 409)
    return ticket


def _status_pending(ticket, portal):
    pending = (portal or {}).get('pending') or {}
    return bool(pending and pending.get('requestId') not in ticket.get(PRIVATE_KEY, {}).get('requests', {}))


def _reconcile(ticket, portal):
    """Mirror the Ticketing status locally (deterministic, so versions agree)."""
    remote = str((portal or {}).get('status') or '').lower()
    if not remote or remote == 'unavailable' or _status_pending(ticket, portal) or ticket.get('status') == remote:
        return False
    ticket['status'] = remote
    return True


def _persist_reconciled(changed):
    if not changed:
        return
    try:
        with connect(write=True) as connection:
            for review_id, ticket_id, status in changed:
                connection.execute('''UPDATE lms_quality.review_ticket
                    SET ticket_data=jsonb_set(ticket_data,'{status}',to_jsonb(%s::text))
                    WHERE review_id=%s AND ticket_id=%s AND state='synced' AND jsonb_typeof(ticket_data)='object'
                    AND ticket_data->>'status' IS DISTINCT FROM %s''', [status, review_id, ticket_id, status])
    except (ReviewUnavailable, DatabaseError):
        logger.warning('Quality review ticket status reconciliation was deferred.')


def _portal_lookup(ids):
    """Ticketing rows by LMS ticket id; ids that cannot be identified are omitted."""
    try:
        return _portal_rows(ids)
    except DatabaseError:
        logger.warning('Quality review ticket states could not be read from Ticketing.')
        return {}
    except support.TicketError:
        if len(ids) == 1:
            logger.warning('A Quality review ticket could not be identified in Ticketing (%s).', ids[0])
            return {}
    # One ambiguous Ticketing row must not hide every other ticket.
    result = {}
    for identity in ids:
        result.update(_portal_lookup([identity]))
    return result


def _summaries(rows):
    """Per-row tolerant summaries: one bad ticket never hides the others."""
    result, decoded = {}, []
    for row in rows:
        try:
            decoded.append(_decoded_ticket(row))
        except ReviewUnavailable as error:
            result[str(row['review_id'])] = _flags(row, _unavailable(row, str(error)))
    valid = []
    for row in decoded:
        if row['state'] != 'synced':
            result[str(row['review_id'])] = _flags(row, _pending(row))
            continue
        try:
            valid.append((row, _validate(row)))
        except support.TicketError as error:
            result[str(row['review_id'])] = _flags(row, _unavailable(row, str(error)))
    portal = {}
    if valid:
        portal = _portal_lookup([ticket['id'] for _, ticket in valid])
    changed = []
    for row, ticket in valid:
        remote = portal.get(ticket['id'])
        if not remote:
            result[str(row['review_id'])] = _flags(row, _unavailable(row))
            continue
        try:
            if _reconcile(ticket, remote):
                changed.append((str(row['review_id']), str(row['ticket_id']), ticket['status']))
            summary = _full(ticket, _summary(ticket, remote))
        except support.TicketError as error:
            summary = _unavailable(row, str(error))
        result[str(row['review_id'])] = _flags(row, summary)
    _persist_reconciled(changed)
    return result


@require_access(ACCESS_CURRICULUM)
def collection(request):
    if request.method != 'GET':
        return JsonResponse({'error': 'Method not allowed.'}, status=405)
    try:
        if request.GET.get('index') == '1':
            offset_text = request.GET.get('offset', '0')
            page_size_text = request.GET.get('pageSize', '100')
            if not offset_text.isdecimal() or not page_size_text.isdecimal():
                raise support.TicketError('Choose a valid Quality ticket page.')
            offset = int(offset_text)
            page_size = int(page_size_text)
            if not 0 <= offset <= 100000 or not 1 <= page_size <= 500:
                raise support.TicketError('Choose a valid Quality ticket page.')
            with connect() as connection:
                rows = connection.execute('''SELECT t.review_id,t.ticket_id,t.state,t.attempts,t.error,
                    t.ticket_data,t.requested_at,t.updated_at,r.status AS review_status,
                    ''' + RED_SQL + ''' AS has_red,''' + CONCERN_SQL + ''' AS has_concern,
                    r.payload->'definition'->>'title' AS form_title,
                    r.payload->'coach'->>'name' AS coach_name,
                    r.payload->'learner'->>'name' AS learner_name,
                    r.payload->'meeting'->>'startsAt' AS meeting_starts_at
                    FROM lms_quality.review_ticket t
                    JOIN lms_quality.review r ON r.id=t.review_id
                    WHERE ''' + COACHING_SQL + '''
                    ORDER BY t.requested_at DESC,t.review_id DESC LIMIT %s OFFSET %s''',
                    [page_size + 1, offset]).fetchall()
            page = rows[:page_size]
            summaries = _summaries(page)
            listed = []
            for row in page:
                review_id = str(row['review_id'])
                ticket = {key: value for key, value in summaries[review_id].items() if key not in {'notes', 'files'}}
                listed.append({'reviewId': review_id, 'formTitle': row['form_title'] or 'Quality audit',
                               'coachName': row['coach_name'] or 'Not recorded',
                               'learnerName': row['learner_name'] or 'Not recorded',
                               'meetingStartsAt': row['meeting_starts_at'],
                               'requestedAt': row['requested_at'].isoformat(),
                               'ticket': ticket})
            response = JsonResponse({'tickets': listed,
                                     'nextOffset': offset + page_size if len(rows) > page_size else None})
            if any(row['state'] in {'pending', 'failed'} for row in page):
                _retry_soon()
            response['Cache-Control'] = 'private, no-store'
            return response
        values = request.GET.get('reviews', '').split(',')
        if not 1 <= len(values) <= 200:
            raise support.TicketError('Select up to 200 saved Quality reviews.')
        ids = [str(UUID(value)) for value in values]
        # Existing tickets stay visible whatever the review's current status.
        with connect() as connection:
            rows = connection.execute('''SELECT t.review_id,t.ticket_id,t.state,t.attempts,t.error,
                t.ticket_data,t.requested_at,t.updated_at,r.status AS review_status,''' + RED_SQL + ''' AS has_red,
                ''' + CONCERN_SQL + ''' AS has_concern
                FROM lms_quality.review_ticket t
                JOIN lms_quality.review r ON r.id=t.review_id
                WHERE t.review_id=ANY(%s::uuid[]) AND ''' + COACHING_SQL, [ids]).fetchall()
        response = JsonResponse({'tickets': _summaries(rows)})
        if any(row['state'] in {'pending', 'failed'} for row in rows):
            _retry_soon()
    except (ValueError, TypeError):
        response = JsonResponse({'error': 'Choose valid Quality review IDs.'}, status=400)
    except support.TicketError as error:
        response = JsonResponse({'error': str(error)}, status=error.status)
    except (ReviewUnavailable, DatabaseError):
        response = JsonResponse({'error': 'Quality audit ticket states are unavailable. Please retry.'}, status=503)
    response['Cache-Control'] = 'private, no-store'
    return response


def _read_detail(review_id):
    with connect() as connection:
        row = _job(connection, str(review_id), decode=False)
    if not row or row.get('review_scope', 'coaching') != 'coaching':
        return None
    return _summaries([row])[str(row['review_id'])]


def _finish_status(connection, row, ticket, pending):
    private = ticket.setdefault(PRIVATE_KEY, {})
    requests = private.setdefault('requests', {})
    if pending['requestId'] in requests:
        return
    if ticket.get('lastUpdate') != pending['baseLocalVersion']:
        raise support.TicketError('The LMS ticket changed during synchronization. Refresh the ticket.', 409)
    ticket['status'] = pending['status'].lower()
    ticket['lastUpdate'] = datetime.now(timezone.utc).isoformat()
    ticket.setdefault('timeline', []).append(dict(event=pending['status'], timestamp=ticket['lastUpdate'], detail=pending['actor']))
    requests[pending['requestId']] = pending['hash']
    _save(connection, row, ticket)


def _update(review_id, body, actor):
    action = body.get('action')
    allowed = {'status': {'status'}, 'assign': {'accountId'}, 'note': {'body'}, 'sync': set()}
    if action not in allowed or set(body) != {'action', 'requestId', 'expectedVersion'} | allowed[action]:
        raise support.TicketError('Invalid Quality ticket action.')
    try:
        request_id = str(UUID(body['requestId']))
    except (ValueError, TypeError, AttributeError):
        raise support.TicketError('Use a valid request ID.') from None
    if not isinstance(body['expectedVersion'], str) or len(body['expectedVersion']) != 64:
        raise support.TicketError('Refresh the ticket before updating it.')
    request_hash = _hash([str(review_id), actor.pk, {key: value for key, value in body.items() if key != 'expectedVersion'}])
    if action == 'status' and body['status'] not in {'Open', 'Closed'}:
        raise support.TicketError('Select Open or Closed.')
    if action == 'note' and (not isinstance(body['body'], str) or not body['body'].strip() or len(body['body']) > 4000):
        raise support.TicketError('Enter an internal note of at most 4000 characters.')
    assignee = None
    if action == 'assign' and body['accountId'] is not None:
        if type(body['accountId']) is not int:
            raise support.TicketError('Select an active staff account.')
        assignee = LoginAccount.objects.filter(pk=body['accountId'], is_active=True,
                                                subject_type='staff', role__in=['staff', 'admin']).first()
        if not assignee:
            raise support.TicketError('Select an active staff account.')

    if action == 'sync':
        with connect() as connection:
            queued = _job(connection, str(review_id), decode=False)
        # Creating the Ticketing copy is idempotent, so a retry never needs the
        # caller's version: background attempts only change attempts/updated_at.
        if (queued and queued.get('review_scope', 'coaching') == 'coaching'
                and queued['state'] in {'pending', 'failed'}):
            state = process(review_id)
            if state == 'busy':
                raise support.TicketError('Quality ticket synchronization is already running. Please retry in a moment.', 503)
            if state != 'synced':
                raise support.TicketError('Automatic Quality ticket synchronization is still pending. Please retry.', 503)
            return _read_detail(review_id)

    with connect(write=True) as connection:
        row = _job(connection, str(review_id), lock=True)
        # A ticket stays manageable even if its review was later saved as a draft.
        if not row or row.get('review_scope', 'coaching') != 'coaching':
            raise support.TicketError('This Quality review has no ticket.', 404)
        if row['state'] != 'synced':
            raise support.TicketError('Finish ticket synchronization before updating it.', 409)
        ticket = _validate(row)
        if action == 'note' and not can_write(actor, ticket.get(PRIVATE_KEY, {}).get('assignedAccountId')):
            raise support.TicketError(WRITE_DENIED, 403)
        requests = ticket.get(PRIVATE_KEY, {}).get('requests', {})
        portal = _portal_rows([ticket['id']]).get(ticket['id'])
        if not portal:
            raise support.TicketError(UNAVAILABLE_MESSAGE, 503)
        if _reconcile(ticket, portal):
            _save(connection, row, ticket)
        current = _summary(ticket, portal)
        if request_id in requests:
            if requests[request_id] != request_hash:
                raise support.TicketError('This request ID belongs to another action.', 409)
            return _flags(row, _full(ticket, current))
        pending = (portal or {}).get('pending') or {}
        if current['syncPending']:
            if action != 'sync' and (pending.get('requestId') != request_id or pending.get('hash') != request_hash):
                raise support.TicketError('Finish the pending ticket synchronization before making another change.', 409)
            if portal['status'] != pending.get('status'):
                raise support.TicketError('The Ticketing system status changed. Reconcile the linked ticket.', 409)
            _finish_status(connection, row, ticket, pending)
            return _flags(row, _full(ticket, _summary(ticket, portal)))
        if action == 'sync':
            # Nothing to synchronize: return the current state whatever version the caller held.
            return _flags(row, _full(ticket, current))
        if body['expectedVersion'] != current['version']:
            raise support.TicketError('The ticket changed. Refresh before saving. Your note has been kept.', 409)
        now = datetime.now(timezone.utc).isoformat()
        if action == 'status':
            with transaction.atomic(using='assistant_conversations'):
                latest = _portal_rows([ticket['id']], lock=True).get(ticket['id'])
                if not latest:
                    raise support.TicketError(UNAVAILABLE_MESSAGE, 503)
                if _summary(ticket, latest)['version'] != current['version']:
                    raise support.TicketError('The Ticketing system ticket changed. Refresh before saving.', 409)
                pending = dict(requestId=request_id, hash=request_hash, status=body['status'],
                               actor=actor.display_name or actor.email, baseLocalVersion=ticket.get('lastUpdate'))
                with connections['assistant_conversations'].cursor() as cursor:
                    cursor.execute(f"UPDATE {PORTAL_TABLE} SET status=%s, closed_at=CASE WHEN %s='Closed' THEN NOW() ELSE NULL END, "
                                   "updated_at=NOW(),metadata=jsonb_set(COALESCE(metadata::jsonb,'{}'::jsonb),'{lms_quality_status_update}',%s::jsonb) "
                                   'WHERE id=%s', [body['status'], body['status'], json.dumps(pending), latest['pk']])
                portal = _portal_rows([ticket['id']]).get(ticket['id'])
            _finish_status(connection, row, ticket, pending)
        else:
            requests = ticket.setdefault(PRIVATE_KEY, {}).setdefault('requests', {})
            if action == 'assign':
                ticket['assignedTo'] = (assignee.display_name or assignee.email) if assignee else ''
                ticket[PRIVATE_KEY]['assignedAccountId'] = assignee.pk if assignee else None
                ticket.setdefault('timeline', []).append(dict(event='Assigned', timestamp=now,
                    detail=f'{actor.display_name or actor.email}: {ticket["assignedTo"] or "Unassigned"}'))
            else:
                ticket[PRIVATE_KEY].setdefault('notes', []).append(dict(id=request_id, body=body['body'].strip(),
                    author=actor.display_name or actor.email, createdAt=now))
            requests[request_id] = request_hash
            ticket['lastUpdate'] = now
            _save(connection, row, ticket)
        return _flags(row, _full(ticket, _summary(ticket, portal)))


@csrf_protect
@require_access(ACCESS_CURRICULUM)
def detail(request, review_id):
    if request.method not in {'GET', 'POST'}:
        return JsonResponse({'error': 'Method not allowed.'}, status=405)
    try:
        actor = authenticate_request(request)
        if request.method == 'GET':
            ticket = _read_detail(review_id)
            assignees = list(LoginAccount.objects.filter(is_active=True, subject_type='staff',
                role__in=['staff', 'admin']).order_by('display_name', 'id').values('id', 'display_name', 'email'))
            payload = {'ticket': ticket, 'assignees': [
                {'id': row['id'], 'name': row['display_name'] or row['email']} for row in assignees]}
        else:
            if len(request.body) > 12000:
                raise support.TicketError('The ticket request is too large.', 413)
            body = json.loads(request.body)
            if not isinstance(body, dict):
                raise support.TicketError('Send a JSON object.')
            payload = {'ticket': _update(review_id, body, actor)}
        # Tells the page whether this viewer may add notes and attachments (the server still enforces it).
        payload['canWrite'] = bool(payload['ticket']) and can_write(actor, payload['ticket'].get('assignedAccountId'))
        response = JsonResponse(payload)
    except support.TicketError as error:
        response = JsonResponse({'error': str(error)}, status=error.status)
    except (ValueError, TypeError, UnicodeDecodeError):
        response = JsonResponse({'error': 'Invalid Quality ticket request.'}, status=400)
    except (ReviewUnavailable, DatabaseError):
        response = JsonResponse({'error': 'Quality audit tickets are unavailable. Your changes have been kept; retry to confirm synchronization.'}, status=503)
    response['Cache-Control'] = 'private, no-store'
    return response

def _add_file(review_id, upload, actor):
    """Attach one evidence file to a synced ticket; re-sending the same file is a no-op."""
    from pathlib import PurePosixPath
    import re
    if not upload or not 0 < upload.size <= TICKET_FILE_MAX_BYTES:
        raise support.TicketError('Choose a file of up to 25 MB.')
    filename = re.sub(r'[\x00-\x1f\x7f]', '', PurePosixPath(upload.name.replace('\\', '/')).name)[:200] or 'ticket-file'
    content = upload.read(TICKET_FILE_MAX_BYTES + 1)
    if len(content) != upload.size:
        raise support.TicketError('The file could not be read completely. Please retry.')
    def checked(connection, *, lock):
        row = _job(connection, str(review_id), lock=lock)
        if not row or row.get('review_scope', 'coaching') != 'coaching':
            raise support.TicketError('This Quality review has no ticket.', 404)
        if row['state'] != 'synced':
            raise support.TicketError('Finish ticket synchronization before adding attachments.', 409)
        ticket = _validate(row)
        if not can_write(actor, ticket.get(PRIVATE_KEY, {}).get('assignedAccountId')):
            raise support.TicketError(WRITE_DENIED, 403)
        return row, ticket

    # Check first without a lock, store the file (it locks the review row), then lock the
    # ticket and check again: never hold the ticket lock while waiting on the review.
    with connect() as connection:
        checked(connection, lock=False)
    try:
        saved = save_evidence(str(review_id), TICKET_FILE_SECTION, filename, content, 'application/octet-stream')
    except ReviewConflict as error:
        raise support.TicketError(str(error), 409) from None
    with connect(write=True) as connection:
        row, ticket = checked(connection, lock=True)
        portal = _portal_rows([ticket['id']]).get(ticket['id'])
        if not portal:
            raise support.TicketError(UNAVAILABLE_MESSAGE, 503)
        files = ticket.setdefault(PRIVATE_KEY, {}).setdefault('files', [])
        if not any(item.get('id') == saved['id'] for item in files if isinstance(item, dict)):
            now = datetime.now(timezone.utc).isoformat()
            files.append(dict(id=saved['id'], filename=saved['filename'], size=saved['size'],
                              author=actor.display_name or actor.email, createdAt=now))
            ticket.setdefault('timeline', []).append(dict(event='Attachment added', timestamp=now,
                detail=f'{actor.display_name or actor.email}: {saved["filename"]}'))
            ticket['lastUpdate'] = now
            _save(connection, row, ticket)
        return _flags(row, _full(ticket, _summary(ticket, portal)))


@csrf_protect
@require_access(ACCESS_CURRICULUM)
def files(request, review_id):
    """POST one attachment (multipart field "file") to a Quality ticket."""
    if request.method != 'POST':
        return JsonResponse({'error': 'Method not allowed.'}, status=405)
    try:
        actor = authenticate_request(request)
        ticket = _add_file(review_id, request.FILES.get('file'), actor)
        response = JsonResponse({'ticket': ticket, 'canWrite': True}, status=201)
    except support.TicketError as error:
        response = JsonResponse({'error': str(error)}, status=error.status)
    except (ReviewUnavailable, DatabaseError):
        response = JsonResponse({'error': 'The attachment could not be saved. Please retry.'}, status=503)
    response['Cache-Control'] = 'private, no-store'
    return response
