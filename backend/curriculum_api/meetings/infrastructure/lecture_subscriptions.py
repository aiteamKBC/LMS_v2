"""Renew meeting-scoped subscriptions ahead of teaching, without editing a meeting."""
from datetime import timedelta
import logging
import os
import secrets
from urllib.parse import quote, urlsplit
from uuid import UUID

from django.db import connection
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from coach_api import graph_delivery
from curriculum_api.meetings.infrastructure.lecture_notifications import fingerprint, GRAPH_PATH

log = logging.getLogger("curriculum_api.lecture_subscriptions")


def callback_url():
    origin = os.environ.get('FRONTEND_URL', '').rstrip('/')
    parsed = urlsplit(origin)
    if parsed.scheme != 'https' or not parsed.hostname or parsed.netloc != parsed.hostname or parsed.path or parsed.query or parsed.fragment:
        raise ValueError('Invalid public HTTPS origin for lecture notifications.')
    return origin + GRAPH_PATH


def upcoming(cursor):
    # Keep the subscription scope to our own active series and their instance overrides.
    cursor.execute("""SELECT DISTINCT s.id,coalesce(nullif(o.online_meeting_id,''),s.online_meeting_id),
            coalesce(nullif(o.join_url,''),s.join_url)
        FROM curriculum.live_session_occurrences o
        JOIN curriculum.live_sessions s ON s.id=o.live_session_id
        JOIN curriculum.modules m ON m.module_catalogue_id=s.module_catalogue_id
        WHERE m."status" NOT IN ('inactive','archived')
          AND s.status='active' AND o.status NOT IN ('cancelled','deleted','superseded')
          AND o.scheduled_end >= timezone('UTC',now()) - interval '4 hours'
          AND o.scheduled_start < timezone('UTC',now()) + interval '72 hours'
          AND coalesce(nullif(o.online_meeting_id,''),s.online_meeting_id,'')<>'' ORDER BY 1,2""")
    return cursor.fetchall()


def _sync(cursor, request, series, meeting, kind, url, now):
    key = fingerprint(meeting)
    cursor.execute("""SELECT subscription_id,expires_at,renew_at,series_id FROM "Feedback".lecture_subscriptions
        WHERE meeting_key=%s AND kind=%s""", [key, kind])
    existing = cursor.fetchone()
    if existing and existing[3] != series:
        raise ValueError('Meeting no longer has a unique owner.')
    if existing and min(existing[1], existing[2]) > now:
        return
    from curriculum_api.watch_health import renewal
    with renewal(cursor, key, kind, now, existing and existing[1]):
        _renew(cursor, request, series, meeting, kind, url, now, existing, key)


def _renew(cursor, request, series, meeting, kind, url, now, existing, key):
    expiry = (now + timedelta(hours=60)).isoformat()
    if existing and existing[1] > now:
        sid = existing[0]
        try:
            result = request('PATCH', f'subscriptions/{sid}', payload={'expirationDateTime': expiry})
        except Exception as exc:
            if getattr(exc, 'status_code', None) != 404:
                raise
        else:
            until = parse_datetime(result['expirationDateTime'])
            cursor.execute("""UPDATE "Feedback".lecture_subscriptions SET expires_at=%s,renew_at=%s
                WHERE subscription_id=%s""", [until, until - timedelta(hours=12), sid])
            return
    state = secrets.token_urlsafe(40)
    resource = f'communications/onlineMeetings/{quote(meeting, safe="")}/{kind}'
    result = request('POST', 'subscriptions', payload={
        'resource': resource, 'changeType': 'created', 'expirationDateTime': expiry,
        'notificationUrl': url, 'lifecycleNotificationUrl': url,
        'clientState': state, 'includeResourceData': False,
    })
    until = parse_datetime(result['expirationDateTime'])
    cursor.execute("""INSERT INTO "Feedback".lecture_subscriptions
        (meeting_key,series_id,kind,subscription_id,state_hash,expires_at,renew_at)
        VALUES (%s,%s,%s,%s,%s,%s,%s)
        ON CONFLICT (meeting_key,kind) DO UPDATE SET subscription_id=excluded.subscription_id,
            state_hash=excluded.state_hash,expires_at=excluded.expires_at,renew_at=excluded.renew_at""",
        [key, series, kind, UUID(result['id']), fingerprint(state), until, until - timedelta(hours=12)])


def _covered(cursor, targets, now):
    """Read healthy subscriptions in batches. Misses still recheck identity before writes."""
    from curriculum_api.graph_watches import call_resource
    covered, call_keys = set(), {}
    if not graph_delivery.enabled():
        return covered, call_keys
    if graph_delivery.calls_enabled():
        for _, _, join in targets:
            if join and join not in call_keys:
                try:
                    call_keys[join] = fingerprint('calls', call_resource(join))
                except ValueError:
                    continue  # The isolated per-meeting handler reports the invalid link.
    for start in range(0, len(targets), 500):
        batch = targets[start:start+500]
        keys = list({fingerprint(meeting) for _, meeting, _ in batch})
        calls = list({call_keys[join] for _, _, join in batch if join in call_keys})
        cursor.execute("""SELECT series_id,kind,meeting_key FROM "Feedback".lecture_subscriptions
                WHERE meeting_key=ANY(%s) AND renew_at>%s AND expires_at>%s
            UNION ALL SELECT binding,kind,watch_key FROM "Feedback".graph_watches
                WHERE kind='calls' AND watch_key=ANY(%s) AND renew_at>%s AND expires_at>%s""",
            [keys, now, now, calls, now, now])
        covered.update(cursor.fetchall())
    return covered, call_keys


def maintain():
    from coach_api.views import microsoft_graph_request
    now = timezone.now()
    with connection.cursor() as cursor:
        cursor.execute("""UPDATE "Feedback".lecture_runtime SET next_renewal=now()+interval '15 minutes'
            WHERE singleton AND graph_on AND next_renewal<=now() RETURNING singleton""")
        if not cursor.fetchone():
            return
        url = callback_url()
        if graph_delivery.enabled():
            cursor.execute("""DELETE FROM "Feedback".graph_watch_health
                WHERE last_seen<now()-interval '14 days' AND retry_at<=now()""")
        targets = upcoming(cursor)
        covered, call_keys = _covered(cursor, targets, now)
        failed = 0
        from curriculum_api.watch_health import WatchDeferred
        for series, meeting, join in targets:
            key = fingerprint(meeting)
            for kind in ('recordings', 'transcripts'):
                if (series, kind, key) in covered:
                    continue
                try:
                    with graph_delivery.job_scope('watch', meeting):
                        _sync(cursor, microsoft_graph_request, series, meeting, kind, url, now)
                except WatchDeferred:
                    continue
                except Exception as exc:
                    failed += 1
                    log.warning('Lecture %s subscription needs retry (%s, status %s).',
                                kind, type(exc).__name__, getattr(exc, 'status_code', None))
            if (join and graph_delivery.calls_enabled()
                    and (series, 'calls', call_keys.get(join)) not in covered):
                from curriculum_api.graph_watches import watch_call
                try:
                    watch_call(cursor, microsoft_graph_request, series, join, url, now)
                except WatchDeferred:
                    continue
                except Exception as exc:
                    failed += 1
                    log.warning('Lecture call subscription needs retry (%s, status %s).',
                                type(exc).__name__, getattr(exc, 'status_code', None))
        log.info('Lecture subscription maintenance checked %s meetings, %s failures.', len(targets), failed)
