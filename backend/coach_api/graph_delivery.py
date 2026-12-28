"""Shared Graph cost controls and non-identifying diagnostics."""
from contextlib import contextmanager
from contextvars import ContextVar
from hashlib import sha256
from math import ceil
import os
from threading import Lock
from time import monotonic

from config.observability import metric_event

# Non-Graph workers keep their existing maintenance cadence.
SWEEP = 6 * 3600
GRAPH_RECOVERY = 4 * 3600
DAY = 86400
_job = ContextVar('graph_job', default=('other', '', 0))
_OPERATIONS = {'attendance', 'calendar', 'evidence', 'review-link', 'review-session',
               'review-evidence', 'lecture', 'watch'}
_RESOURCES = ('attendanceReports', 'transcripts', 'recordings', 'subscriptions', 'translateExchangeIds',
              'calendarView', 'events', 'onlineMeetings', 'calendar', 'users')
_CODES = {'ErrorItemNotFound', 'ErrorInvalidIdMalformed', 'ErrorAccessDenied', 'Forbidden',
          'Request_ResourceNotFound', 'ResourceNotFound', 'MailboxNotEnabledForRESTAPI',
          'ErrorMailboxNotEnabledForRESTAPI', 'ErrorInvalidUser', 'TooManyRequests',
          'GraphAccessToTranscriptsDisabled', 'NotFound', 'itemNotFound'}


class KeysUnavailable(Exception):
    """Retry the full callback on a temporary signing or decryption key failure."""


def enabled():
    return os.environ.get('LMS_GRAPH_RECONCILE', '').lower() == 'true'


def calls_enabled():
    return os.environ.get('LMS_GRAPH_CALL_EVENTS', '').lower() == 'true'


def calendars_enabled():
    return os.environ.get('LMS_GRAPH_CALENDAR_EVENTS', '').lower() == 'true'


def curriculum_enabled():
    return (enabled() and calendars_enabled()
            and os.environ.get('LMS_GRAPH_CURRICULUM_EVENTS', '').lower() == 'true')


class ProviderGate:
    """Share provider throttling across background threads in one worker process."""
    def __init__(self):
        self.lock = Lock()
        self.until = self.probe_until = self.failures = 0

    def check(self):
        from .graph_transport import GraphRequestError
        with self.lock:
            if not self.until:
                return
            now = monotonic()
            delay = max(self.until, self.probe_until) - now
            if delay > 0:
                raise GraphRequestError('Graph background requests paused.', status=429, retry_after=ceil(delay))
            self.probe_until = now + 60

    def observe(self, status, delay=0):
        with self.lock:
            now = monotonic()
            if status == 429 or status >= 500 or status == 0:
                self.failures += 1
                if status == 429 or delay or self.failures >= 3 or self.probe_until:
                    seconds = max(delay or 0, min(900, 30 * 2**min(5, max(0, self.failures-3))))
                    self.until = max(self.until, now + seconds)
                    self.probe_until = 0
                    metric_event('graph_provider_pause', status_code=status, retry_seconds=seconds)
            elif now >= self.until:
                self.until = self.probe_until = self.failures = 0


_provider = ProviderGate()


def background():
    return _job.get()[0] != 'other' and enabled()


def check_provider():
    if background():
        _provider.check()


def provider_response(status, delay=None):
    if background():
        _provider.observe(status, delay)


def next_check(end, now, *, settled=False):
    """Target late evidence relative to the end, never to a drifting poll."""
    if not end:
        return GRAPH_RECOVERY
    age = (now - end).total_seconds()
    if age < 0:
        return ceil(-age) + 60
    if settled and age >= 2 * DAY:
        return None
    if not settled:
        for offset in (120, 600, 1800):
            if age < offset:
                return ceil(offset - age)
    return GRAPH_RECOVERY if age < 7 * DAY else DAY


def link_delay(start, now):
    """One pre-flight at the booking boundary, plus missed-change recovery."""
    if start and start > now:
        return min(GRAPH_RECOVERY, max(1, ceil((start - now).total_seconds())))
    return GRAPH_RECOVERY


@contextmanager
def job_scope(kind, key, attempt=1):
    token = _job.set((kind if kind in _OPERATIONS else 'other',
                      sha256(str(key).encode()).hexdigest()[:16], attempt))
    try:
        yield
    finally:
        _job.reset(token)


def call_dimensions(path):
    """Return bounded labels only. Never log provider paths, IDs or queries."""
    parts = path.split('?', 1)[0].split('/')
    resource = next((name for name in _RESOURCES if name in parts), 'other')
    return {'stage': resource, 'operation_id': _job.get()[0]}


def record_failure(path, status, code):
    _, key, attempt = _job.get()
    metric_event('graph_failure', **call_dimensions(path), matched_id=key,
                 attempt_count=attempt, status_code=status, reason=code if code in _CODES else 'unknown')


def record_retry(delay, retryable):
    operation, key, attempt = _job.get()
    if delay is None:
        metric_event('graph_job_parked', operation_id=operation, matched_id=key, attempt_count=attempt)
        return
    metric_event('graph_job_retry', operation_id=operation, matched_id=key, attempt_count=attempt,
                 outcome='retry' if retryable else 'deferred', retry_seconds=delay)
