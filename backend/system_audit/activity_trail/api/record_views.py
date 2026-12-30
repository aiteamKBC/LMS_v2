"""Record the pages a browser opened and the read actions taken on them; the actor always comes from the session.

Moved from system_audit/activity.py unchanged.
"""
import json
import logging
from datetime import datetime

from django.db import connection
from django.http import JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
from system_audit import pages
from system_audit.activity_trail.domain.event_rules import (
    EVENT_KINDS,
    MAX_EVENTS_PER_CALL,
    MAX_USER_AGENT,
    _ID_PATTERN,
    clean,
    clean_detail,
    client_ip,
    parse_client_stamp,
)
from system_audit.activity_trail.domain.page_workspaces import resolve_page
from system_audit.activity_trail.infrastructure.activity_reads import actor_role
from system_audit.activity_trail.infrastructure.activity_store import (
    activity_available,
    purge_expired_activity,
    table,
    workspace_column_available,
)

logger = logging.getLogger('system_audit.activity')


@csrf_exempt
@require_POST
@never_cache
def activity_record(request):
    """Record page opens and read actions for the signed-in account.

    Answers 200 in every ordinary case, including when there is nothing to
    record and when the table does not exist: this is called from a navigation
    handler, and a failing beacon must never be something the person notices.
    """
    account = getattr(request, 'login_account', None)
    email = clean(getattr(account, 'email', ''), 160).lower()
    if not email:
        # No session, so no person to attribute anything to. An audit of who
        # used the LMS must not hold rows nobody can be matched to.
        return JsonResponse({'recorded': 0, 'available': activity_available(), 'reason': 'no-session'})
    if not activity_available():
        return JsonResponse({'recorded': 0, 'available': False, 'reason': 'table-missing'})

    try:
        payload = json.loads(request.body.decode('utf-8') or '{}')
    except (ValueError, UnicodeDecodeError):
        return JsonResponse({'error': 'Body must be JSON'}, status=400)
    if not isinstance(payload, dict):
        return JsonResponse({'error': 'Body must be a JSON object'}, status=400)

    visit_id = clean(payload.get('visitId'), 64)
    events = payload.get('events')
    if not isinstance(events, list):
        return JsonResponse({'error': 'events must be a list'}, status=400)

    now = datetime.utcnow()
    name = clean(getattr(account, 'display_name', ''), 160) or email
    role = clean(actor_role(account), 60)
    account_id = getattr(account, 'pk', None)
    ip = client_ip(request)
    agent = clean(request.META.get('HTTP_USER_AGENT'), MAX_USER_AGENT)
    with_workspace = workspace_column_available()

    prepared = []
    for raw in events[:MAX_EVENTS_PER_CALL]:
        if not isinstance(raw, dict):
            continue
        kind = clean(raw.get('kind'), 32)
        if kind not in EVENT_KINDS:
            continue
        path = pages.clean_path(raw.get('path'))
        # Enforced here as well as in the browser. The exclusion list is a
        # decision about what the LMS does not record, and a decision like that
        # cannot live only in code the client could skip.
        if pages.excluded(path):
            continue
        page = resolve_page(path)
        # A read action may name the record it acted on; a page view takes the
        # record from its own URL and ignores anything the client adds.
        target_type = page['targetType']
        target_id = page['targetId']
        if kind != 'page_view' and not target_id:
            candidate = clean(raw.get('targetId'), 120)
            if candidate and _ID_PATTERN.match(candidate):
                target_id = candidate
                target_type = clean(raw.get('targetType'), 40)
        if 'detail' in raw and not isinstance(raw['detail'], dict):
            return JsonResponse({'error': 'Event detail must be a JSON object.'}, status=400)
        duration = raw.get('durationMs')
        try:
            negative_duration = duration is not None and float(duration) < 0
        except (TypeError, ValueError, OverflowError):
            negative_duration = False
        if negative_duration:
            return JsonResponse({'error': 'Event duration must be nonnegative.'}, status=400)
        try:
            duration = int(duration)
        except (TypeError, ValueError, OverflowError):
            duration = None
        if duration is not None and not 0 <= duration <= 86_400_000:
            duration = None
        row = [
            parse_client_stamp(raw.get('at'), now) or now,
            now,
            email,
            name,
            role,
            account_id,
            clean(raw.get('visitId'), 64) or visit_id,
            kind,
            page['path'],
            page['pageKey'],
            page['pageLabel'],
            target_type,
            target_id,
            clean(raw.get('targetLabel'), 160),
            json.dumps(clean_detail(raw.get('detail'))),
            duration,
            ip,
            agent,
        ]
        if with_workspace:
            row.append(page['workspace'])
        prepared.append({
            'visit': clean(raw.get('visitId'), 64) or visit_id,
            'kind': kind,
            'duration': duration,
            'row': tuple(row),
            'path': page['path'],
        })

    if not prepared:
        return JsonResponse({'recorded': 0, 'available': True})

    columns = (
        'occurred_at, recorded_at, actor_email, actor_name, actor_role, account_id, visit_id, '
        'kind, path, page_key, page_label, target_type, target_id, target_label, detail, '
        'duration_ms, ip_address, user_agent'
    )
    count = 18
    if with_workspace:
        columns += ', workspace'
        count += 1
    placeholders = '(' + ', '.join(['%s'] * count) + ')'
    insert = f'insert into {table()} ({columns}) values {placeholders}'
    recorded = 0
    try:
        with connection.cursor() as cursor:
            # In order, one at a time, because a page view carrying a duration
            # CLOSES the arrival it belongs to rather than adding a second row
            # for the same page -- and when the two travel in the same batch,
            # the arrival has to be in the table before the close looks for it.
            for item in prepared:
                if item['kind'] == 'page_view' and item['duration'] is not None:
                    cursor.execute(
                        f'update {table()} set duration_ms = %s where id = ('
                        f'select max(id) from {table()} where actor_email = %s and visit_id = %s '
                        'and path = %s and kind = %s and duration_ms is null)',
                        [item['duration'], email, item['visit'], item['path'], 'page_view'],
                    )
                    if cursor.rowcount:
                        recorded += 1
                        continue
                    # Nothing to close: the arrival was never recorded (the
                    # table was created mid-session, or the queue outlived it).
                    # The visit still happened, so it is inserted rather than
                    # dropped -- an entry with a duration and no separate
                    # opening, which is exactly what happened.
                cursor.execute(insert, item['row'])
                recorded += 1
    except Exception:
        # Recording is best effort by design. The person navigated successfully;
        # losing the note of it must not turn into an error they can see.
        logger.warning('Could not record LMS activity.', exc_info=True)
        return JsonResponse({'recorded': recorded, 'available': True, 'reason': 'write-failed'})
    purge_expired_activity()
    return JsonResponse({'recorded': recorded, 'available': True})
