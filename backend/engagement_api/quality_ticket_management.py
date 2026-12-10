"""Quality-only management of server-linked feedback tickets. No mail or Graph."""
from hashlib import sha256
import json
import logging
import re
from uuid import UUID

from django.db import DatabaseError, connections, transaction
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_protect

from learner_api import support_tickets as support
from learner_api.constants import ACCESS_CURRICULUM, ACCESS_SUPER_ADMIN
from login.models import LoginAccount
from login.permissions import authenticate_request, require_access

from .models import FeedbackQualityTicket, FeedbackResponse
from .quality_tickets import CLASSIFICATION_KEY, TEST_FORM_TITLE_PATTERN, quality_ticket_id
from .quality_ticket_schema import automation_schema_ready, support_ticket_owner_sql

logger = logging.getLogger(__name__)

PRIVATE_KEY = '_qualityManagement'
PORTAL_TABLE = 'public.tickets'
UNAVAILABLE_STATUS = 'unavailable'
UNAVAILABLE_ERROR = 'The Ticketing system copy is unavailable or no longer assigned to the Quality Team.'


def _hash(value):
    return sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


def _portal_rows(ids, *, lock=False):
    """Portal rows keyed by LMS ticket id.

    A row that is not assigned to the Quality Team, or an LMS id linked to more
    than one portal row, is logged and omitted: callers treat that one ticket
    as unavailable instead of failing the whole batch.
    """
    if not ids:
        return {}
    if 'assistant_conversations' not in connections.databases:
        raise support.TicketError('The Ticketing system connection is not configured.', 503)
    with connections['assistant_conversations'].cursor() as cursor:
        cursor.execute(
            f"SELECT metadata->>'lms_ticket_id',id,public_id,status,assigned_team,updated_at,"
            f"metadata->'lms_quality_status_update' FROM {PORTAL_TABLE} "
            "WHERE metadata->>'lms_ticket_id'=ANY(%s)" + (' FOR UPDATE' if lock else ''), [ids],
        )
        result, rejected = {}, set()
        for identity, pk, public_id, status, team, updated, pending in cursor.fetchall():
            if identity in result or identity in rejected:
                logger.warning('Quality ticket %s is linked to more than one Ticketing system row; omitted.', identity)
                rejected.add(identity)
                continue
            if team != 'Quality Team':
                logger.warning('Quality ticket %s is no longer assigned to the Quality Team in the Ticketing system; omitted.', identity)
                rejected.add(identity)
                continue
            if isinstance(pending, str):
                pending = json.loads(pending)
            result[identity] = dict(pk=pk, publicId=public_id, status=status, updatedAt=str(updated), pending=pending)
        for identity in rejected:
            result.pop(identity, None)
        return result


def _validate_owner(ticket, learner_id, response):
    identity_matches = (ticket.get('feedbackResponseId') == response.pk if ticket.get('feedbackStorage') == 'feedback'
                        else str(learner_id) == str(response.enrolment_id))
    if (not identity_matches or ticket.get('assignedTeam') != 'Quality Team'
            or ticket.get('id') != str(quality_ticket_id(response.pk))):
        raise support.TicketError('The linked Quality ticket does not match this feedback response.', 409)


def _unavailable(ticket, error=UNAVAILABLE_ERROR):
    private = ticket.get(PRIVATE_KEY, {})
    return {
        'id': ticket['id'], 'publicId': '', 'status': UNAVAILABLE_STATUS,
        'assignedTo': ticket.get('assignedTo', ''), 'assignedAccountId': private.get('assignedAccountId'),
        'notesCount': len(private.get('notes', [])), 'lastUpdate': ticket.get('lastUpdate'),
        'version': _hash([ticket, UNAVAILABLE_STATUS]), 'syncPending': False,
        'unavailable': True, 'error': error,
    }


def _summary(ticket, portal):
    """Summary of one ticket. A missing portal row yields status 'unavailable' plus an `error`."""
    if not portal:
        return _unavailable(ticket)
    private = ticket.get(PRIVATE_KEY, {})
    requests = private.get('requests', {})
    pending = portal.get('pending') or {}
    return {
        'id': ticket['id'], 'publicId': portal['publicId'], 'status': portal['status'],
        'assignedTo': ticket.get('assignedTo', ''), 'assignedAccountId': private.get('assignedAccountId'),
        'notesCount': len(private.get('notes', [])), 'lastUpdate': ticket.get('lastUpdate'),
        'version': _hash([ticket, portal['status'], portal['updatedAt']]),
        'syncPending': bool(pending and pending.get('requestId') not in requests),
    }


