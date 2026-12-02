"""Short-lived shared cache for heavy learner read pages.

The dashboard overview, weekly views and My Learning rebuild every response
from 20-60 database queries. Under load many requests ask for the same learner
at once (a learner's own tabs, refreshes, a coach and the learner together) and
each one repeated the whole build, so they queued on the database together.

``cached_learner_read`` stores a successful JSON response for
``LEARNER_RESPONSE_CACHE_SECONDS`` seconds (0 = off; AWS sets 30) in the
shared cache (Valkey on AWS, per-process memory elsewhere). When unset, readers
default to off unless they explicitly opt into a short lifetime. Student Weekly
opts into 30 seconds; the existing environment override still takes precedence.
Only one request
per key builds at a time: the others wait up to ``WAIT_SECONDS`` for its result
instead of starting their own build, then build it themselves.

Safety:
- Apply it *below* the access decorators (``learner_self_or_staff``,
  ``learner_journal_view``) so authorization still runs on every request.
- The key includes the signed-in account and its role, the path and the query
  parameters, so one viewer never receives a response built for another.
  The parameters are taken from ``request.GET`` -- what the view reads -- and
  not from ``get_full_path()``, which reads ``META``: the coach Case File
  (coach_api.case_file) calls learner views with a copied request whose
  ``path`` and ``GET`` are replaced but whose ``META`` is the coach's own, so
  two different reads of one path would otherwise share an entry.
- Any successful write under the learner's ``/learner_api/.../<kind>/<pk>/``
  paths bumps that learner's version (``LearnerReadCacheMiddleware``), so the
  learner's next read is rebuilt rather than up to 30 s stale.
- The cache is an accelerator only: any cache error falls through to a normal
  build.

Two optional per-reader settings (a reader that passes neither behaves as before):
- ``ttl``: ``callable(request) -> seconds`` for a reader whose lifetime
  depends on the request, e.g. one section of a page. Without it the shared
  rule above applies.
- ``scope``: ``callable(request) -> str`` naming a shared version the response
  also depends on (e.g. the curriculum epoch). It is part of the key, so moving
  that version retires the entries. If it fails, the request is built without
  the cache.
"""
from functools import wraps
import hashlib
import logging
import os
import re
import sys
import time

from django.core.cache import cache
from django.http import HttpResponse
from django.db import connections
from curriculum_api.source_activity_ksbs import CACHE_GENERATION_KEY

log = logging.getLogger(__name__)

# My Learning can legitimately take tens of seconds for unusually large legacy
# catalogues.  Giving up after ten seconds made every duplicate browser fetch
# start the same projection again, queueing several 30-60 second reads.  Keep
# the wait below the build lock while allowing the original request to finish.
WAIT_SECONDS = 60
LOCK_SECONDS = 90
POLL_SECONDS = 0.1
_LEARNER_PATH = re.compile(r'^/learner_api/(?:[^/]+/)+?(?P<kind>[a-z_-]+)/(?P<pk>\d+)(?:/|$)')
_CALENDAR_READS = frozenset({'dashboard-weekly', 'my-learning', 'dashboard-tab',
                           'dashboard-header', 'dashboard-bootstrap', 'student-activity',
                           'attendance-lectures'})


def _calendar_transaction_open(name):
    # Never serve/publish a calendar response from an uncommitted view, even
    # when the caller uses the enrolment alias rather than default.
    return name in _CALENDAR_READS and any(
        db.in_atomic_block or (db.connection is not None and not db.get_autocommit())
        for db in connections.all(initialized_only=True))


def ttl_seconds(default=0):
    configured = os.environ.get('LEARNER_RESPONSE_CACHE_SECONDS')
    # Reader defaults are runtime accelerators.  Keeping them enabled across a
    # Django test process leaks one test's response into another test that uses
    # the same synthetic URL/viewer.  Explicit cache tests opt in through the
    # environment and continue to exercise the complete cache path.
    if configured is None and 'test' in sys.argv:
        return 0
    try:
        return max(0, int(configured if configured is not None else default))
    except ValueError:
        return 0


def _version_key(kind, pk):
    return f'learner-read:v:{kind}:{pk}'


def _version(kind, pk):
    try:
        return cache.get(_version_key(kind, pk)) or 0
    except Exception:
        return 0


