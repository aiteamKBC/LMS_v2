"""Short opt-in diagnostic. Record first PostgreSQL use per source per UTC minute.

Never inspect SQL, credentials, thread inputs, raw aliases or bound parameters
for logging. No timers, database reads or connection acquisition of our own.
"""
import logging
import sys
import threading
import time

log = logging.getLogger(__name__)
THREADS = {
    'activity-plan-snapshots': 'activity',
    'feedback-quality-tickets': 'quality',
    'lecture-feedback-mail': 'lecture_mail',
    'monthly-coach-effectiveness-email': 'coach_monthly',
    'coach-dashboard-snapshots': 'coach_dashboard',
    'country-holiday-calendars': 'holiday',
    'england-holiday-sync': 'holiday',
    'catchup-reminders': 'reminders',
    'quality-review-ticket-retry': 'ticket_retry',
    'curriculum-video-import': 'curriculum_video',
}
COMMANDS = {
    'run_session_jobs': 'session',
    'run_coach_jobs': 'coach',
    'process_session_results': 'session',
    'review_session_recordings': 'integrity',
    'process_feedback_assignment_emails': 'assignment_mail',
    'process_feedback_quality_tickets': 'quality',
    'process_curriculum_videos': 'curriculum_video',
}
SOURCES = frozenset(THREADS.values()) | frozenset(COMMANDS.values()) | {
    'activity', 'web', 'other', 'coach_recordings',
}


def source():
    from config.observability import request_id_context
    if request_id_context.get():
        return 'web'
    name = threading.current_thread().name
    if name.startswith('coach-recordings-'):
        return 'coach_recordings'
    if name.startswith('activity-snapshot_'):
        return 'activity'
    return THREADS.get(name, COMMANDS.get(sys.argv[1] if len(sys.argv) > 1 else '', 'other'))


class Activity:
    def __init__(self, until):
        self.until = until
        self.last = {}
        self.lock = threading.Lock()

    def attach(self, sender, connection, **kwargs):
        if (connection.vendor == 'postgresql' and time.time() < self.until
                and self not in connection.execute_wrappers):
            # Django's scoped wrappers pop from the end. A connection can open
            # inside a timing context, so append would leak the scoped wrapper.
            connection.execute_wrappers.insert(0, self)

    def __call__(self, execute, sql, params, many, context):
        now = time.time()
        if now < self.until:
            try:
                from config.observability import metric_event
                minute = int(now // 60)
                group = source()
                with self.lock:
                    report = self.last.get(group) != minute
                    self.last[group] = minute
                if report:
                    metric_event('db_activity', stage=group, activity_minute=minute)
            except Exception as exc:
                # A broken diagnostic must never change the result of a database operation.
                self.until = 0
                log.warning('DB activity diagnostic stopped (%s)', type(exc).__name__)
        return execute(sql, params, many, context)


def install(value, signal):
    try:
        expiry = int(value)
    except (TypeError, ValueError):
        expiry = 0
    if not 0 < expiry - time.time() <= 7 * 86400:
        log.warning('DB activity diagnostic disabled. Supply a UTC expiry within seven days.')
        return
    signal.connect(Activity(expiry).attach, weak=False, dispatch_uid='lms.db_activity')
