"""One build at a time for expensive, shared analytics results.

Why: the whole-roster ``learner-analytics`` result took over a minute and
several GB in one worker. CloudFront gives up on the origin at 60 s and
retries once, so a second worker started the same build, the container ran
out of memory and a worker was killed (C8, 1-5 Dec 2026). The result was
also cached for only 45 s, so the next page view built it again.

``cached_build(key, build)``:

- returns the cached result while it is fresh (``LEARNER_ANALYTICS_CACHE_SECONDS``,
  default 900 s);
- otherwise exactly one request takes a lock (``cache.add``, expires after
  ``LEARNER_ANALYTICS_LOCK_SECONDS``) and builds it;
- every other request meanwhile gets the last good result straight away
  (kept for ``LEARNER_ANALYTICS_STALE_SECONDS``, default 24 h), or, when there
  has never been one, waits up to ``LEARNER_ANALYTICS_WAIT_SECONDS`` for the
  build to finish. If it still isn't ready, ``AnalyticsPreparing`` is raised
  and the view answers 503 with Retry-After.

The lock and results live in the shared cache (Valkey). If Valkey is down,
the project's cache falls back to a per-process cache, so the lock becomes
per worker: at most one build per worker, never a deadlock.
"""

from __future__ import annotations

import logging
import os
import time
import uuid

from django.conf import settings
from django.core.cache import cache

logger = logging.getLogger(__name__)


def _seconds(name: str, default: float) -> float:
    value = getattr(settings, name, None)
    if value is None:
        value = os.environ.get(name, '')
    try:
        return max(0.0, float(value)) if str(value).strip() != '' else default
    except (TypeError, ValueError):
        return default


def fresh_seconds() -> int:
    return int(_seconds('LEARNER_ANALYTICS_CACHE_SECONDS', 900))


def stale_seconds() -> int:
    return int(_seconds('LEARNER_ANALYTICS_STALE_SECONDS', 24 * 3600))


def lock_seconds() -> int:
    return int(_seconds('LEARNER_ANALYTICS_LOCK_SECONDS', 240))


def wait_seconds() -> float:
    # Under CloudFront's 60 s origin timeout, so the browser still gets an answer
    return _seconds('LEARNER_ANALYTICS_WAIT_SECONDS', 50)


class AnalyticsPreparing(Exception):
    """Another worker is building the result and there is no earlier one."""


def stale_key(key: str) -> str:
    return f'{key}:last-good'


def lock_key(key: str) -> str:
    return f'{key}:building'


def _release(key: str, token: str) -> None:
    try:
        if cache.get(lock_key(key)) == token:
            cache.delete(lock_key(key))  # a cache key in Valkey, not database data
    except Exception:  # the lock expires by itself
        logger.warning('Could not release analytics lock %s', key)


def _build_with_lock(key: str, build):
    """Build under the lock; None if another worker holds it."""
    token = uuid.uuid4().hex
    if not cache.add(lock_key(key), token, lock_seconds()):
        return None
    try:
        # Another worker may have finished between our get and add
        value = cache.get(key)
        if value is not None:
            return value
        value = build()
        cache.set(key, value, fresh_seconds())
        cache.set(stale_key(key), value, stale_seconds())
        return value
    finally:
        _release(key, token)


def cached_build(key: str, build, *, poll_seconds: float = 0.5, sleep=time.sleep, clock=time.monotonic):
    """The value for ``key``: cached, built here (once), or the last good one."""
    value = cache.get(key)
    if value is not None:
        return value
    value = _build_with_lock(key, build)
    if value is not None:
        return value

    # Someone else is building: serve the last good result if there is one
    value = cache.get(stale_key(key))
    if value is not None:
        return value

    deadline = clock() + wait_seconds()
    while clock() < deadline:
        sleep(poll_seconds)
        value = cache.get(key)
        if value is not None:
            return value
        # The builder may have died (its lock expired): take over
        value = _build_with_lock(key, build)
        if value is not None:
            return value
    raise AnalyticsPreparing(key)
