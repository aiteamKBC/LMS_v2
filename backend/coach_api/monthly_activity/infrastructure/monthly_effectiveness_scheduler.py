"""Poll for the 25th 09:00 Europe/London coach report without request work."""
import logging
import os
import sys
import threading


log = logging.getLogger("coach_api.monthly_effectiveness_scheduler")
POLL_SECONDS = 60
_lock = threading.Lock()
_thread = None
_stop = threading.Event()


def _owns_scan(now):
    """Elect one scanner per UTC minute across web replicas during the due window.

    Delivery claims remain authoritative. The next minute still covers a crashed
    scanner, missing configuration or a newly eligible coach on the same day.
    """
    if os.environ.get('LMS_IDLE_COALESCE', '').lower() != 'true':
        return True
    from . import graph_wakeup
    if not graph_wakeup.enabled():
        return True
    try:
        key = graph_wakeup.channel('coach') + ':monthly:' + str(int(now.timestamp()) // POLL_SECONDS)
        return bool(graph_wakeup._publisher().set(key, '1', nx=True, ex=2*POLL_SECONDS))
    except Exception as error:
        log.warning('Monthly election unavailable (%s). Using delivery claims.', type(error).__name__)
        return True


def _loop():
    from django.db import connections
    from django.utils import timezone
    from coach_api.monthly_effectiveness_delivery import dispatch, due

    while not _stop.is_set():
        try:
            now = timezone.now()
            if due(now) and _owns_scan(now):
                result = dispatch(now)
                if result['accepted'] or result['uncertain'] or result['failed']:
                    log.info('monthly_effectiveness_email accepted=%s uncertain=%s failed=%s already_claimed=%s',
                             result['accepted'], result['uncertain'], result['failed'], result['alreadyClaimed'])
        except Exception as error:
            log.error('monthly_effectiveness_email_schedule_failed type=%s', type(error).__name__)
        finally:
            connections.close_all()
        _stop.wait(POLL_SECONDS)


def start_scheduler():
    """Start after a serving worker is ready; never in tests or test branches."""
    global _thread
    if any(arg in {'test', 'pytest', 'py.test'} for arg in sys.argv) or 'PYTEST_CURRENT_TEST' in os.environ:
        return False
    from django.conf import settings
    if getattr(settings, 'CHAT_TEST_MODE', False) or getattr(settings, 'RUN_APP_ON_TEST_BRANCH', False):
        return False
    default = 'false' if settings.DEBUG else 'true'
    if os.environ.get('COACH_EFFECTIVENESS_EMAIL_SCHEDULE', default).strip().lower() in {'0', 'false', 'off', 'no'}:
        return False
    with _lock:
        if _thread is not None and _thread.is_alive():
            return True
        try:
            _thread = threading.Thread(target=_loop, name='monthly-coach-effectiveness-email', daemon=True)
            _thread.start()
        except RuntimeError as error:
            log.error('monthly_effectiveness_email_scheduler_start_failed type=%s', type(error).__name__)
            return False
    return True


class MonthlyEffectivenessWSGI:
    def __init__(self, application):
        self.application = application

    def __call__(self, environ, start_response):
        start_scheduler()
        return self.application(environ, start_response)


class MonthlyEffectivenessASGI:
    def __init__(self, application):
        self.application = application

    async def __call__(self, scope, receive, send):
        if scope['type'] == 'http':
            start_scheduler()
        await self.application(scope, receive, send)