def _now_positive(ticket, job=None):
    source = job.ticket_data if job is not None and job.ticket_data else ticket
    return (source or {}).get(CLASSIFICATION_KEY) == 'positive'


def _jobs(**filters):
    if not automation_schema_ready():
        return FeedbackQualityTicket.objects.none()
    return FeedbackQualityTicket.objects.filter(**filters)


def _pending_creation(job, response):
    """Queue membership alone does not imply that this response needs a ticket.

    Completion queues every score band for durable worker processing. Until the
    worker runs, only Neutral/Negative responses can have a pending new ticket.
    Keep retries visible for an actual stored ticket even if its score changed.
    """
    if job is None or job.state not in {'pending', 'failed'}:
        return False
    if job.ticket_data:
        return True
    from .feedback import quality_ticket_classification
    return quality_ticket_classification(response) in {'negative', 'neutral'}


def summaries(records, *, automation_ready=None):
    """Batch-read only the response IDs already admitted by the quality report.

    Problems are reported per row (status 'unavailable'); one bad ticket never
    fails the batch.
    """
    if not records:
        return {}
    responses = {str(quality_ticket_id(row.pk)): row for row in FeedbackResponse.objects.filter(
        pk__in=[row['responseId'] for row in records], status='completed',
    ).only('id', 'enrolment_id', 'status')}
    with connections['enrolment'].cursor() as cursor:
        owner, join = support_ticket_owner_sql()
        cursor.execute(f'SELECT t.data,{owner} FROM {support.TABLE} t{join} WHERE t.id=ANY(%s::uuid[])', [list(responses)])
        tickets = [(support.unpack(row), row[1]) for row in cursor.fetchall()]
    if automation_ready is None:
        automation_ready = automation_schema_ready()
    jobs = ({str(job.ticket_id): job for job in FeedbackQualityTicket.objects.filter(response_id__in=[row.pk for row in responses.values()])}
            if automation_ready else {})
    stored = {ticket['id'] for ticket, _ in tickets}
    tickets.extend((job.ticket_data, None) for identity, job in jobs.items() if identity not in stored
                   and job.ticket_data.get('feedbackStorage') == 'feedback')
    portal = _portal_rows([ticket['id'] for ticket, _ in tickets])
    result = {}
    for ticket, learner_id in tickets:
        response = responses.get(ticket.get('id'))
        if response is None:
            continue
        job = jobs.get(ticket['id'])
        try:
            _validate_owner(ticket, learner_id, response)
        except support.TicketError as exc:
            logger.warning('Quality ticket for feedback response %s failed its ownership check.', response.pk)
            result[str(response.pk)] = _unavailable(ticket, str(exc))
            continue
        if not portal.get(ticket['id']) and job and job.state in {'pending', 'failed'}:
            result[str(response.pk)] = pending_summary(job)
        else:
            result[str(response.pk)] = {**_summary(ticket, portal.get(ticket['id'])),
                                        'responseNowPositive': _now_positive(ticket, job)}
    for job in jobs.values():
        response = responses[str(quality_ticket_id(job.response_id))]
        if str(job.response_id) not in result and _pending_creation(job, response):
            result[str(job.response_id)] = pending_summary(job)
    return result


def pending_summary(job):
    """A queued ticket is explicit partial work, never a fabricated Open ticket."""
    return {'id': str(job.ticket_id), 'publicId': '', 'status': 'Pending synchronization',
        'assignedTo': '', 'assignedAccountId': None, 'notesCount': 0, 'notes': [],
        'lastUpdate': job.updated_at.isoformat(), 'version': _hash([job.response_id, job.state, job.attempts, job.updated_at]),
        'syncPending': True, 'automationPending': True, 'automationError': job.error}


