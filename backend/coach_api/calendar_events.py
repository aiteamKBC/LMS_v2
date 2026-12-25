"""Outlook change hints only schedule existing work. No provider I/O under a database lock."""
from datetime import timedelta
from functools import partial
import logging
from urllib.parse import quote, urlencode

from django.db import connection, transaction
from django.utils import timezone

from config.observability import metric_event
from curriculum_api.graph_watches import owner_key, watch_calendar
from curriculum_api.lecture_notifications import fingerprint
from curriculum_api.recording_identities import microsoft_user
from curriculum_api.session_graph import collection
from curriculum_api.watch_health import WatchDeferred
from . import graph_delivery
from .recordings_calendar import _booking_times

log = logging.getLogger(__name__)


def maintain_calendars(cursor, url, now):
    from .recordings_api import _coaches
    from .views import microsoft_graph_request
    cursor.execute("""DELETE FROM "Feedback".calendar_hints
        WHERE due_at IS NULL AND received_at<now()-interval '1 day'""")
    cursor.execute("""SELECT DISTINCT owner_email FROM "Coach".coaching_recording_job
        WHERE kind IN ('calendar','review-link') AND next_run_at IS NOT NULL""")
    candidates = {row[0] for row in cursor.fetchall()}
    for coach in _coaches(active_only=True):
        owner = coach['email']
        if owner not in candidates:
            continue
        try:
            mailbox = microsoft_user(owner)
            watch_calendar(cursor, microsoft_graph_request, owner, mailbox, url, now)
            if graph_delivery.enabled():
                with graph_delivery.job_scope('calendar', owner):
                    compare_versions(cursor, owner, mailbox, now)
        except WatchDeferred:
            continue
        except Exception as exc:
            log.warning('Calendar watch needs retry (%s, status %s).',
                        type(exc).__name__, getattr(exc, 'status_code', None))


def compare_versions(cursor, owner, mailbox, now):
    """Skip a detailed GET only with fresh proof that both provider and local versions match."""
    from .views import get_graph_settings, microsoft_graph_request
    cursor.execute("""UPDATE "Feedback".graph_watches SET compare_at=now()+%s
        WHERE kind='calendar' AND binding=%s AND compare_at<=now() AND expires_at>now()
        RETURNING watch_key""", [timedelta(seconds=graph_delivery.GRAPH_RECOVERY), owner_key(owner)])
    if not cursor.fetchone():
        return
    cursor.execute("""SELECT j.key,j.result->>'version',j.updated_at,e.updated_at,
        e.graph_immutable_event_id,e.scheduled_date,e.scheduled_time
        FROM "Coach".coaching_recording_job j JOIN "Coach".coach_calendar_event e
          ON e.id::text=j.context->>'record' AND e.operation_id::text=j.context->>'operation'
        WHERE j.kind='review-link' AND j.state='idle' AND j.next_run_at IS NOT NULL
          AND j.owner_email=%s AND j.context->>'owner'=j.owner_email AND j.context->>'mailbox'=%s
          AND lower(e.owner_email)=j.owner_email AND lower(e.graph_organizer_email)=%s
          AND j.context->>'existing'=e.graph_immutable_event_id AND j.result->>'version' IS NOT NULL
          AND e.status='scheduled' AND e.sync_state='synced' AND e.event_type IN ('mcr','progress-review')
          AND e.scheduled_date BETWEEN %s AND %s""",
        [owner, mailbox, mailbox, timezone.localdate(now), timezone.localdate(now+timedelta(days=180))])
    rows = cursor.fetchall()
    if len(rows) < 2:
        return
    last = max(row[5] for row in rows)
    query = urlencode({'startDateTime': now.isoformat(), 'endDateTime': (last + timedelta(days=2)).isoformat() + 'T00:00:00Z',
                       '$select': 'id,changeKey', '$top': 500})
    path = f"users/{quote(mailbox, safe='')}/calendarView?{query}"
    read = partial(microsoft_graph_request, extra_headers={'Prefer': 'IdType="ImmutableId"'})
    versions = {}
    for event in collection(read, path, get_graph_settings()['base_url']):
        if not event.get('id') or not event.get('changeKey') or event['id'] in versions:
            return  # Partial/ambiguous evidence leaves every scheduled check intact.
        versions[event['id']] = event['changeKey']
    updates, reused = [], 0
    for key, version, stamp, modified, identity, day, clock in rows:
        start, _ = _booking_times({'scheduled_date': day, 'scheduled_time': clock})
        if not start or start <= now:
            continue
        unchanged = identity in versions and version == fingerprint(versions[identity], modified.isoformat())
        reused += int(unchanged)
        # Allow the next grouped comparison to run before the per-row outage fallback.
        due = min(start, now + timedelta(seconds=graph_delivery.GRAPH_RECOVERY, minutes=30)) if unchanged else now
        updates.append((key, due, stamp, modified))
    if updates:
        # One round trip per mailbox. Never postpone a change queued during pagination.
        cursor.execute("""UPDATE "Coach".coaching_recording_job j SET next_run_at=batch.due
            FROM "Coach".coach_calendar_event e,
                unnest(%s::text[],%s::timestamptz[],%s::timestamptz[],%s::timestamptz[])
                    AS batch(key,due,stamp,modified)
            WHERE j.key=batch.key AND j.updated_at=batch.stamp AND e.updated_at=batch.modified
              AND e.id::text=j.context->>'record' AND j.state='idle' AND j.claim IS NULL
              AND j.lease_until IS NULL""", [list(column) for column in zip(*updates)])
        metric_event('graph_calendar_comparison', row_count=reused, outcome='versions_matched')


