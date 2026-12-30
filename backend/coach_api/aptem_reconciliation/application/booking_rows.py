"""The booking payload of a calendar row, the bookings that belong to an imported
review, and the native identity a booking carries.
"""
from __future__ import annotations

from coach_api.aptem_reconciliation.application.reconciliation_codes import MCM, _iso


def _booking_payload(row):
    """Existing booking identifiers and schedule, without changing the row."""
    if row is None:
        return None
    return {
        "calendarEventId": row.id,
        "eventKey": row.event_key,
        "reviewInstanceId": row.review_instance_id or None,
        "reviewTemplateId": row.review_template_id or None,
        "occurrenceNumber": row.occurrence_number,
        "operationId": str(row.operation_id) if row.operation_id else None,
        "idempotencyKey": row.idempotency_key or None,
        "graphEventId": row.graph_event_id or None,
        "graphOrganizerEmail": row.graph_organizer_email or None,
        "graphWebLink": row.graph_web_link or None,
        "meetingLink": row.meeting_link or None,
        "meetingProvider": row.meeting_provider or None,
        "scheduledDate": _iso(row.scheduled_date),
        "scheduledTime": _iso(row.scheduled_time),
        "durationMinutes": row.duration_minutes,
        "learnerId": row.learner_id,
        "coachEmail": row.owner_email,
        "syncState": row.sync_state,
    }


def _imported_booking_rows(review_row, family, calendar_rows, learner):
    aptem_id = str(review_row.get("aptem_review_id") or "").strip()
    imported_pk = str(review_row["id"])
    exact = []
    supporting = []
    metadata = review_row.get("review_data") or {}
    graph_id = str(metadata.get("graph_event_id") or "").strip() if isinstance(metadata, dict) else ""
    organizer = str(metadata.get("graph_organizer_email") or "").strip().casefold() if isinstance(metadata, dict) else ""
    for row in calendar_rows:
        key_parts = (row.idempotency_key or "").split(":")
        explicit_import = bool(
            len(key_parts) == 6 and key_parts[0] == "learner-book"
            and key_parts[1] == ("mcm" if family == MCM else "progress-review")
            and key_parts[5] == imported_pk
            and key_parts[3] == str(getattr(learner, "enrolment_id", ""))
        )
        graph_match = bool(
            graph_id and organizer and row.graph_event_id == graph_id
            and (row.graph_organizer_email or "").casefold() == organizer
        )
        if (aptem_id and row.event_key == f"imported-review:{aptem_id}") or explicit_import or graph_match:
            exact.append(row)
        elif (
            row.learner_id == learner.id
            and row.event_type == ("mcr" if family == MCM else "progress-review")
            and row.scheduled_date == review_row.get("planned_date")
        ):
            supporting.append(row)
    return exact, supporting


def _identity_for_booking(row, expected, native_by_id):
    """Resolve only native identifiers, never a calendar date or sequence."""
    identities = set()
    if row.review_template_id and row.occurrence_number is not None:
        identities.add((row.review_template_id, row.occurrence_number))
    if row.review_instance_id:
        instance = native_by_id.get(row.review_instance_id)
        if instance and instance.get("occurrence_number") is not None:
            identities.add((instance["review_template_id"], instance["occurrence_number"]))
        else:
            return None, "calendar_review_instance_missing_or_manual"
    if len(identities) > 1:
        return None, "calendar_native_identity_conflict"
    identity = next(iter(identities), None)
    if identity and identity not in expected and not (
        row.review_instance_id and row.review_instance_id in native_by_id
    ):
        return None, "calendar_occurrence_not_expected"
    return identity, None