def _eligible_assignees(account_ids=None):
    """Active staff who can open Feedbacks (curriculum or super-admin access)."""
    from learner_api.models import StaffUser
    from login.identity import accesses_for_staff
    query = LoginAccount.objects.filter(is_active=True, subject_type='staff', role__in=['staff', 'admin'])
    if account_ids is not None:
        query = query.filter(pk__in=account_ids)
    accounts = list(query.order_by('display_name', 'id'))
    rows = {row.pk: row for row in StaffUser.objects.filter(
        pk__in=[account.subject_id for account in accounts]).only('access', 'access_extra')}
    allowed = {ACCESS_CURRICULUM, ACCESS_SUPER_ADMIN}
    return [account for account in accounts
            if account.subject_id in rows and accesses_for_staff(rows[account.subject_id]) & allowed]


@require_access(ACCESS_CURRICULUM)
def collection(request):
    if request.method != 'GET':
        return JsonResponse({'error': 'Method not allowed.'}, status=405)
    try:
        values = request.GET.get('responses', '').split(',')
        if not 1 <= len(values) <= 200 or any(not value.isdecimal() or len(value) > 18 or int(value) < 1 for value in values):
            raise support.TicketError('Select up to 200 valid feedback responses.')
        records = list(FeedbackResponse.objects.filter(pk__in=[int(value) for value in values], status='completed')
                       .exclude(form__title__iregex=TEST_FORM_TITLE_PATTERN).values('pk'))
        automation_ready = automation_schema_ready()
        result = JsonResponse({'tickets': summaries([{'responseId': row['pk']} for row in records], automation_ready=automation_ready),
                               'automationReady': automation_ready})
    except support.TicketError as exc:
        result = JsonResponse({'error': str(exc)}, status=exc.status)
    except DatabaseError:
        result = JsonResponse({'error': 'Quality ticket states could not be loaded. Please retry.'}, status=503)
    result['Cache-Control'] = 'private, no-store'
    return result


def _read_local(response, *, lock=False):
    with connections['enrolment'].cursor() as cursor:
        owner, join = support_ticket_owner_sql()
        cursor.execute(f'SELECT t.data,{owner} FROM {support.TABLE} t{join} WHERE t.id=%s' + (' FOR UPDATE OF t' if lock else ''),
                       [str(quality_ticket_id(response.pk))])
        row = cursor.fetchone()
    if not row:
        query = _jobs(response_id=response.pk)
        job = (query.select_for_update() if lock else query).first()
        if job is None or job.ticket_data.get('feedbackStorage') != 'feedback':
            return None
        ticket = job.ticket_data
        _validate_owner(ticket, None, response)
        return ticket
    ticket = support.unpack(row)
    _validate_owner(ticket, row[1], response)
    return ticket


def _status_key(value):
    return re.sub(r'[\s_-]+', '', str(value or '')).casefold()


def _result(ticket, portal, job=None):
    summary = _summary(ticket, portal)
    local = ticket.get('status')
    return {
        **summary, 'notes': ticket.get(PRIVATE_KEY, {}).get('notes', []),
        # Learner replies and support-desk status changes live on the LMS record;
        # Quality staff must see them even though they are not portal fields.
        'replies': [{'id': reply.get('id'), 'sender': reply.get('sender', ''), 'senderRole': reply.get('senderRole', ''),
                     'body': reply.get('body', ''), 'timestamp': reply.get('timestamp'),
                     'attachments': len(reply.get('attachments', []))} for reply in ticket.get('replies', [])],
        'localStatus': local,
        'statusMismatch': bool(portal and not summary['syncPending'] and local
                               and _status_key(local) != _status_key(portal['status'])),
        'responseNowPositive': _now_positive(ticket, job),
    }


def _save_local(ticket):
    if ticket.get('feedbackStorage') == 'feedback':
        FeedbackQualityTicket.objects.filter(response_id=ticket['feedbackResponseId'], ticket_id=ticket['id']).update(
            ticket_data=ticket, updated_at=timezone.now())
        return
    with connections['enrolment'].cursor() as cursor:
        cursor.execute(f'UPDATE {support.TABLE} SET data=%s::jsonb WHERE id=%s', [json.dumps(ticket), ticket['id']])


def _finish_status(ticket, pending):
    private = ticket.setdefault(PRIVATE_KEY, {})
    requests = private.setdefault('requests', {})
    if pending['requestId'] in requests:
        return
    if ticket.get('lastUpdate') != pending['baseLocalVersion']:
        raise support.TicketError('The LMS ticket changed during synchronization. Refresh and reconcile the ticket.', 409)
    ticket['status'] = pending['status'].lower()
    ticket['lastUpdate'] = timezone.now().isoformat()
    ticket.setdefault('timeline', []).append(dict(event=pending['status'], timestamp=ticket['lastUpdate'], detail=pending['actor']))
    requests[pending['requestId']] = pending['hash']
    _save_local(ticket)


