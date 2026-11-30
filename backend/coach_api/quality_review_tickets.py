"""Quality Team tickets owned by saved Quality reviews, never Feedback responses.

New completions with a Red rating queue a job. Historical completed reviews
with a Red rating can be backfilled by the explicit management command.
The job lives with the review so failed Ticketing synchronization is visible
and retryable without creating another ticket or changing the review.
"""
from datetime import datetime, timedelta, timezone
import json
from uuid import UUID

from django.db import DatabaseError, transaction
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_protect

from engagement_api.quality_ticket_management import PRIVATE_KEY, PORTAL_TABLE, _hash, _portal_rows, _summary
from django.db import connections
from learner_api import assistant_conversations, support_tickets as support
from learner_api.constants import ACCESS_CURRICULUM
from login.models import LoginAccount
from login.permissions import authenticate_request, require_access

from .quality_review_store import ReviewUnavailable, connect


def _ticket(row):
    """Build one stable general ticket from the server-owned review snapshot."""
    review = row['payload']
    if isinstance(review, str):
        review = json.loads(review)
    stamp = row['requested_at'].isoformat()
    title = (review.get('definition') or {}).get('title') or 'Quality audit'
    meeting = review.get('meeting') or {}
    return {
        'id': str(row['ticket_id']), 'qualityStorage': 'quality_review',
        'qualityReviewId': str(row['review_id']),
        'title': f'Quality review: {title}'[:200],
        'description': (f'Completed Quality audit with at least one Red rating requires Quality Team review.\n\n'
                        f'Quality form: {title}\nMeeting: {meeting.get("title") or "Not recorded"}\n'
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
        'assignedTo': '', 'assignedAccountId': None, 'notesCount': 0, 'notes': [],
        'lastUpdate': row['updated_at'].isoformat(),
        'version': _hash([str(row['review_id']), row['state'], row['attempts'], row['updated_at']]),
        'syncPending': True, 'automationPending': True, 'automationError': row['error'],
    }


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


def _job(connection, review_id, *, lock=False):
    return _decoded_ticket(connection.execute('''SELECT t.review_id,t.ticket_id,t.state,t.attempts,t.error,t.ticket_data,
        t.requested_at,t.updated_at,r.payload,r.status AS review_status
        FROM lms_quality.review_ticket t JOIN lms_quality.review r ON r.id=t.review_id
        WHERE t.review_id=%s''' + (' FOR UPDATE OF t' if lock else ''), [review_id]).fetchone())


def _save(connection, row, ticket, *, state=None, error=None, attempts=None):
    from psycopg.types.json import Jsonb
    connection.execute('''UPDATE lms_quality.review_ticket SET ticket_data=%s,state=%s,error=%s,
        attempts=%s,updated_at=CURRENT_TIMESTAMP WHERE review_id=%s AND ticket_id=%s''',
        [Jsonb(ticket), state or row['state'], row['error'] if error is None else error,
         row['attempts'] if attempts is None else attempts, row['review_id'], row['ticket_id']])


def process(review_id):
    """Retry-safe creation; a failed external write leaves a durable job."""
    with connect(write=True) as connection:
        row = _job(connection, str(review_id), lock=True)
        if not row or row['state'] not in {'pending', 'failed'}:
            return row['state'] if row else None
        attempts = row['attempts'] + 1
        ticket = row['ticket_data'] or _ticket(row)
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


def retry_pending(*, limit=100):
    if not 1 <= limit <= 1000:
        raise ValueError('Use a limit of 1–1000.')
    with connect() as connection:
        rows = connection.execute('''SELECT review_id FROM lms_quality.review_ticket
            WHERE state IN ('pending','failed') AND next_attempt_at<=CURRENT_TIMESTAMP
            ORDER BY next_attempt_at,review_id LIMIT %s''', [limit]).fetchall()
    result = {'synced': 0, 'failed': 0, 'busy': 0}
    for row in rows:
        state = process(row['review_id'])
        result[state if state in result else 'busy'] += 1
    return result


def _validate(row):
    ticket = row['ticket_data'] or {}
    if (ticket.get('id') != str(row['ticket_id']) or
            ticket.get('qualityReviewId') != str(row['review_id']) or
            ticket.get('qualityStorage') != 'quality_review' or
            ticket.get('assignedTeam') != 'Quality Team'):
        raise support.TicketError('The linked Quality audit ticket identity changed.', 409)
    return ticket


def _result(row, portal):
    if row['state'] in {'pending', 'failed'}:
        return _pending(row)
    ticket = _validate(row)
    return {**_summary(ticket, portal), 'notes': ticket.get(PRIVATE_KEY, {}).get('notes', [])}


def _summaries(rows):
    rows = [_decoded_ticket(row) for row in rows]
    synced = [row for row in rows if row['state'] == 'synced']
    tickets = {str(row['review_id']): _validate(row) for row in synced}
    portal = _portal_rows([ticket['id'] for ticket in tickets.values()])
    return {str(row['review_id']): (_result(row, portal.get(str(row['ticket_id'])))
            if row['state'] == 'synced' else _pending(row)) for row in rows}


@require_access(ACCESS_CURRICULUM)
def collection(request):
    if request.method != 'GET':
        return JsonResponse({'error': 'Method not allowed.'}, status=405)
    try:
        values = request.GET.get('reviews', '').split(',')
        if not 1 <= len(values) <= 200:
            raise support.TicketError('Select up to 200 saved Quality reviews.')
        ids = [str(UUID(value)) for value in values]
        with connect() as connection:
            rows = connection.execute('''SELECT t.review_id,t.ticket_id,t.state,t.attempts,t.error,
                t.ticket_data,t.requested_at,t.updated_at FROM lms_quality.review_ticket t
                JOIN lms_quality.review r ON r.id=t.review_id
                WHERE t.review_id=ANY(%s::uuid[]) AND r.status='completed'
                AND coalesce(r.payload->>'scope','coaching')='coaching' ''', [ids]).fetchall()
        response = JsonResponse({'tickets': _summaries(rows)})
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
        row = _job(connection, str(review_id))
    if not row or row['review_status'] != 'completed':
        return None
    review = row['payload']
    if isinstance(review, str):
        review = json.loads(review)
    if review.get('scope', 'coaching') != 'coaching':
        return None
    portal = _portal_rows([str(row['ticket_id'])]) if row['state'] == 'synced' else {}
    return _result(row, portal.get(str(row['ticket_id'])))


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
            queued = _job(connection, str(review_id))
        if queued and queued['state'] in {'pending', 'failed'} and body['expectedVersion'] == _pending(queued)['version']:
            if process(review_id) != 'synced':
                raise support.TicketError('Automatic Quality ticket synchronization is still pending. Please retry.', 503)
            return _read_detail(review_id)

    with connect(write=True) as connection:
        row = _job(connection, str(review_id), lock=True)
        if not row or row['review_status'] != 'completed':
            raise support.TicketError('This Quality review has no ticket.', 404)
        review = row['payload']
        if isinstance(review, str):
            review = json.loads(review)
        if review.get('scope', 'coaching') != 'coaching':
            raise support.TicketError('This Quality review has no ticket.', 404)
        if row['state'] != 'synced':
            raise support.TicketError('Finish ticket synchronization before updating it.', 409)
        ticket = _validate(row)
        requests = ticket.get(PRIVATE_KEY, {}).get('requests', {})
        portal = _portal_rows([ticket['id']]).get(ticket['id'])
        current = _summary(ticket, portal)
        if request_id in requests:
            if requests[request_id] != request_hash:
                raise support.TicketError('This request ID belongs to another action.', 409)
            return {**current, 'notes': ticket.get(PRIVATE_KEY, {}).get('notes', [])}
        pending = (portal or {}).get('pending') or {}
        if current['syncPending']:
            if action != 'sync' and (pending.get('requestId') != request_id or pending.get('hash') != request_hash):
                raise support.TicketError('Finish the pending ticket synchronization before making another change.', 409)
            if action == 'sync' and body['expectedVersion'] != current['version']:
                raise support.TicketError('The ticket changed. Refresh before retrying synchronization.', 409)
            if portal['status'] != pending.get('status'):
                raise support.TicketError('The Ticketing system status changed. Reconcile the linked ticket.', 409)
            _finish_status(connection, row, ticket, pending)
            return {**_summary(ticket, portal), 'notes': ticket.get(PRIVATE_KEY, {}).get('notes', [])}
        if body['expectedVersion'] != current['version']:
            raise support.TicketError('The ticket changed. Refresh before saving. Your note has been kept.', 409)
        if action == 'sync':
            return {**current, 'notes': ticket.get(PRIVATE_KEY, {}).get('notes', [])}
        now = datetime.now(timezone.utc).isoformat()
        if action == 'status':
            with transaction.atomic(using='assistant_conversations'):
                latest = _portal_rows([ticket['id']], lock=True).get(ticket['id'])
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
        return {**_summary(ticket, portal), 'notes': ticket.get(PRIVATE_KEY, {}).get('notes', [])}


@csrf_protect
@require_access(ACCESS_CURRICULUM)
def detail(request, review_id):
    if request.method not in {'GET', 'POST'}:
        return JsonResponse({'error': 'Method not allowed.'}, status=405)
    try:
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
            payload = {'ticket': _update(review_id, body, authenticate_request(request))}
        response = JsonResponse(payload)
    except support.TicketError as error:
        response = JsonResponse({'error': str(error)}, status=error.status)
    except (ValueError, TypeError, UnicodeDecodeError):
        response = JsonResponse({'error': 'Invalid Quality ticket request.'}, status=400)
    except (ReviewUnavailable, DatabaseError):
        response = JsonResponse({'error': 'Quality audit tickets are unavailable. Your changes have been kept; retry to confirm synchronization.'}, status=503)
    response['Cache-Control'] = 'private, no-store'
    return response
