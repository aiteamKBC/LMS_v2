"""Lay out the coach timetable: event keys, time slots for events without a time, the
summary counts, the dates a generated schedule falls on, and an event's priority.
"""

from coach_api.models import CoachCalendarEvent
from coach_api.review_categories import review_event_category
from coach_api.timetable.domain.events import (
    CATCH_UP_EVENT_TYPE,
    TIMETABLE_DEFAULT_DURATION_MINUTES,
    TIMETABLE_SCHEDULE_SLOTS,
    summarize_timetable_events,
)
from datetime import date, datetime, timedelta


def build_timetable_event_key(learner_id: int, event_type: str, sequence: int, target_date: date) -> str:
    return f"{event_type}:{learner_id}:{sequence}:{target_date.isoformat()}"


def assign_timetable_slots(events: list[dict]) -> list[dict]:
    day_taken_slots: dict[str, set[int]] = {}
    for event in events:
        if event.get("isTimeEstimated"):
            continue
        day_taken_slots.setdefault(event["date"], set()).add(int(event["startHour"]))

    for event in sorted(events, key=lambda item: (item["date"], item["type"], item["learner"])):
        if not event.get("isTimeEstimated"):
            continue
        taken_slots = day_taken_slots.setdefault(event["date"], set())
        slot = next(
            (candidate for candidate in TIMETABLE_SCHEDULE_SLOTS if candidate not in taken_slots),
            TIMETABLE_SCHEDULE_SLOTS[len(taken_slots) % len(TIMETABLE_SCHEDULE_SLOTS)],
        )
        event["startHour"] = slot
        event["endHour"] = slot + max(1, round((event.get("durationMinutes") or TIMETABLE_DEFAULT_DURATION_MINUTES) / 60))
        taken_slots.add(int(slot))
    return events


def build_timetable_summary(
    events: list[dict],
    needs_scheduling: int,
    source_counts: dict,
    source_needs_scheduling: dict[str, int],
) -> dict:
    summary = summarize_timetable_events(events, needs_scheduling)
    summary.update(
        {
            "sourceBreakdown": {
                "mcr": summarize_timetable_events(
                    [event for event in events if event["source"] == "mcr"],
                    source_needs_scheduling.get("mcr", 0),
                ),
                "progressReview": summarize_timetable_events(
                    [event for event in events if review_event_category(event) == "progress-review"],
                    source_needs_scheduling.get("progress-review", 0),
                ),
                "catchUp": summarize_timetable_events(
                    [event for event in events if event["source"] == CATCH_UP_EVENT_TYPE],
                    source_needs_scheduling.get(CATCH_UP_EVENT_TYPE, 0),
                ),
                "support": summarize_timetable_events(
                    [event for event in events if event["source"] == "student-support"],
                    source_needs_scheduling.get("student-support", 0),
                ),
            },
            "timeAvailability": "Times are not available in MCR/progress_review; events are shown as Time TBC.",
            "sourceCounts": source_counts,
        }
    )
    return summary


def iterate_generated_schedule_dates(
    start_date: date,
    end_date: date,
    interval: timedelta,
    *,
    range_start: date | None = None,
    range_end: date | None = None,
):
    current = start_date + interval
    sequence = 1
    if range_start and current < range_start:
        interval_days = max(int(interval.days), 1)
        skipped_steps = max((range_start - current).days // interval_days, 0)
        if skipped_steps:
            current += interval * skipped_steps
            sequence += skipped_steps
        while current < range_start:
            current += interval
            sequence += 1
    while current <= end_date:
        if range_end and current > range_end:
            break
        yield sequence, current
        current += interval
        sequence += 1


def generated_event_priority(status: str, target_date: date, display_date: date) -> str:
    today = datetime.utcnow().date()
    if status == CoachCalendarEvent.STATUS_NOT_SCHEDULED and target_date < today:
        return "high"
    if status in {CoachCalendarEvent.STATUS_SCHEDULED, CoachCalendarEvent.STATUS_IN_PROGRESS} and display_date <= today:
        return "high"
    return "normal"
