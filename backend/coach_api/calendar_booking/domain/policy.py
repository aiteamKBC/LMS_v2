"""Calendar booking rules: meeting length, idempotency keys and which fields Graph must hear about. Pure: no Django, DB or Graph."""

from coach_api.shared.domain.values import clean_text
import re


def normalize_duration_minutes(value) -> int:
    try:
        minutes = int(value)
    except (TypeError, ValueError):
        raise ValueError("durationMinutes must be a whole number.")
    if minutes < 15 or minutes > 480:
        raise ValueError("durationMinutes must be between 15 and 480.")
    return minutes


IDEMPOTENCY_KEY_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{7,254}$")


def calendar_idempotency_key(request) -> str:
    """Return the caller's stable booking-operation identity.

    The key is scoped to the authenticated Coach by the database constraint.
    Reusing it with different booking inputs is rejected rather than silently
    changing the meaning of an already durable operation.
    """
    value = clean_text(request.headers.get("Idempotency-Key"))
    if not value:
        raise ValueError("Idempotency-Key header is required.")
    if not IDEMPOTENCY_KEY_PATTERN.fullmatch(value):
        raise ValueError("Idempotency-Key must be 8 to 255 URL-safe characters.")
    return value


CALENDAR_GRAPH_SYNC_FIELDS = [
    "sync_state", "last_graph_sync_error", "graph_event_id", "graph_immutable_event_id", "graph_organizer_email",
    "meeting_provider", "meeting_link", "graph_web_link", "updated_at",
]
