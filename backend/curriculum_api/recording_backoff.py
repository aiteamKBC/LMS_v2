"""Bounded recording retry jitter and provider cooldowns; no I/O or identity logs."""
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import hashlib
import math


def header_delay(headers):
    if not headers or not hasattr(headers, 'items'):
        return None
    try:
        values = {str(key).casefold(): value for key, value in headers.items()}
    except (TypeError, ValueError):
        return None
    raw = str(values.get('retry-after') or '').strip()
    if not raw:
        return None
    try:
        try:
            delay = float(raw)
        except ValueError:
            when = parsedate_to_datetime(raw)
            server_now = parsedate_to_datetime(str(values.get('date'))) if values.get('date') else datetime.now(timezone.utc)
            if when.tzinfo is None or server_now.tzinfo is None:
                return None
            delay = (when - server_now).total_seconds()
        if not math.isfinite(delay) or delay < 0:
            return None
        # Reject malformed values which cannot be persisted as a timestamp.
        datetime.now(timezone.utc) + timedelta(seconds=delay)
        return math.ceil(delay)
    except (TypeError, ValueError, OverflowError):
        return None


def provider_delay(error):
    delays, seen = [], set()
    while error is not None and id(error) not in seen:
        seen.add(id(error))
        value = getattr(error, 'retry_after', None)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            try:
                number = float(value)
                if math.isfinite(number) and number >= 0:
                    datetime.now(timezone.utc) + timedelta(seconds=number)
                    delays.append(math.ceil(number))
            except (ValueError, OverflowError):
                pass
        for headers in (getattr(error, 'headers', None), getattr(getattr(error, 'response', None), 'headers', None)):
            wait = header_delay(headers)
            if wait is not None:
                delays.append(wait)
        error = error.__cause__
    return max(delays, default=0)


def retry_delay(attempt, *, identity='', minimum=60, maximum=3600, failure=None):
    attempt = max(1, int(attempt))
    base = min(maximum, minimum * 2 ** min(attempt - 1, 6))
    # Deterministic per job/attempt, so independent workers use the same saved
    # delay while unrelated recordings do not retry in one synchronized wave.
    digest = hashlib.sha256(f'{identity}:{attempt}'.encode()).digest()
    fraction = int.from_bytes(digest[:4], 'big') / (2 ** 32 - 1)
    delay = math.ceil(max(minimum, min(maximum, base * (0.9 + 0.2 * fraction))))
    return max(delay, provider_delay(failure))
