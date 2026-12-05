"""Idempotency-Key for writes that hurt if they run twice (V2 step H5).

A double click, a retry after a dropped connection, or a browser that sends
the same POST again can submit a quiz twice, add a second evidence upload, or
pay for a second AI marking run. The frontend (frontend/src/lib/idempotencyKey.ts)
sends an ``Idempotency-Key`` header with every same-origin API write, and
reuses the same key when the same write is sent again within a minute.

For the paths in IDEMPOTENCY_PATHS, a signed-in request with a key:

- first time: runs as normal. A successful (2xx) answer is kept in the shared
  cache (Valkey) for IDEMPOTENCY_TTL_SECONDS (24 h), keyed by account + method
  + path + key;
- same key again, first one finished: the kept answer is sent back, with
  ``Idempotent-Replayed: true``, and the view does not run;
- same key again while the first is still running: ``409`` with
  ``code: duplicate_in_progress`` and ``Retry-After: 2``; the frontend waits and
  asks again with the same key, and gets the kept answer;
- same key with a different body: ``422`` ``code: idempotency_key_reused``.

Not kept (the next try runs again): errors, 3xx/4xx/5xx, streaming responses,
responses that set a cookie, and answers larger than IDEMPOTENCY_MAX_BYTES.
Requests without the header, anonymous requests and other paths are not
touched. If Valkey can't be reached the request runs as normal (fail open):
this is protection against duplicates, not a lock the site depends on.
"""

from __future__ import annotations

import hashlib
import logging
import re

from django.conf import settings
from django.core.cache import cache
from django.http import HttpResponse, JsonResponse

logger = logging.getLogger(__name__)

HEADER = 'HTTP_IDEMPOTENCY_KEY'
KEY_PATTERN = re.compile(r'^[A-Za-z0-9_-]{8,128}$')
METHODS = frozenset({'POST', 'PUT', 'PATCH'})
# Running marker: longer than any request can take (CloudFront stops at 60 s)
IN_PROGRESS_SECONDS = 120
# Bodies up to this size are part of the fingerprint; larger ones (uploads) use
# their type and length only, so the middleware never reads a big upload itself
BODY_FINGERPRINT_BYTES = 1024 * 1024
KEPT_HEADERS = ('Content-Type', 'Content-Language', 'Location', 'Cache-Control')

# Writes that do harm, or cost money, when they run twice. Each is matched
# against the full path. IDEMPOTENCY_PATHS (settings) replaces this list.
DEFAULT_PATHS = (
    r'^/learner_api/quizzes/\d+/submit/$',
    r'^/learner_api/free-courses/[^/]+/\d+/quiz/[^/]+/submit/$',
    r'^/learner_api/free-courses/[^/]+/\d+/complete/$',
    r'^/learner_api/student-activity/[^/]+/\d+/\d+/\d+/attempts/([0-9a-f-]{36}/)?$',
    r'^/learner_api/reflection/submissions/$',
    r'^/learner_api/reflection/assignment/(ai-)?check/$',
    r'^/learner_api/(meeting-)?attendance/[^/]+/\d+/attend/$',
    r'^/learner_api/monthly-logs/\d+/[^/]+/complete/$',
    r'^/learner_api/evidence/[^/]+/\d+/upload/$',
    r'^/learner_api/(videos|components)/[^/]+/complete/$',
    r'^/learner_api/enrolment-users/import/$',
    r'^/learner_api/enrolment-users/\d+/finish/$',
    r'^/coach_api/coach/marking-queue/[0-9a-f-]{36}/ai-feedback$',
    r'^/coach_api/migrated-reviews/[^/]+/submit$',
)


def _setting(name, default):
    return getattr(settings, name, default)


def _paths():
    patterns = _setting('IDEMPOTENCY_PATHS', None) or DEFAULT_PATHS
    return [re.compile(p) for p in patterns]


def _cache_call(name, *args):
    """Ask the shared server only: a per-process fallback can't see the other
    workers' requests. Plain caches (local runs, tests) are used directly."""
    strict = getattr(cache, 'strict', None)
    if strict is not None:
        return strict(name, *args)
    return getattr(cache, name)(*args)


