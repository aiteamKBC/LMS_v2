"""Signal-aware replacement for the ECS session-worker shell loop."""
import logging
import signal
import threading
from time import monotonic

from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import connections

from coach_api import graph_delivery, graph_wakeup
from curriculum_api.session_recording_review import REVIEW_SECONDS

log = logging.getLogger(__name__)
# Non-Graph uploads, repairs, manual queue entries and incident reporting share this scheduler.
MAINTENANCE_SECONDS = 60
MIN_BATCH_GAP = 3


def run_batch(limit):
    try:
        call_command('process_session_results', scheduled=True, limit=limit)
    except CommandError as exc:
        if not getattr(exc, 'session_jobs_need_retry', False):
            raise
        log.warning('Session batch retained %d jobs for retry.', exc.failed_jobs)


def _maintenance(limit, foreground, connected):
    try:
        if foreground:
            from curriculum_api.session_sync_runtime import run_worker
            run_worker(scheduled=True)
        else:
            run_batch(limit)
        if connected and connected.is_set():
            from curriculum_api.session_deadlines import next_batch
            return graph_wakeup.idle_wait(next_batch())
    except CommandError:
        raise  # A refused preflight must still fail the dedicated worker.
    except Exception as exc:
        log.warning('Session maintenance needs retry (%s).', type(exc).__name__)
    return MAINTENANCE_SECONDS


def _review(wake):
    try:
        if graph_delivery.enabled():
            from curriculum_api.session_recording_review import review_due_page
            result, wait = review_due_page()
            if result['queued']:
                wake.set()
            if result['errors']:
                log.warning('Recording checks unavailable for %d items.', result['errors'])
            return wait
        call_command('review_session_recordings')
    except Exception as exc:
        log.warning('Recording review needs retry (%s).', type(exc).__name__)
    return REVIEW_SECONDS


def serve(stop, wake, limit, connected=None, *, foreground=None):
    from coach_api.worker_capacity import IdleBarrier, QUIET, MIN_GAP, machine
    capacity = IdleBarrier() if not foreground and connected is not None and machine('session', 'PARK') else None
    batch_at = review_at = 0
    while not stop.is_set():
        started = monotonic()
        try:
            if foreground and not foreground():
                return
            if wake.is_set() or monotonic() >= batch_at:
                # Clearing only before a batch preserves signals received during a review.
                wake.clear()
                delay = _maintenance(limit, foreground, connected)
                batch_at = monotonic() + delay
            if not stop.is_set() and monotonic() >= review_at:
                wait = _review(wake)
                review_at = monotonic() + wait
        finally:
            connections.close_all()
        if not stop.is_set():
            delay = max(1, min(batch_at, review_at) - monotonic())
            if capacity and delay >= MIN_GAP + QUIET and connected.is_set() and not wake.is_set():
                if not wake.wait(QUIET) and not stop.is_set():
                    delay = max(1, min(batch_at, review_at) - monotonic())
                    if capacity.park('session', delay, wake, connected):
                        stop.wait(65)
                        break
            if not stop.is_set():
                wake.wait(max(1, min(batch_at, review_at) - monotonic()))
            stop.wait(max(0, started + MIN_BATCH_GAP - monotonic()))


class Command(BaseCommand):
    help = 'Run the session scheduler and wake early on verified lecture or calendar changes.'

    def add_arguments(self, parser):
        parser.add_argument('--limit', type=int, default=10)

    def handle(self, *args, **options):
        if not graph_wakeup.enabled():
            raise CommandError('The signal-aware session scheduler requires configured worker wakeups.')
        stop, wake = threading.Event(), threading.Event()

        def shutdown(*_):
            stop.set()
            wake.set()

        for sig in (signal.SIGTERM, signal.SIGINT):
            signal.signal(sig, shutdown)
        listener = graph_wakeup.Listener(session=wake.set).start()
        try:
            serve(stop, wake, options['limit'], listener.connected)
        finally:
            listener.close()
