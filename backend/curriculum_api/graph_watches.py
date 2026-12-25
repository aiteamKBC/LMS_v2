"""Call and calendar watches share lifecycle management, never provider URLs from callbacks."""
from datetime import timedelta
from hashlib import sha256
import secrets
from urllib.parse import quote, urlsplit
from uuid import UUID

from django.utils.dateparse import parse_datetime

from coach_api import graph_delivery as delivery
from .lecture_notifications import fingerprint


def owner_key(owner):
    return sha256(owner.encode('utf8')).hexdigest()


def call_resource(join):
    parsed = urlsplit(join or '')
    if (parsed.scheme != 'https' or parsed.netloc.lower() not in ('teams.microsoft.com', 'teams.cloud.microsoft')
            or not parsed.path.startswith(('/l/meetup-join/', '/meet/')) or parsed.fragment):
        raise ValueError('Teams meeting link required.')
    return f"communications/onlineMeetings(joinWebUrl='{quote(join, safe='')}')/meetingCallEvents"


def watch_call(cursor, request, binding, join, url, now):
    return _sync(cursor, request, 'calls', binding, call_resource(join), url, now)


def watch_calendar(cursor, request, owner, mailbox, url, now):
    return _sync(cursor, request, 'calendar', owner_key(owner),
                 f"users/{quote(mailbox, safe='')}/events", url, now)


def _sync(cursor, request, kind, binding, resource, url, now):
    key = fingerprint(kind, resource)
    cursor.execute("""SELECT subscription_id,binding,expires_at,renew_at FROM "Feedback".graph_watches
        WHERE watch_key=%s""", [key])
    old = cursor.fetchone()
    if old and old[1] != binding:
        # The caller has revalidated the new fingerprint and Teams target.
        from coach_api.review_events import BINDING
        before, after = BINDING.fullmatch(old[1]), BINDING.fullmatch(binding)
        if not before or not after or before[1] != after[1]:
            raise ValueError('Watch belongs to another booking.')
        cursor.execute("""UPDATE "Feedback".graph_watches SET binding=%s
            WHERE watch_key=%s AND binding=%s""", [binding, key, old[1]])
        if not cursor.rowcount:
            raise ValueError('Concurrent watch change.')
    if old and min(old[2], old[3]) > now:
        return old[3]
    from .watch_health import renewal
    with renewal(cursor, key, kind, now, old and old[2]):
        return _renew(cursor, request, kind, binding, resource, url, now, old, key)


def _renew(cursor, request, kind, binding, resource, url, now, old, key):
    rich = kind == 'calls'
    until = now + timedelta(hours=20 if rich else 60)
    margin = timedelta(hours=10 if rich else 12)
    renewal = {'expirationDateTime': until.isoformat()}
    if rich:
        from .graph_rich import subscription_certificate
        renewal.update(subscription_certificate(until))
    with delivery.job_scope('watch', key):
        if old and old[2] > now:
            try:
                result = request('PATCH', f'subscriptions/{old[0]}', payload=renewal)
            except Exception as error:
                if getattr(error, 'status_code', None) != 404:
                    raise
            else:
                expires = parse_datetime(result['expirationDateTime'])
                cursor.execute("""UPDATE "Feedback".graph_watches SET expires_at=%s,renew_at=%s
                    WHERE subscription_id=%s AND binding=%s""", [expires, expires-margin, old[0], binding])
                return expires - margin
        state = secrets.token_urlsafe(40)
        payload = {**renewal, 'resource': resource, 'clientState': state, 'notificationUrl': url,
                   'lifecycleNotificationUrl': url, 'includeResourceData': rich,
                   'changeType': 'updated' if rich else 'created,updated,deleted'}
        headers = {} if rich else {'Prefer': 'IdType="ImmutableId"'}
        result = request('POST', 'subscriptions', payload=payload, extra_headers=headers)
    expires = parse_datetime(result['expirationDateTime'])
    cursor.execute("""INSERT INTO "Feedback".graph_watches AS w
        (watch_key,kind,binding,subscription_id,state_hash,expires_at,renew_at)
        VALUES (%s,%s,%s,%s,%s,%s,%s)
        ON CONFLICT(watch_key) DO UPDATE SET subscription_id=excluded.subscription_id,
          state_hash=excluded.state_hash,expires_at=excluded.expires_at,renew_at=excluded.renew_at
        WHERE w.binding=excluded.binding AND w.kind=excluded.kind""",
        [key, kind, binding, UUID(result['id']), fingerprint(state), expires, expires-margin])
    if not cursor.rowcount:
        raise ValueError('Watch binding changed.')
    return expires - margin


def lifecycle(cursor, sid, binding, kind, action):
    if action == 'subscriptionRemoved':
        cursor.execute('DELETE FROM "Feedback".graph_watches WHERE subscription_id=%s', [sid])
    else:
        cursor.execute('UPDATE "Feedback".graph_watches SET renew_at=now() WHERE subscription_id=%s', [sid])
    if kind == 'calendar' or binding.startswith(('review:', 'coach:')):
        cursor.execute('UPDATE "Coach".review_automation SET next_scan=now() WHERE singleton')
    else:
        cursor.execute('UPDATE "Feedback".lecture_runtime SET next_renewal=now() WHERE singleton')


def calendar_hint(cursor, binding, item):
    data = item.get('resourceData')
    if item.get('lifecycleEvent'):
        event = '*'
    elif isinstance(data, dict) and item.get('changeType') in ('created', 'updated', 'deleted'):
        identity = data.get('id')
        if not isinstance(identity, str) or not identity.isascii() or not 1 <= len(identity) <= 1024:
            return False
        event = sha256(identity.encode('ascii')).hexdigest()
    else:
        return False
    version = (data.get('@odata.etag') if isinstance(data, dict) else None) or item.get('id')
    reset = ', waiting_for=NULL' if delivery.enabled() else ''
    cursor.execute(f"""INSERT INTO "Feedback".calendar_hints AS h
        (owner_hash,event_hash,version_hash,due_at) VALUES (%s,%s,%s,now())
        ON CONFLICT(owner_hash,event_hash) DO UPDATE SET received_at=now(),
          version_hash=excluded.version_hash,due_at=least(h.due_at,now()) {reset}
        WHERE h.version_hash<>excluded.version_hash OR
              (h.due_at IS NULL AND %s) RETURNING owner_hash""",
        [binding, event, fingerprint(item.get('changeType'), item.get('lifecycleEvent'), version), not version])
    if cursor.fetchone():
        from coach_api import graph_wakeup
        graph_wakeup.notify('coach')
        if delivery.curriculum_enabled():
            from .calendar_delivery import hint
            if hint(cursor, binding, event):
                graph_wakeup.notify('session')
    return True
