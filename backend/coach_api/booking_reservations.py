"""Read-only occupancy policy for already resolved calendar records.

This does not grant permission to book, resolve an imported identity, expire a
lease, or repair a lifecycle. Those checks remain in the canonical resolvers
and reservation writers.
"""

REVIEW_TYPES = frozenset(("mcr", "progress-review", "review"))
INDIVIDUAL_BOOKINGS = REVIEW_TYPES | {"catch-up", "student-support"}
OCCUPANCY_FIELDS = (
    "event_type", "status", "sync_state", "scheduled_date", "scheduled_time",
    "duration_minutes", "graph_event_id", "meeting_link", "graph_web_link",
    "sync_attempt_count", "last_sync_attempt_at", "pending_previous_date",
    "pending_previous_time", "pending_previous_duration_minutes",
)


def review_occupies_slot(record):
    if not record or not record.scheduled_date or not record.scheduled_time:
        return False
    if record.status == "cancelled" or getattr(record, "sync_state", "") == "cancelled":
        return False
    # A durable reservation is written with its schedule and active status
    # before Graph is called. A failed sync does not release that reservation.
    if record.status in {"scheduled", "in-progress", "awaiting-signature", "completed"}:
        return True
    # Retain in-flight/reconciliation protection even with a stale lifecycle.
    if getattr(record, "sync_state", "") in {"syncing", "reconciliation"}:
        return True
    # operation_id is allocated even for a new placeholder: it is NOT proof
    # of reservation. An actual sync attempt/reference is durable evidence.
    return any(bool(getattr(record, field, None)) for field in (
        "sync_attempt_count", "last_sync_attempt_at", "graph_event_id", "meeting_link", "graph_web_link",
    ))


def booking_version(record):
    """Compare the exact appointment seen by the coach under the writer's row lock."""
    updated = getattr(record, "updated_at", None)
    if not updated or getattr(record, "sync_state", "") not in {"synced", "failed", "reconciliation"}:
        return ""
    return f"{record.pk}:{record.operation_id}:{updated.isoformat()}" if review_occupies_slot(record) else ""


def calendar_record_occupies_slot(record, *, availability_read=False):
    if record.status == "not-scheduled" or getattr(record, "event_type", "") in INDIVIDUAL_BOOKINGS:
        return review_occupies_slot(record)
    # Preserve the existing non-Review workflows' selection rules.
    if getattr(record, "sync_state", "") == "cancelled":
        return False
    if availability_read:
        return record.status not in {"cancelled", "not-scheduled", "failed"}
    return record.status in {"scheduled", "in-progress", "awaiting-signature"}


def occupied_calendar_slots(record, *, availability_read=False):
    """Return both slots while a PSP reschedule awaits Microsoft confirmation."""
    if not calendar_record_occupies_slot(record, availability_read=availability_read):
        return ()
    slots = [(record.scheduled_date, record.scheduled_time, record.duration_minutes)]
    if (getattr(record, "pending_previous_date", None)
            and getattr(record, "pending_previous_time", None)
            and getattr(record, "pending_previous_duration_minutes", None)):
        slots.append((record.pending_previous_date, record.pending_previous_time,
                      record.pending_previous_duration_minutes))
    return tuple(slots)


def coach_calendar_record_occupies_slot(record, *, availability_read=False):
    """A recording recovery occupies the learner's time, but not the coach's."""
    return (getattr(record, "event_type", "") != "recorded-recovery"
            and calendar_record_occupies_slot(record, availability_read=availability_read))
