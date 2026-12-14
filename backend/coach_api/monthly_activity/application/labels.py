"""Labels of monthly activity events."""

from coach_api.review_categories import review_event_category
from coach_api.shared.domain.values import clean_text
from coach_api.timetable.domain.events import CATCH_UP_EVENT_TYPE


def monthly_event_type_label(event: dict) -> str:
    source = review_event_category(event)
    if source == "mcr":
        return "MCM"
    if source == "progress-review":
        return "PR"
    if source == CATCH_UP_EVENT_TYPE:
        return "Catch-up"
    if source == "student-support":
        return "Support"
    return clean_text(event.get("title")) or "Session"