def _schedule(cursor, owner, digests, missed, waiting=None):
    # Match the booking AND immutable occurrence. A missing event is not proof of cancellation.
    cursor.execute("""SELECT j.key,j.state FROM "Coach".coaching_recording_job j
        WHERE j.owner_email=j.context->>'owner'
          AND (%s OR j.key=ANY(%s))
          AND encode(sha256(convert_to(j.owner_email,'UTF8')),'hex')=%s
          AND ((j.kind='calendar' AND (j.context->>'start')::timestamptz<=now()
                 AND (j.context->>'end')::timestamptz>now()-interval '1 day')
            OR (j.kind='review-link' AND EXISTS (
                SELECT 1 FROM "Coach".coach_calendar_event e
                WHERE e.id::text=j.context->>'record' AND e.operation_id::text=j.context->>'operation'
                  AND lower(e.owner_email)=j.owner_email AND e.status='scheduled'
                  AND e.event_type IN ('mcr','progress-review') AND e.graph_immutable_event_id<>''
                  AND (j.context->>'existing'=e.graph_immutable_event_id OR NOT (j.context ? 'existing'))
                  AND (%s OR encode(sha256(convert_to(e.graph_immutable_event_id,'UTF8')),'hex')=ANY(%s))
            ))) ORDER BY j.key FOR UPDATE""", [waiting is None, waiting or [], owner, missed, digests])
    jobs = cursor.fetchall()
    busy = [key for key, state in jobs if state == 'running']
    idle = [key for key, state in jobs if state == 'idle']
    if idle:
        cursor.execute("""UPDATE "Coach".coaching_recording_job SET state='queued',next_run_at=now(),updated_at=now()
            WHERE key=ANY(%s) AND state='idle' AND claim IS NULL AND lease_until IS NULL""", [idle])
        if cursor.rowcount:
            from .recordings_jobs import wake_claims
            transaction.on_commit(wake_claims)
    # Failed jobs already have a durable provider backoff. Never reset it on a hint.
    return busy


def drain_calendars():
    with transaction.atomic(), connection.cursor() as cursor:
        scheduled = graph_delivery.enabled()
        pending = 'waiting_for' if scheduled else 'NULL'
        cursor.execute(f"""SELECT owner_hash,event_hash,{pending} FROM "Feedback".calendar_hints
            WHERE due_at<=now() ORDER BY due_at LIMIT 100 FOR UPDATE SKIP LOCKED""")
        groups = {}
        for owner, digest, waiting in cursor.fetchall():
            groups.setdefault((owner, tuple(waiting or [])), []).append(digest)
        for (owner, waiting), digests in groups.items():
            try:
                with transaction.atomic():
                    busy = _schedule(cursor, owner, digests, '*' in digests, list(waiting) or None)
            except Exception as exc:
                log.warning('Calendar change retained for retry (%s)', type(exc).__name__)
                cursor.execute("""UPDATE "Feedback".calendar_hints SET due_at=now()+interval '15 minutes'
                    WHERE owner_hash=%s AND event_hash=ANY(%s)""", [owner, digests])
                continue
            save = ',waiting_for=%s' if scheduled else ''
            params = [busy or None] if scheduled else []
            cursor.execute(f"""UPDATE "Feedback".calendar_hints
                SET due_at=CASE WHEN %s THEN NULL ELSE now()+interval '1 minute' END {save}
                WHERE owner_hash=%s AND event_hash=ANY(%s)""", [not busy, *params, owner, digests])
