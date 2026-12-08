"""Retired automatic schedule; explicit Coach snapshot recovery only.

Serving processes must never discover coaches or start recurring snapshot work.
Keep the middleware names as pass-throughs for existing ASGI/WSGI configuration
and the claim helpers for a manual rebuild of explicitly identified coaches.
The shared event-worker integration is separate and is not activated here.
"""
import hashlib
import logging
import os
from datetime import timedelta

log = logging.getLogger(__name__)

MIN_REFRESH_INTERVAL_SECONDS = 300
# An old-schema snapshot is due immediately, but once claimed it must not be
# claimed again by another process while that rebuild is still running.
CLAIM_LEASE = timedelta(minutes=30)


def interval() -> timedelta:
    try:
        seconds = int(os.environ.get('COACH_DASHBOARD_SNAPSHOT_INTERVAL_SECONDS', '3600'))
    except ValueError:
        seconds = 3600
    return timedelta(seconds=max(seconds, MIN_REFRESH_INTERVAL_SECONDS))


def coach_emails(requested: str = '') -> list[str]:
    """Resolve only an explicitly named account with Coach access."""
    requested = (requested or '').strip().lower()
    if not requested:
        raise ValueError('Provide an explicit coach email for manual recovery.')

    from .identities import coach_for_email
    coach = coach_for_email(requested)
    return [coach.email] if coach else []


def claim(owner_email: str, *, now) -> bool:
    """Atomically take this coach's rebuild for the current interval."""
    from django.core.cache import cache
    from django.db.models import Q

    from coach_api.models import CoachDashboardSnapshot
    from coach_api.services.dashboard.service import CoachDashboardService

    due = Q(refreshed_at__lt=now - interval()) | (
        ~Q(schema_version=CoachDashboardService.SCHEMA_VERSION)
        & Q(refreshed_at__lt=now - CLAIM_LEASE)
    )
    rows = CoachDashboardSnapshot.objects.filter(owner_email=owner_email)
    if rows.filter(due).update(refreshed_at=now):
        return True
    if rows.exists():
        return False
    # First snapshot for this coach: there is no row to claim yet.  Redis is
    # best-effort here; if it is unavailable, at worst two processes build the
    # same first snapshot once.
    key = 'coach-dashboard-snapshot-claim:' + hashlib.sha256(owner_email.encode('utf-8')).hexdigest()
    try:
        return bool(cache.add(key, 1, timeout=int(CLAIM_LEASE.total_seconds())))
    except Exception:  # noqa: BLE001 - cache availability must not stop the schedule
        return True


def refresh_due_snapshots(*, emails=None, force: bool = False, now=None) -> dict:
    """Rebuild only the supplied coaches; one failure never stops the others."""
    if emails is None:
        raise ValueError('Provide explicit coach emails for manual recovery.')

    from django.db import close_old_connections
    from django.utils import timezone

    from coach_api.dashboard_cache import invalidate_coach_dashboard_cache
    from coach_api.services.dashboard.service import CoachDashboardService

    counts = {'refreshed': 0, 'skipped': 0, 'failed': 0, 'failedCoaches': []}
    for owner_email in emails:
        try:
            if not force and not claim(owner_email, now=now or timezone.now()):
                counts['skipped'] += 1
                continue
            CoachDashboardService(owner_email).refresh()
            # The page caches its response briefly; drop it so the next load
            # shows the snapshot that was just written.
            invalidate_coach_dashboard_cache(owner_email)
            counts['refreshed'] += 1
        except Exception as error:  # noqa: BLE001 - isolate each coach
            counts['failed'] += 1
            counts['failedCoaches'].append(owner_email)
            log.error('coach_dashboard_snapshot_refresh_failed coach_account_id=%s error=%s',
                      owner_email, type(error).__name__)
        finally:
            close_old_connections()
    return counts


def start_scheduler() -> bool:
    """Compatibility guard: the retired schedule cannot be re-enabled by flags."""
    return False


class CoachDashboardSnapshotWSGI:
    def __init__(self, application):
        self.application = application

    def __call__(self, environ, start_response):
        return self.application(environ, start_response)


class CoachDashboardSnapshotASGI:
    def __init__(self, application):
        self.application = application

    async def __call__(self, scope, receive, send):
        await self.application(scope, receive, send)