def bump_learner(kind, pk):
    try:
        key = _version_key(kind, pk)
        if not cache.add(key, 1, timeout=None):
            cache.incr(key)
    except Exception:
        log.debug('learner read cache bump failed', exc_info=True)


def _request_identity(request):
    """The path plus the query parameters the view will read (see Safety)."""
    query = request.GET.urlencode()
    return f'{request.path}?{query}' if query else request.path


def _key(request, name, kind, pk, scope=''):
    account = getattr(request, 'login_account', None)
    viewer = f"{getattr(account, 'pk', '')}:{getattr(account, 'role', '')}" if account else 'anon'
    raw = f"{viewer}|{_request_identity(request)}"
    if scope:
        raw += f"|{scope}"
    digest = hashlib.sha256(raw.encode()).hexdigest()[:32]
    source_version = cache.get(CACHE_GENERATION_KEY) or 'initial'
    if name in _CALENDAR_READS:
        from curriculum_api.catalogue.api.cache_generation import calendar_read_generation
        source_version = f'{source_version}:calendar:{calendar_read_generation()}'
    return f'learner-read:{name}:{kind}:{pk}:{_version(kind, pk)}:{source_version}:{digest}'


def _restore(stored):
    status, content_type, body = stored
    response = HttpResponse(body, status=status, content_type=content_type)
    response['Cache-Control'] = 'private, no-store'
    response['X-Learner-Cache'] = 'hit'
    return response


def cached_learner_read(name, *, default_ttl=0, ttl=None, scope=None):
    def decorator(view):
        @wraps(view)
        def wrapped(request, *args, **kwargs):
            try:
                seconds = ttl_seconds(default_ttl) if ttl is None else max(0, int(ttl(request) or 0))
            except Exception:
                seconds = 0
            kind, pk = kwargs.get('kind'), kwargs.get('pk', kwargs.get('learner_id'))
            if not seconds or request.method != 'GET' or kind is None or pk is None or _calendar_transaction_open(name):
                return view(request, *args, **kwargs)
            try:
                key = _key(request, name, kind, pk, scope(request) if scope is not None else '')
                stored = cache.get(key)
                if stored is not None:
                    return _restore(stored)
                lock = key + ':build'
                building = not cache.add(lock, 1, timeout=LOCK_SECONDS)
            except Exception:
                return view(request, *args, **kwargs)

            if building:
                # Another request is building this exact response: wait for it
                deadline = time.monotonic() + WAIT_SECONDS
                while time.monotonic() < deadline:
                    time.sleep(POLL_SECONDS)
                    try:
                        stored = cache.get(key)
                    except Exception:
                        break
                    if stored is not None:
                        try:
                            if name not in _CALENDAR_READS or key == _key(request, name, kind, pk, scope(request) if scope is not None else ''):
                                return _restore(stored)
                        except Exception:
                            pass
                        return view(request, *args, **kwargs)
                    # A failed builder stores no response but releases its lock
                    # in ``finally``.  Notice that release immediately and let
                    # exactly one waiter take over.  Previously every waiter
                    # slept for the full minute even after the 503, then rebuilt
                    # the same large catalogue independently.
                    try:
                        if cache.get(lock) is None and cache.add(lock, 1, timeout=LOCK_SECONDS):
                            building = False
                            break
                    except Exception:
                        break
                if building:
                    return view(request, *args, **kwargs)

            try:
                response = view(request, *args, **kwargs)
                if response.status_code == 200 and not getattr(response, 'streaming', False):
                    publish = not _calendar_transaction_open(name)
                    if publish and name in _CALENDAR_READS:
                        try:
                            publish = key == _key(request, name, kind, pk, scope(request) if scope is not None else '')
                        except Exception:
                            publish = False
                    if publish:
                        cache.set(key, (200, response.get('Content-Type', 'application/json'),
                                        response.content), timeout=seconds)
                return response
            finally:
                try:
                    cache.delete(lock)
                except Exception:
                    pass
        return wrapped
    return decorator


class LearnerReadCacheMiddleware:
    """Successful writes to a learner's learner_api paths invalidate their cached reads."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if request.method not in ('GET', 'HEAD', 'OPTIONS') and 200 <= response.status_code < 400:
            match = _LEARNER_PATH.match(request.path)
            if match:
                bump_learner(match['kind'], int(match['pk']))
        return response
