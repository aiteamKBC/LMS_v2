"""One retry rule for outbound calls (V2 step H5, WA "Control and limit retry calls").

``retry_call(func)`` runs ``func`` and retries it only when the failure is
temporary, the same way everywhere:

- at most 3 tries in total (``attempts``);
- exponential backoff with jitter: about 0.5 s, then 1 s (``base_delay``),
  each multiplied by 0.5-1.0 at random so many workers don't retry in step;
- a ``Retry-After`` from the other side is honoured, but if it asks for more
  than ``max_delay`` the error goes back to the caller instead of holding a
  web worker;
- an optional time budget (``max_elapsed``): no retry starts that would end
  after it, and with ``timeout`` each try gets ``timeout=`` no longer than
  what is left;
- never retried: 4xx answers (except 408 and 429), and anything that isn't a
  network or server error.

The time limit of each single call stays the caller's job (every outbound call
names a timeout; config/test_outbound_timeouts_no_db.py checks that).

Only retry calls that are safe to repeat: reads, or writes the other side
de-duplicates (an idempotency key, a fixed ID). Retrying a write that isn't
can create it twice.
"""

from __future__ import annotations

import logging
import random
import socket
import time
from email.utils import parsedate_to_datetime
from urllib import error as urllib_error

logger = logging.getLogger(__name__)

TRANSIENT_STATUSES = frozenset({408, 425, 429, 500, 502, 503, 504})


def status_of(exc):
    """The HTTP status in an exception from urllib, requests, httpx or OpenAI, or None."""
    if isinstance(exc, urllib_error.HTTPError):
        return exc.code
    response = getattr(exc, 'response', None)
    status = getattr(response, 'status_code', None)
    if status is None:
        status = getattr(exc, 'status_code', None)
    return status if isinstance(status, int) else None


def _network_error(exc):
    if isinstance(exc, (urllib_error.URLError, TimeoutError, ConnectionError, socket.timeout)):
        return True
    try:
        import httpx
        if isinstance(exc, httpx.TransportError):
            return True
    except ImportError:  # pragma: no cover
        pass
    try:
        import requests
        if isinstance(exc, (requests.ConnectionError, requests.Timeout)):
            return True
    except ImportError:  # pragma: no cover
        pass
    try:
        import openai
        if isinstance(exc, (openai.APIConnectionError, openai.APITimeoutError)):
            return True
    except ImportError:  # pragma: no cover
        pass
    return False


def is_transient(exc) -> bool:
    """True for failures worth one more try: network errors, timeouts, 408/429/5xx."""
    status = status_of(exc)
    if status is not None:
        return status in TRANSIENT_STATUSES
    return _network_error(exc)


def retry_after_seconds(exc):
    """Seconds asked for by a Retry-After header on the error's response, or None."""
    headers = getattr(exc, 'headers', None)
    if headers is None:
        headers = getattr(getattr(exc, 'response', None), 'headers', None)
    if headers is None:
        return None
    value = headers.get('Retry-After') if hasattr(headers, 'get') else None
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except (TypeError, ValueError):
        pass
    try:
        return max(0.0, parsedate_to_datetime(value).timestamp() - time.time())
    except (TypeError, ValueError, IndexError):
        return None


def retry_call(func, *, attempts=3, base_delay=0.5, max_delay=8.0, max_elapsed=None, timeout=None,
               retryable=is_transient, sleep=time.sleep, clock=time.monotonic, jitter=random.random,
               name=''):
    """Call ``func()`` (or ``func(timeout=...)`` when ``timeout`` is given) with the rule above."""
    started = clock()
    attempts = max(1, int(attempts))
    for attempt in range(1, attempts + 1):
        kwargs = {}
        if timeout is not None:
            remaining = None if max_elapsed is None else max_elapsed - (clock() - started)
            if remaining is not None and remaining <= 0:
                raise TimeoutError(f'{name or "outbound call"}: time budget used up')
            kwargs['timeout'] = timeout if remaining is None else min(timeout, remaining)
        try:
            return func(**kwargs)
        except Exception as exc:
            if attempt >= attempts or not retryable(exc):
                raise
            asked = retry_after_seconds(exc)
            if asked is not None and asked > max_delay:
                raise  # the other side wants a long pause: let the caller decide
            delay = asked if asked is not None else min(max_delay, base_delay * 2 ** (attempt - 1)) * (0.5 + jitter() / 2)
            if max_elapsed is not None and clock() - started + delay >= max_elapsed:
                raise
            logger.info('Retrying %s after %s (try %d of %d, in %.2fs)',
                        name or getattr(func, '__name__', 'outbound call'), type(exc).__name__,
                        attempt + 1, attempts, delay)
            sleep(delay)
    raise AssertionError('unreachable')  # pragma: no cover
