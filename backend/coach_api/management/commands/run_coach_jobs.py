"""Run the coach background jobs in one dedicated process (ECS coach-jobs).

Both job workers used to start inside every web process: four
coaching-recording threads (Teams calendar, evidence x2, attendance) and the
Activities snapshot worker. With 8 web workers per task that meant dozens of
threads polling the database every 5 seconds and about 24,000 Microsoft Graph
calls a day spread over the web tasks, using CPU that requests then waited for
(day-api, 7 Dec 2026).

This command starts the same workers once, in this process, and keeps running
until ECS stops the task (SIGTERM). The web services set
COACH_RECORDINGS_AUTOMATIC=false and COACH_ACTIVITY_PLAN_WORKER_ENABLED=false
so they only queue jobs; this process picks them up within about 5 seconds.

If a worker thread dies, the command exits with an error so ECS starts a new
task. Jobs in progress keep their database lease and are retried after it.
"""

import logging
import os
import signal
import threading
from time import monotonic

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

log = logging.getLogger('coach_api.coach_jobs')

CHECK_SECONDS = 30


class Command(BaseCommand):
    help = 'Run the coaching-recording, review session and Activities snapshot workers until stopped.'

    def add_arguments(self, parser):
        parser.add_argument('--check-seconds', type=float, default=CHECK_SECONDS,
                            help='How often to check that the worker threads are alive.')

    def handle(self, *args, **options):
        from coach_api import activity_plan_snapshots, recordings_jobs
        from coach_api.automatic_review_sessions import register_due_reviews, SCAN_SECONDS
        from coach_api.outlook_review_links import register_lms_review_bookings

        if os.environ.get('COACH_RECORDINGS_AUTOMATIC', 'true').lower() in ('false', '0', 'off'):
            raise CommandError('COACH_RECORDINGS_AUTOMATIC is off in this process; the coach-jobs worker needs it on.')
        if not getattr(settings, 'COACH_ACTIVITY_PLAN_WORKER_ENABLED', True):
            raise CommandError('COACH_ACTIVITY_PLAN_WORKER_ENABLED is off in this process; the coach-jobs worker needs it on.')

        stop = threading.Event()
        for sig in (signal.SIGTERM, signal.SIGINT):
            signal.signal(sig, lambda *_: stop.set())

        if not recordings_jobs.start_workers():
            raise CommandError('The coaching-recording workers did not start.')
        activity_plan_snapshots.start_worker()
        log.info('coach_jobs_started recording_threads=%d', len(recordings_jobs._threads))
        self.stdout.write('Coach jobs running: coaching recordings and Activities snapshots.')

        next_review_scan = 0
        next_session_scan = 0
        try:
            while not stop.is_set():
                try:
                    from coach_api.review_events import tick
                    tick()
                except Exception as error:
                    log.warning('Coach review event check will retry (%s)', type(error).__name__)
                if monotonic() >= next_session_scan:
                    try:
                        register_due_reviews()
                    except Exception as error:
                        log.warning('Could not register automatic review session checks (%s)', type(error).__name__)
                        next_session_scan = monotonic() + 60
                    else:
                        next_session_scan = monotonic() + SCAN_SECONDS
                if monotonic() >= next_review_scan:
                    try:
                        register_lms_review_bookings()
                    except Exception:
                        log.exception('Could not register scheduled Outlook review bookings')
                        next_review_scan = monotonic() + 60
                    else:
                        next_review_scan = monotonic() + 3600
                if stop.wait(options['check_seconds']):
                    break
                dead = [t.name for t in recordings_jobs._threads if not t.is_alive()]
                snapshot = activity_plan_snapshots._thread
                if snapshot is None or not snapshot.is_alive():
                    dead.append('activity-plan-snapshots')
                if dead:
                    log.error('coach_jobs_thread_stopped threads=%s', ','.join(dead))
                    raise CommandError(f'Worker thread(s) stopped: {", ".join(dead)}. Exiting so ECS restarts the task.')
        finally:
            recordings_jobs._stop.set()
            recordings_jobs._wake.set()
        log.info('coach_jobs_stopped')
        self.stdout.write('Coach jobs stopped.')
