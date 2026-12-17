"""Compatibility surface for durable Coach Dashboard refresh requests."""

from __future__ import annotations

from datetime import datetime, timedelta
from django.conf import settings
from django.utils import timezone

from login.security import normalize_email

from coach_api.read_model import enqueue_coach_dashboard_refresh


def _timestamp(value):
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return timezone.make_aware(parsed) if timezone.is_naive(parsed) else parsed
    except (TypeError, ValueError):
        return None


def read_model_metadata(*, version: int, refreshed_at, expires_at=None, now: datetime | None = None) -> dict:
    """Public freshness contract for a persistent Dashboard projection."""
    refreshed = _timestamp(refreshed_at)
    expires = _timestamp(expires_at)
    current = now or timezone.now()
    if expires is None and refreshed is not None:
        max_age = max(int(getattr(settings, "COACH_DASHBOARD_SNAPSHOT_MAX_AGE", 30)), 1)
        expires = refreshed + timedelta(seconds=max_age)
    stale = bool(expires is not None and expires <= current)
    return {
        "version": version,
        "refreshedAt": refreshed.isoformat() if refreshed is not None else None,
        "expiresAt": expires.isoformat() if expires is not None else None,
        "stale": stale,
        "current": not stale,
    }


def annotate_snapshot_freshness(payload: dict, *, now: datetime | None = None) -> dict:
    """Re-evaluate cached metadata so an expired payload is never called current."""
    read_model = payload.get("readModel")
    if not isinstance(read_model, dict) or not read_model.get("refreshedAt"):
        return payload
    payload["readModel"] = read_model_metadata(
        version=read_model.get("version"),
        refreshed_at=read_model.get("refreshedAt"),
        expires_at=read_model.get("expiresAt"),
        now=now,
    )
    return payload


def snapshot_needs_refresh(payload: dict, *, now: datetime | None = None) -> bool:
    """Whether a served snapshot has crossed the stale-while-revalidate age."""
    read_model = payload.get("readModel") or {}
    version = read_model.get("version")
    if version is not None:
        try:
            from coach_api.services.dashboard.service import CoachDashboardService

            if int(version) != int(CoachDashboardService.SCHEMA_VERSION):
                return True
        except (TypeError, ValueError, ImportError):
            return True
    if read_model.get("stale") is True or read_model.get("current") is False:
        return True
    current = now or timezone.now()
    expires_at = _timestamp(read_model.get("expiresAt"))
    if expires_at is not None and expires_at <= current:
        return True
    refreshed_at = read_model.get("refreshedAt")
    if not refreshed_at:
        # Only the persistent read model owns this timestamp. Other compatible
        # payloads (including tests and a just-computed legacy response) should
        # not accidentally start a refresh worker.
        return False
    refreshed = _timestamp(refreshed_at)
    if refreshed is None:
        return True
    max_age = max(int(getattr(settings, "COACH_DASHBOARD_SNAPSHOT_MAX_AGE", 30)), 1)
    return (current - refreshed).total_seconds() >= max_age


def schedule_coach_dashboard_refresh(coach_identity: str, *, reason: str) -> bool:
    """Append a durable event; the supervised worker performs the rebuild."""
    if (
        not getattr(settings, "COACH_DASHBOARD_BACKGROUND_REFRESH_ENABLED", True)
        or getattr(settings, "COACH_TEST_MODE", False)
    ):
        return False
    canonical = normalize_email(coach_identity)
    if not canonical:
        return False
    return enqueue_coach_dashboard_refresh(canonical, reason=reason)


def _refresh_worker(coach_identity: str, reason: str) -> None:
    """Synchronous compatibility hook used by tests and manual repair tooling."""
    from coach_api import dashboard_cache
    from coach_api.read_model import build_coach_dashboard
    from coach_api.services.dashboard.service import CoachDashboardService
    from read_models.repository import put_read_model

    canonical = normalize_email(coach_identity)
    payload = build_coach_dashboard(canonical)
    value = put_read_model(
        "coach.dashboard",
        "coach",
        canonical,
        payload,
        schema_version=CoachDashboardService.SCHEMA_VERSION,
        ttl_seconds=max(int(getattr(settings, "COACH_DASHBOARD_SNAPSHOT_MAX_AGE", 30)), 1),
    )
    response = dict(payload)
    if value is not None:
        response["readModel"] = read_model_metadata(
            version=value.schema_version,
            refreshed_at=value.refreshed_at,
            expires_at=value.expires_at,
        )
    dashboard_cache.cache_coach_dashboard(canonical, response)