def _actor_label(actor):
    return getattr(actor, 'display_name', '') or getattr(actor, 'email', '') or 'Quality reviewer'


def update(response, body, actor):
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
    request_hash = _hash([response.pk, actor.pk, {k: v for k, v in body.items() if k != 'expectedVersion'}])
    if action == 'status' and body['status'] not in {'Open', 'Pending', 'Closed'}:
        raise support.TicketError('Select Open, Pending or Closed.')
    if action == 'note' and (not isinstance(body['body'], str) or not body['body'].strip() or len(body['body']) > 4000):
        raise support.TicketError('Enter an internal note of at most 4000 characters.')
    assignee = None
    if action == 'assign' and body['accountId'] is not None:
        if type(body['accountId']) is not int:
            raise support.TicketError('Select an active staff account.')
        assignee = next(iter(_eligible_assignees([body['accountId']])), None)
        if not assignee:
            raise support.TicketError('Select an active staff member with Quality (curriculum) access.')
    if action == 'sync':
        job = _jobs(response_id=response.pk, state__in=['pending', 'failed']).first()
        if job and body['expectedVersion'] == pending_summary(job)['version']:
            from .quality_ticket_automation import process_response
            state = process_response(response.pk)
            if state != 'synced':
                raise support.TicketError('Automatic Quality ticket synchronization is still pending. Please retry.', 503)
            saved = _read_local(response)
            return _result(saved, _portal_rows([saved['id']]).get(saved['id']))
    # The general-record lock and legacy support-record lock use the same order
    # as creation/reconciliation, without changing the caller's record identity.
    with transaction.atomic(using='default'), transaction.atomic(using='enrolment'):
        ticket = _read_local(response, lock=True)
        if ticket is None:
            raise support.TicketError('This response has no Quality ticket.', 404)
        requests = ticket.get(PRIVATE_KEY, {}).get('requests', {})
        portal = _portal_rows([ticket['id']]).get(ticket['id'])
        current = _summary(ticket, portal)
        if request_id in requests:
            if requests[request_id] != request_hash:
                raise support.TicketError('This request ID belongs to another action.', 409)
            return _result(ticket, portal)
        if portal is None:
            raise support.TicketError(f'{UNAVAILABLE_ERROR} Changes cannot be saved until it is restored.', 503)
        pending = portal.get('pending') or {}
        if current['syncPending']:
            if action != 'sync' and (pending.get('requestId') != request_id or pending.get('hash') != request_hash):
                raise support.TicketError('Finish the pending ticket synchronization before making another change.', 409)
            if action == 'sync' and body['expectedVersion'] != current['version']:
                raise support.TicketError('The ticket changed. Refresh before retrying synchronization.', 409)
            if portal['status'] == pending.get('status') and ticket.get('lastUpdate') == pending.get('baseLocalVersion'):
                _finish_status(ticket, pending)
            else:
                # The requested change can no longer be applied as made: adopt the
                # actual portal status (with a timeline note) instead of locking
                # the ticket forever. Notes, assignment and replies are untouched.
                from .quality_ticket_automation import adopt_portal_status
                if adopt_portal_status(ticket, portal, detail=(
                        f'{_actor_label(actor)}: pending change to {pending.get("status")} was not confirmed; '
                        f'adopted the Ticketing system status {portal["status"]}.')):
                    _save_local(ticket)
            return _result(ticket, _portal_rows([ticket['id']]).get(ticket['id']) or portal)
        if body['expectedVersion'] != current['version']:
            raise support.TicketError('The ticket changed. Refresh before saving. Your note has been kept.', 409)
        if action == 'sync':
            # A direct portal closure has no LMS retry marker. The explicit
            # reconcile action must persist it too, even before the worker runs.
            from .quality_ticket_automation import _merge_remote
            if _merge_remote(ticket, portal):
                _save_local(ticket)
            return _result(ticket, portal)
        now = timezone.now().isoformat()
        if action == 'status':
            if portal['status'] == body['status']:
                raise support.TicketError(f'The ticket is already {body["status"]}.')
            # Remote first, with a durable retry marker. If the LMS transaction
            # fails, a read exposes syncPending and the next retry completes it.
            with transaction.atomic(using='assistant_conversations'):
                latest = _portal_rows([ticket['id']], lock=True).get(ticket['id'])
                if latest is None:
                    raise support.TicketError(f'{UNAVAILABLE_ERROR} Changes cannot be saved until it is restored.', 503)
                if _summary(ticket, latest)['version'] != current['version']:
                    raise support.TicketError('The Ticketing system ticket changed. Refresh before saving.', 409)
                pending = dict(requestId=request_id, hash=request_hash, status=body['status'],
                               actor=_actor_label(actor), baseLocalVersion=ticket.get('lastUpdate'))
                with connections['assistant_conversations'].cursor() as cursor:
                    cursor.execute(f"UPDATE {PORTAL_TABLE} SET status=%s, closed_at=CASE WHEN %s='Closed' THEN NOW() ELSE NULL END, "
                                   "updated_at=NOW(),metadata=jsonb_set(COALESCE(metadata::jsonb,'{}'::jsonb),'{lms_quality_status_update}',%s::jsonb) "
                                   'WHERE id=%s', [body['status'], body['status'], json.dumps(pending), latest['pk']])
                portal = _portal_rows([ticket['id']]).get(ticket['id'])
            _finish_status(ticket, pending)
        else:
            private = ticket.setdefault(PRIVATE_KEY, {})
            requests = private.setdefault('requests', {})
            if action == 'assign':
                new_id = assignee.pk if assignee else None
                if new_id == private.get('assignedAccountId') and (new_id is not None or not ticket.get('assignedTo')):
                    raise support.TicketError('This assignment is already saved.')
                ticket['assignedTo'] = _actor_label(assignee) if assignee else ''
                private['assignedAccountId'] = new_id
                ticket.setdefault('timeline', []).append(dict(event='Assigned', timestamp=now,
                    detail=f'{_actor_label(actor)}: {ticket["assignedTo"] or "Unassigned"}'))
            else:
                private.setdefault('notes', []).append(dict(id=request_id, body=body['body'].strip(),
                    author=_actor_label(actor), createdAt=now))
            requests[request_id] = request_hash
            ticket['lastUpdate'] = now
            _save_local(ticket)
        return _result(ticket, portal)


