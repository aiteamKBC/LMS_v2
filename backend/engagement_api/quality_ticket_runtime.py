"""Automatically consume durable Feedback jobs in serving processes only.

No work runs on import. HTTP wrappers start one thread per process; completion
wakes it only after commit. Database locks and deterministic UUIDs keep multiple
API processes and the optional standalone worker safe to run together.
"""
import logging
import os
import sys
import threading

from django.conf import settings
from django.db import connections

from . import quality_ticket_automation as automation
from . import lecture_mail
from .lecture_attribution import process_pending
from .quality_ticket_schema import automation_schema_ready

logger = logging.getLogger(__name__)
INTERVAL = 30
BATCH_SIZE = 100
_lock = threading.Lock()
_wake = threading.Event()
_thread = None


def _enabled():
    if os.environ.get('FEEDBACK_QUALITY_TICKET_WORKER', 'true').strip().lower() in {'0', 'false', 'off', 'no'}:
        return False
    if any(arg in {'test', 'pytest', 'py.test'} for arg in sys.argv) or 'PYTEST_CURRENT_TEST' in os.environ:
        return False
    if os.path.basename(sys.argv[0]) == 'manage.py' and 'runserver' not in sys.argv:
        return False
    return not (getattr(settings, 'CHAT_TEST_MODE', False) or getattr(settings, 'RUN_APP_ON_TEST_BRANCH', False))


def _pass(cursors):
    """Bounded creation/reconciliation; only existing queued jobs create tickets."""
    if not automation_schema_ready():
        return cursors
    # A portal read outage during reconciliation must not stop creation retries.
    automation.retry_pending(limit=BATCH_SIZE)
    next_cursors = list(cursors)
    for index, reconcile in enumerate((automation.reconcile_closures, automation.reconcile_legacy_closures)):
        try:
            page = reconcile(limit=BATCH_SIZE, after_id=cursors[index])
            next_cursors[index] = page['nextCursor']
        except Exception as exc:  # noqa: BLE001 - retry this bounded page on the next pass.
            logger.warning('Feedback Quality closure retry is pending (%s).', type(exc).__name__)
    try:
        if not lecture_mail.deployed():
            process_pending(limit=5)
    except Exception as exc:
        logger.warning('Feedback lecturer matching will retry (%s).', type(exc).__name__)
    return tuple(next_cursors)


def _loop():
    cursors = ('', '')
    while True:
        # Clear before processing so a submission committed during the pass
        # wakes the next pass rather than being lost while connections close.
        _wake.clear()
        try:
            cursors = _pass(cursors)
        except Exception as exc:  # noqa: BLE001 - durable jobs survive outages and process restarts.
            logger.warning('Feedback Quality automatic processing will retry (%s).', type(exc).__name__)
        finally:
            connections.close_all()
        _wake.wait(INTERVAL)


def start_worker():
    """Start lazily after a serving process receives a Feedback request."""
    global _thread
    if not _enabled():
        return False
    with _lock:
        if _thread is not None and _thread.is_alive():
            return True
        try:
            thread = threading.Thread(target=_loop, name='feedback-quality-tickets', daemon=True)
            thread.start()
        except RuntimeError:
            logger.warning('Feedback Quality automatic processing could not start; queued jobs are retained.')
            return False
        _thread = thread
    return True


def wake_worker():
    if start_worker():
        _wake.set()


def _start_for_path(path):
    if lecture_mail.deployed() and _enabled():
        lecture_mail.start_worker()
    if path.startswith('/engagement_api/feedback/'):
        start_worker()


class FeedbackQualityWSGI:
    def __init__(self, application):
        self.application = application

    def __call__(self, environ, start_response):
        _start_for_path(environ.get('PATH_INFO', ''))
        return self.application(environ, start_response)


class FeedbackQualityASGI:
    def __init__(self, application):
        self.application = application

    async def __call__(self, scope, receive, send):
        if scope['type'] == 'http':
            _start_for_path(scope.get('path', ''))
        await self.application(scope, receive, send)
