"""Registration and event boundary for the shared Coach Dashboard projection."""

from __future__ import annotations

from django.conf import settings

from login.security import normalize_email
from read_models.outbox import enqueue_read_model_event
from read_models.registry import ReadModelSpec, register


MODEL_KEY = "coach.dashboard"
SCOPE_TYPE = "coach"
EVENT_REFRESH_REQUESTED = "coach.dashboard.refresh_requested"


def coach_dashboard_scope_ids(limit: int):
    """Bounded canonical Coach identities eligible for reconciliation."""
    from learner_api.constants import ACCESS_COACH
    from learner_api.models import StaffUser

    emails = []
    for staff in StaffUser.objects.only("email", "access", "access_extra"):
        email = normalize_email(staff.email)
        if email and str(staff.access or "").strip().casefold() == ACCESS_COACH:
            emails.append(email)
            if len(emails) >= max(int(limit), 1):
                break
    return emails


def build_coach_dashboard(owner_email: str) -> dict:
    """Build the canonical shared dashboard projection from source readers."""
    from coach_api.services.dashboard.service import CoachDashboardService

    service = CoachDashboardService(owner_email)
    payload = service.build_live()
    required_types = {
        "owner": dict,
        "learners": list,
        "meetings": dict,
        "marking": dict,
        "errors": dict,
    }
    invalid = [
        key for key, expected in required_types.items()
        if not isinstance(payload.get(key), expected)
    ]
    if invalid:
        raise ValueError(
            "Coach Dashboard payload is missing canonical fields: "
            + ", ".join(invalid)
        )
    return payload


def register_coach_dashboard_read_model() -> None:
    from coach_api.services.dashboard.service import CoachDashboardService

    register(ReadModelSpec(
        model_key=MODEL_KEY,
        scope_type=SCOPE_TYPE,
        schema_version=CoachDashboardService.SCHEMA_VERSION,
        ttl_seconds=max(int(getattr(settings, "COACH_DASHBOARD_SNAPSHOT_MAX_AGE", 30)), 1),
        builder=build_coach_dashboard,
        scope_source=coach_dashboard_scope_ids,
    ))


def enqueue_coach_dashboard_refresh(owner_email: str, *, reason: str, using: str = "default") -> bool:
    canonical = normalize_email(owner_email)
    if not canonical:
        return False
    return enqueue_read_model_event(
        event_type=EVENT_REFRESH_REQUESTED,
        model_key=MODEL_KEY,
        scope_type=SCOPE_TYPE,
        scope_id=canonical,
        payload={"reason": str(reason or "change")[:120]},
        using=using,
    )