def _fingerprint(request):
    content_type = request.META.get('CONTENT_TYPE', '')
    try:
        length = int(request.META.get('CONTENT_LENGTH') or 0)
    except ValueError:
        length = 0
    if content_type.startswith('multipart/') or length > BODY_FINGERPRINT_BYTES:
        return f'{content_type.split(";")[0]}|{length}'
    try:
        return hashlib.sha256(request.body).hexdigest()
    except Exception:  # RequestDataTooBig on a chunked body: let the view refuse it
        return f'{content_type.split(";")[0]}|unknown'


def _response_to_record(response, max_bytes):
    if getattr(response, 'streaming', False) or not 200 <= response.status_code < 300:
        return None
    if response.cookies or len(response.content) > max_bytes:
        return None
    headers = {name: response[name] for name in KEPT_HEADERS if response.has_header(name)}
    return {'status': response.status_code, 'headers': headers, 'content': response.content}


def _record_to_response(record):
    response = HttpResponse(record['content'], status=record['status'])
    for name, value in record['headers'].items():
        response[name] = value
    response['Idempotent-Replayed'] = 'true'
    return response


def _busy():
    response = JsonResponse({
        'detail': 'This is already being saved. Please wait a moment.',
        'code': 'duplicate_in_progress',
    }, status=409)
    response['Retry-After'] = '2'
    response['Cache-Control'] = 'no-store'
    return response


def _reused():
    return JsonResponse({
        'detail': 'This request key was already used for different data. Please reload and try again.',
        'code': 'idempotency_key_reused',
    }, status=422)


class IdempotencyKeyMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response
        self.enabled = str(_setting('IDEMPOTENCY_ENABLED', 'true')).lower() not in {'0', 'false', 'off', 'no'}
        self.paths = _paths()
        self.ttl = int(_setting('IDEMPOTENCY_TTL_SECONDS', 24 * 3600))
        self.max_bytes = int(_setting('IDEMPOTENCY_MAX_BYTES', 512 * 1024))

    def _cache_key(self, request, key):
        account = getattr(request, 'login_account', None)
        account_id = getattr(account, 'pk', None) or getattr(account, 'id', None)
        if account_id is None:
            return None
        raw = f'{account_id}|{request.method}|{request.path}|{key}'
        return 'idem:' + hashlib.sha256(raw.encode()).hexdigest()

    def __call__(self, request):
        key = request.META.get(HEADER, '')
        if (not self.enabled or not key or request.method not in METHODS
                or not any(p.match(request.path) for p in self.paths)):
            return self.get_response(request)
        if not KEY_PATTERN.match(key):
            return JsonResponse({'detail': 'Invalid Idempotency-Key header.', 'code': 'invalid_idempotency_key'},
                                status=400)
        base = self._cache_key(request, key)
        if base is None:
            return self.get_response(request)  # anonymous: the API gate or the view decides

        fingerprint = _fingerprint(request)
        result_key, running_key = base + ':result', base + ':running'
        try:
            record = _cache_call('get', result_key)
            if record is not None:
                if record.get('fingerprint') != fingerprint:
                    return _reused()
                return _record_to_response(record)
            if not _cache_call('add', running_key, fingerprint, IN_PROGRESS_SECONDS):
                return _busy()
        except Exception as exc:  # SharedCacheUnavailable or any cache failure: fail open
            logger.warning('Idempotency check skipped (%s); the request runs as normal.', type(exc).__name__)
            return self.get_response(request)

        try:
            response = self.get_response(request)
            record = _response_to_record(response, self.max_bytes)
            if record is not None:
                record['fingerprint'] = fingerprint
                try:
                    _cache_call('set', result_key, record, self.ttl)
                except Exception as exc:
                    logger.warning('Idempotency result not kept (%s).', type(exc).__name__)
            return response
        finally:
            try:
                _cache_call('delete', running_key)
            except Exception:  # expires on its own after IN_PROGRESS_SECONDS
                pass
