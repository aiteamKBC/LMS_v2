"""Durable per-resource backoff. No URLs, mailbox identifiers or Graph payloads in alarms."""
from contextlib import contextmanager
from datetime import timedelta
import logging
from math import ceil
from uuid import UUID

from coach_api import graph_delivery
from config.observability import metric_event
from .lecture_notifications import fingerprint
from .recording_backoff import provider_delay, retry_delay

log = logging.getLogger(__name__)
LONG_BACKOFF = (400, 401, 403, 404)


def _support_reference(kind, error):
    """Only a canonical Microsoft request UUID can reach the call subscription alarm."""
    raw = getattr(error, 'request_id', None)
    if kind == 'calls' and isinstance(raw, str) and len(raw) == 36:
        try:
            reference = str(UUID(raw))
        except ValueError:
            return None
        if reference == raw.lower():
            return reference
    return None


class WatchDeferred(Exception):
    """The previous failure still owns the retry deadline."""

    def __init__(self, retry_at):
        self.retry_at = retry_at
        super().__init__('Graph watch retry is not due.')


class WatchSchedule:
    """Re-resolve the meeting for the earliest watch needing work, or at recovery."""

    def __init__(self, now):
        self.now = now
        self.seconds = graph_delivery.GRAPH_RECOVERY

    def observe(self, error):
        if isinstance(error, WatchDeferred):
            delay = max(1, ceil((error.retry_at - self.now).total_seconds()))
        elif getattr(error, 'status_code', None) in LONG_BACKOFF:
            delay = graph_delivery.SWEEP
        else:
            delay = max(900, provider_delay(error))
        self.seconds = min(self.seconds, delay)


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
        raise WatchDeferred(row[1])
    overdue = bool(expiry and expiry <= now)
    try:
        yield
    except Exception as exc:
        count = row[0]+1 if row else 1
        status = getattr(exc, 'status_code', None)
        seconds = retry_delay(count, identity=key, minimum=900, maximum=graph_delivery.SWEEP, failure=exc)
        if status in LONG_BACKOFF or count >= 4:
            seconds = max(seconds, graph_delivery.SWEEP)
        retry = now + timedelta(seconds=seconds)
        alarm = row[2] if row else None
        if (not alarm or alarm <= now-timedelta(hours=4)) and (
                not expiry or expiry <= retry+timedelta(minutes=15) or count >= 2):
            alarm = now
            log.warning('Graph subscription coverage at risk (kind=%s, status=%s, attempts=%d, graph_request_id=%s).',
                        kind, status, count, _support_reference(kind, exc) or 'unavailable')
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
