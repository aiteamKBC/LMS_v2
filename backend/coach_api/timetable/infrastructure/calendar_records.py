"""Stored coach calendar records."""

from coach_api.meetings.domain.sync_status import public_graph_sync_warning
from coach_api.models import CoachCalendarEvent
from coach_api.reviews.domain.types import GENERIC_REVIEW_EVENT_TYPE
from coach_api.shared.domain.values import clean_text
from coach_api.timetable.domain.events import CATCH_UP_EVENT_TYPE
from django.db import DatabaseError
from django.db.models import Q


def calendar_record_has_launch_url(record: CoachCalendarEvent) -> bool:
    return bool(clean_text(record.meeting_link) or clean_text(record.graph_web_link))


def calendar_record_needs_schedule_repair(record: CoachCalendarEvent) -> bool:
    if record.status not in {CoachCalendarEvent.STATUS_SCHEDULED, CoachCalendarEvent.STATUS_IN_PROGRESS}:
        return False
    event_type = clean_text(record.event_type).lower()
    if event_type not in {"mcr", "progress-review", GENERIC_REVIEW_EVENT_TYPE, CATCH_UP_EVENT_TYPE}:
        return False
    return not calendar_record_has_launch_url(record)


def normalize_calendar_records(records: list[CoachCalendarEvent]) -> list[CoachCalendarEvent]:
    """Calendar reads must never reschedule bookings or delete Graph events."""
    return list(records)


def save_calendar_sync_warning(record: CoachCalendarEvent, *, reason: str) -> CoachCalendarEvent:
    record.last_graph_sync_error = public_graph_sync_warning(reason)
    record.save(update_fields=['last_graph_sync_error', 'updated_at'])
    return record


def fetch_calendar_event_records(owner_email: str, event_keys: list[str]) -> dict[str, CoachCalendarEvent]:
    if not event_keys:
        return {}

    records = normalize_calendar_records(
        list(
            CoachCalendarEvent.objects.filter(
                owner_email__iexact=owner_email,
                event_key__in=event_keys,
            )
        )
    )
    result = {record.event_key: record for record in records}
    missing = [key for key in event_keys if key not in result and key.startswith("imported-review:")]
    if missing:
        from coach_api.local_mcm_bookings import legacy_mcm_calendar_records
        for key, matches in legacy_mcm_calendar_records(owner_email, missing).items():
            if len(matches) != 1:
                raise DatabaseError("Multiple local bookings are linked to this Monthly Coaching Meeting.")
            result[key] = matches[0]
    return result


def imported_review_calendar_rows(owner_email, event_key, *, lock=False):
    """Keep canonical records and legacy learner bookings on one review."""
    query = CoachCalendarEvent.objects.filter(event_key=event_key)
    if lock:
        query = query.select_for_update()
    records = list(query[:2])
    from coach_api.reconciliation_links import records_for_key
    records.extend(records_for_key(event_key, lock=lock))
    from coach_api.local_mcm_bookings import legacy_mcm_calendar_records
    # As with canonical keys, return a former coach's exact booking so the
    # caller's ownership check blocks a second meeting after reassignment.
    records.extend(legacy_mcm_calendar_records(None, [event_key], lock=lock).get(event_key, []))
    return list({record.pk: record for record in records}.values())


def fetch_catchup_event_records(owner_email: str) -> list[CoachCalendarEvent]:
    return normalize_calendar_records(
        list(
            CoachCalendarEvent.objects.filter(
                owner_email__iexact=owner_email,
                event_type__iexact=CATCH_UP_EVENT_TYPE,
            ).order_by("scheduled_date", "target_date", "scheduled_time", "learner_name")
        )
    )


def fetch_standalone_event_records(owner_email: str, learner_id: int | None = None) -> list[CoachCalendarEvent]:
    queryset = CoachCalendarEvent.objects.filter(owner_email__iexact=owner_email)
    if learner_id is not None:
        queryset = queryset.filter(learner_profile_id=learner_id)
    return normalize_calendar_records(
        list(
            queryset.filter(
                ~Q(event_type__in=["mcr", "progress-review"])
                | Q(event_type__in=["mcr", "progress-review"], idempotency_key__startswith="learner-book:")
                | ~Q(review_template_id="")
                | Q(event_type__in=["mcr", "progress-review"], status__in=["scheduled", "in-progress", "awaiting-signature", "completed", "cancelled"])
                | Q(event_type__in=["mcr", "progress-review"], scheduled_date__isnull=False, scheduled_time__isnull=False)
            )
            .order_by("scheduled_date", "target_date", "scheduled_time", "learner_name")
        )
    )
