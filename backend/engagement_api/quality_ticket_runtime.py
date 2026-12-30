"""Automatically consume durable Feedback jobs in serving processes only.

No work runs on import. HTTP wrappers start one thread per process; completion
wakes it only after commit. Database locks and deterministic UUIDs keep multiple
API processes and the optional standalone worker safe to run together.
"""
import logging
import os
import sys
import threading

from coach_api import graph_delivery, graph_wakeup
from django.utils import timezone
from . import quality_ticket_events, worker_clock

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


def _portal_events():
    page = worker_clock.claim('portal')
    if not page:
        return
    try:
        rows = quality_ticket_events.pending(BATCH_SIZE)
        if rows:
            tickets = {ticket for _, ticket in rows}
            result = automation.reconcile_closures(ticket_ids=tickets, limit=BATCH_SIZE)
            if result['scanned'] < len(tickets):
                automation.reconcile_legacy_closures(ticket_ids=tickets, limit=BATCH_SIZE)
            quality_ticket_events.complete(event for event, _ in rows)
        page.finish(5 if len(rows) == BATCH_SIZE else graph_delivery.SWEEP)
    except Exception as exc:
        logger.warning('Portal notifications retained (%s).', type(exc).__name__)
        page.finish(120)


def _closures():
    page = worker_clock.claim('closures')
    if not page:
        return
    if not page.checkpoint:
        quality_ticket_events.expire()
    cursors = {}
    delay = graph_delivery.SWEEP
    for key, reconcile in (('linked', automation.reconcile_closures),
                           ('legacy', automation.reconcile_legacy_closures)):
        after = page.checkpoint.get(key, '')
        if after is None:
            cursors[key] = None
            continue
        try:
            result = reconcile(limit=BATCH_SIZE, after_id=after)
            cursors[key] = result['nextCursor'] or None
            if cursors[key]:
                delay = min(delay, 5)
        except Exception as exc:
            logger.warning('Feedback closure page retained (%s).', type(exc).__name__)
            cursors[key] = after
            delay = min(delay, 120)
    page.finish(delay, **(cursors if delay < graph_delivery.SWEEP else {}))


def _scheduled():
    due_names, wait = worker_clock.pending('quality', 'closures', 'portal')
    if not due_names:
        return min(graph_wakeup.RECOVERY_SECONDS, wait)
    if not automation_schema_ready():
        return 120
    page = worker_clock.claim('quality') if 'quality' in due_names else None
    if page:
        try:
            automation.retry_pending(limit=BATCH_SIZE)
            due = automation.FeedbackQualityTicket.objects.filter(
                state__in=['pending', 'failed']).order_by('next_attempt_at').values_list(
                'next_attempt_at', flat=True).first()
            delay = graph_wakeup.RECOVERY_SECONDS
            if due:
                delay = min(delay, max(5, (due-timezone.now()).total_seconds()))
            if not lecture_mail.deployed():
                from .lecture_attribution import TABLE
                process_pending(limit=5)
                with connections['default'].cursor() as cursor:
                    cursor.execute(f"""SELECT min(next_check_at) FROM {TABLE}
                        WHERE state IN ('pending','review')""")
                    deadline = cursor.fetchone()[0]
                if deadline:
                    delay = min(delay, max(5, (deadline-timezone.now()).total_seconds()))
            page.finish(graph_wakeup.idle_wait(delay))
        except Exception:
            page.finish(60)
            raise
    if 'portal' in due_names:
        _portal_events()
    if 'closures' in due_names:
        _closures()
    return min(graph_wakeup.RECOVERY_SECONDS, worker_clock.delay('quality', 'closures', 'portal'))


def _loop():
    cursors = ('', '')
    listener = graph_wakeup.Listener(quality=_wake.set).start()
    try:
        while True:
            _wake.clear()
            wait = 120 if graph_wakeup.enabled() else INTERVAL
            try:
                if graph_wakeup.enabled():
                    wait = graph_wakeup.idle_wait(_scheduled())
                    if not listener.connected.is_set():
                        wait = min(wait, 120)
                else:
                    cursors = _pass(cursors)
            except Exception as exc:
                logger.warning('Feedback Quality processing will retry (%s).', type(exc).__name__)
            finally:
                connections.close_all()
            _wake.wait(wait)
    finally:
        listener.close()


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
    if graph_wakeup.enabled():
        try:
            worker_clock.expedite('quality')
        except Exception as error:
            logger.warning('Ticket deadline needs recovery (%s).', type(error).__name__)
    signal_worker()


def signal_worker():
    graph_wakeup.notify('quality')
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