@csrf_protect
@require_access(ACCESS_CURRICULUM)
def detail(request, pk):
    if request.method not in {'GET', 'POST'}:
        return JsonResponse({'error': 'Method not allowed.'}, status=405)
    try:
        response = FeedbackResponse.objects.filter(pk=pk, status='completed').exclude(
            form__title__iregex=TEST_FORM_TITLE_PATTERN,
        ).first()
        if response is None:
            raise support.TicketError('Feedback response not found.', 404)
        if request.method == 'GET':
            ticket = _read_local(response)
            job = _jobs(response_id=response.pk).first()
            portal = _portal_rows([ticket['id']]).get(ticket['id']) if ticket else None
            pending = (job if job is not None and job.state in {'pending', 'failed'}
                       and (ticket is not None or _pending_creation(job, response)) else None)
            result = (pending_summary(pending) if pending and not portal
                      else None if ticket is None else _result(ticket, portal, job))
            payload = {'ticket': result, 'assignees': [{'id': account.pk, 'name': account.display_name or account.email}
                                                       for account in _eligible_assignees()]}
        else:
            if len(request.body) > 12000:
                raise support.TicketError('The ticket request is too large.', 413)
            body = json.loads(request.body)
            if not isinstance(body, dict):
                raise support.TicketError('Send a JSON object.')
            payload = {'ticket': update(response, body, authenticate_request(request))}
        result = JsonResponse(payload)
    except support.TicketError as exc:
        result = JsonResponse({'error': str(exc)}, status=exc.status)
    except (ValueError, TypeError, UnicodeDecodeError):
        result = JsonResponse({'error': 'Invalid Quality ticket request.'}, status=400)
    except DatabaseError:
        result = JsonResponse({'error': 'Quality tickets are unavailable. Your changes have been kept; retry to confirm synchronization.'}, status=503)
    result['Cache-Control'] = 'private, no-store'
    return result
