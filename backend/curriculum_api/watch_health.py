"""Durable per-resource backoff. No URLs, mailbox identifiers or Graph payloads in alarms."""
from contextlib import contextmanager
from datetime import timedelta
import logging

from coach_api import graph_delivery
from config.observability import metric_event
from .lecture_notifications import fingerprint
from .recording_backoff import retry_delay

log = logging.getLogger(__name__)


class WatchDeferred(Exception):
    """The previous failure still owns the retry deadline."""


@contextmanager
def renewal(cursor, key, kind, now, expiry):
    if not graph_delivery.enabled():
        yield
        return
    key = fingerprint(kind, key)
    cursor.execute("""SELECT failures,retry_at,last_alarm FROM "Feedback".graph_watch_health
        WHERE watch_key=%s""", [key])
    row = cursor.fetchone()
    if row and row[1] > now:
        raise WatchDeferred
    overdue = bool(expiry and expiry <= now)
    try:
        yield
    except Exception as exc:
        count = row[0]+1 if row else 1
        status = getattr(exc, 'status_code', None)
        seconds = retry_delay(count, identity=key, minimum=900, maximum=graph_delivery.SWEEP, failure=exc)
        if status in (400, 401, 403, 404) or count >= 4:
            seconds = max(seconds, graph_delivery.SWEEP)
        retry = now + timedelta(seconds=seconds)
        alarm = row[2] if row else None
        if (not alarm or alarm <= now-timedelta(hours=4)) and (
                not expiry or expiry <= retry+timedelta(minutes=15) or count >= 2):
            alarm = now
            log.warning('Graph subscription coverage at risk (kind=%s, status=%s, attempts=%d).',
                        kind, status, count)
            metric_event('graph_watch_alarm', stage=kind, reason='renewal_failed', status_code=status,
                         retry_seconds=seconds, attempt_count=count)
        cursor.execute("""INSERT INTO "Feedback".graph_watch_health AS health
            (watch_key,kind,failures,retry_at,last_status,last_alarm)
            VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT(watch_key) DO UPDATE SET
            failures=excluded.failures, retry_at=greatest(health.retry_at,excluded.retry_at),
            last_status=excluded.last_status,last_alarm=excluded.last_alarm,last_seen=now()""",
            [key, kind, count, retry, status, alarm])
        raise
    if row:
        cursor.execute('DELETE FROM "Feedback".graph_watch_health WHERE watch_key=%s', [key])
    if overdue:
        log.warning('Recreated expired %s subscription. Checking for missed changes.', kind)
        metric_event('graph_watch_alarm', stage=kind, reason='expired_recovered')
