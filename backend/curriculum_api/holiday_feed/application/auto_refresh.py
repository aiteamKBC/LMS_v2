"""The background refresh: whether a check is due, running it on a thread behind the
response, the in-process schedule that keeps reads from asking too often, and the
status the England Holidays page shows.
"""

from __future__ import annotations

import logging
import threading
from datetime import datetime, timedelta

from django.db import connections

from curriculum_api.holiday_feed.application.feed_sync import run_sync
from curriculum_api.holiday_feed.domain.feed_settings import (
    AUTO_SYNC_ENABLED,
    AUTO_SYNC_INTERVAL_HOURS,
    AUTO_SYNC_RETRY_MINUTES,
    BANK_HOLIDAYS_URL,
)
from curriculum_api.holiday_feed.infrastructure.sync_ledger import (
    last_check,
    last_successful_check,
)

logger = logging.getLogger('curriculum_api.catalogue.application.england_holidays')

_AUTO_SYNC_LOCK = threading.Lock()
_AUTO_SYNC_RUNNING = False
#: The earliest moment the next check is worth *asking the database* about. An
#: in-process short circuit so the common case -- a page load minutes after the
#: last check -- costs nothing at all, not even the one-row read below.
_AUTO_SYNC_NEXT_PROBE = None


def sync_status():
    """What the page needs to describe how current the mirror is."""
    last_ok = last_successful_check()
    attempted = last_check()
    due_at = last_ok + timedelta(hours=AUTO_SYNC_INTERVAL_HOURS) if last_ok else None
    return {
        'autoSync': AUTO_SYNC_ENABLED,
        'intervalHours': AUTO_SYNC_INTERVAL_HOURS,
        'lastCheckedAt': attempted.isoformat() if attempted else '',
        'lastSuccessAt': last_ok.isoformat() if last_ok else '',
        'nextCheckDueAt': due_at.isoformat() if due_at else '',
        'source': BANK_HOLIDAYS_URL,
    }


def auto_sync_if_due(*, invalidate_curriculum_cache):
    """Run the check on a background thread if one is due. Never blocks a read.

    Called from the holiday read paths, which is what makes the mirror keep
    itself current without cron or a worker: whoever opens a curriculum page
    first after the interval expires pays nothing (the check runs behind their
    response) and everyone after them sees the refreshed dates.

    Returns whether a check was started, so tests and callers can tell the three
    cases -- disabled, not due, started -- apart.
    """
    global _AUTO_SYNC_RUNNING, _AUTO_SYNC_NEXT_PROBE

    if not AUTO_SYNC_ENABLED:
        return False

    now = datetime.utcnow()
    with _AUTO_SYNC_LOCK:
        if _AUTO_SYNC_RUNNING:
            return False
        if _AUTO_SYNC_NEXT_PROBE and now < _AUTO_SYNC_NEXT_PROBE:
            return False
        # Hold the probe off for a minute regardless of what the database says
        # below, so a burst of concurrent reads asks once rather than once each.
        _AUTO_SYNC_NEXT_PROBE = now + timedelta(minutes=1)

    try:
        last_ok = last_successful_check()
    except Exception:
        logger.debug('Could not tell when the bank holidays were last checked.', exc_info=True)
        return False

    if last_ok and now - last_ok < timedelta(hours=AUTO_SYNC_INTERVAL_HOURS):
        with _AUTO_SYNC_LOCK:
            # Nothing to do until the interval is up; stop asking until then.
            _AUTO_SYNC_NEXT_PROBE = last_ok + timedelta(hours=AUTO_SYNC_INTERVAL_HOURS)
        return False

    with _AUTO_SYNC_LOCK:
        if _AUTO_SYNC_RUNNING:
            return False
        _AUTO_SYNC_RUNNING = True

    thread = threading.Thread(
        target=_auto_sync_worker, kwargs={'invalidate_curriculum_cache': invalidate_curriculum_cache},
        name='england-holiday-sync', daemon=True,
    )
    thread.start()
    return True


def _auto_sync_worker(*, invalidate_curriculum_cache):
    global _AUTO_SYNC_RUNNING, _AUTO_SYNC_NEXT_PROBE
    try:
        summary = run_sync(source='auto', invalidate_curriculum_cache=invalidate_curriculum_cache)
        if summary.get('status') == 'ok':
            logger.info(
                'Bank holidays checked against GOV.UK: %s added, %s changed, %s moved, %s withdrawn.',
                len(summary.get('added') or []), len(summary.get('changed') or []),
                len(summary.get('moved') or []), len(summary.get('withdrawn') or []),
            )
            wait = timedelta(hours=AUTO_SYNC_INTERVAL_HOURS)
        else:
            logger.warning('Bank holiday check failed: %s', summary.get('message'))
            wait = timedelta(minutes=AUTO_SYNC_RETRY_MINUTES)
    except Exception:
        # A refresh that fails must never take the process with it. The dates
        # already stored stay exactly as they were.
        logger.warning('Bank holiday check failed.', exc_info=True)
        wait = timedelta(minutes=AUTO_SYNC_RETRY_MINUTES)
    finally:
        # This thread opened its own connection; a check runs once a day, so
        # holding one between runs is pure cost on a pooled database.
        connections.close_all()
        with _AUTO_SYNC_LOCK:
            _AUTO_SYNC_RUNNING = False
            _AUTO_SYNC_NEXT_PROBE = datetime.utcnow() + wait


def reset_auto_sync_state():
    """Forget the in-process schedule. For tests, and after a manual check.

    A manual check has just made the mirror current, so the next automatic one
    is a full interval away; clearing the latch lets the next read recompute
    that from the ledger rather than from a stale in-memory timestamp.
    """
    global _AUTO_SYNC_RUNNING, _AUTO_SYNC_NEXT_PROBE
    with _AUTO_SYNC_LOCK:
        _AUTO_SYNC_RUNNING = False
        _AUTO_SYNC_NEXT_PROBE = None
