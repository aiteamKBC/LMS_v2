"""Monthly activity entries: dates, minutes, identity/dedupe keys, titles, tones and the activity item payload. Pure: works on values the caller already loaded."""

from coach_api.caseload.domain.ksb_progress import is_evidence_entry
from coach_api.shared.domain.dates import date_only
from coach_api.shared.domain.values import clean_text
from coach_api.shared.domain.values import normalize_email
from coach_api.shared.domain.values import to_number
from datetime import date
import re


def entry_activity_date(entry: dict) -> date | None:
    # ``declaredCompletedAt`` leads: when a learner's Finish click fell outside
    # the working rules, the working instant they declared is the one the month
    # buckets, the hours count and the reports read. The click itself stays on
    # ``submittedAt`` as audit evidence and is never counted in its place.
    for field in ("declaredCompletedAt", "submittedAt", "at", "completedAt", "startedAt", "date", "createdAt"):
        parsed = date_only(entry.get(field))
        if parsed:
            return parsed
    return None


def entry_is_between(entry: dict, start_date: date, end_date: date) -> bool:
    entry_date = entry_activity_date(entry)
    return bool(entry_date and start_date <= entry_date <= end_date)


def reported_minutes(value) -> float:
    text = clean_text(value)
    if not text:
        return 0.0
    if ":" in text:
        parts = text.split(":")
        try:
            minutes = float(parts[0])
            seconds = float(parts[1]) if len(parts) > 1 else 0.0
            return max(0.0, minutes + seconds / 60.0)
        except (ValueError, IndexError):
            return 0.0

    lower_text = text.lower()
    hour_matches = [float(amount) for amount in re.findall(r"(\d+(?:\.\d+)?)\s*(?:hours?|hrs?|h)\b", lower_text)]
    minute_matches = [float(amount) for amount in re.findall(r"(\d+(?:\.\d+)?)\s*(?:minutes?|mins?|m)\b", lower_text)]
    if hour_matches or minute_matches:
        return sum(hour_matches) * 60 + sum(minute_matches)

    match = re.search(r"\d+(?:\.\d+)?", lower_text)
    if not match:
        return 0.0
    value = float(match.group(0))
    return value if value > 24 else value * 60


def format_hours_number(hours: float) -> str:
    rounded = round(hours, 1)
    return str(int(rounded)) if rounded == int(rounded) else str(rounded)


def monthly_activity_identity(entry: dict, index: int) -> str:
    entry_date = entry_activity_date(entry)
    date_key = entry_date.isoformat() if entry_date else ""
    key_parts = [
        clean_text(entry.get("kind")),
        clean_text(entry.get("quizId")),
        clean_text(entry.get("componentId")),
        clean_text(entry.get("attempt")),
        date_key,
        clean_text(entry.get("title") or entry.get("action") or entry.get("quizName")),
    ]
    key = "|".join(part for part in key_parts if part)
    return key or f"activity:{index}"


def monthly_activity_dedupe_identity(entry: dict, index: int) -> str:
    entry_date = entry_activity_date(entry)
    date_key = entry_date.isoformat() if entry_date else ""
    key_parts = [
        clean_text(entry.get("kind")),
        clean_text(entry.get("quizId")),
        clean_text(entry.get("componentId")),
        date_key,
    ]
    key = "|".join(part for part in key_parts if part)
    if key:
        return key
    return monthly_activity_identity(entry, index)


def monthly_learning_type(entry: dict) -> str:
    kind = clean_text(entry.get("kind")).lower()
    component_type = clean_text(entry.get("componentType") or entry.get("type")).lower().replace("-", "_")
    if kind == "quiz":
        return "Quiz"
    if kind == "video":
        return "Video"
    if component_type == "assignment":
        return "Assignment"
    if component_type == "podcast":
        return "Audio"
    if component_type == "reading":
        return "Reading"
    if component_type:
        return component_type.replace("_", " ").title()
    if kind == "component":
        return "Component"
    return clean_text(entry.get("action")) or "Activity"


def monthly_learning_title(entry: dict) -> str:
    return (
        clean_text(entry.get("title"))
        or clean_text(entry.get("quizName"))
        or clean_text(entry.get("componentTitle"))
        or monthly_learning_type(entry)
    )


def ksb_evidence_title(entry: dict, activity: dict | None, component_meta: dict) -> str:
    """Prefer an authored activity name over an imported media-type label."""
    candidates = [
        clean_text(entry.get("title")),
        clean_text(entry.get("quizName")),
        clean_text(entry.get("componentTitle")),
        clean_text((activity or {}).get("title")),
        clean_text(component_meta.get("title")),
    ]
    generic_labels = {"video", "audio", "quiz", "assignment", "activity", "component", "reading", "podcast", "live session"}
    return next((title for title in candidates if title and title.casefold() not in generic_labels), None) or next(
        (title for title in candidates if title), ""
    )


def monthly_learning_detail(entry: dict) -> str:
    detail = clean_text(entry.get("detail"))
    if detail:
        return detail

    reported_time = clean_text(entry.get("reportedTime"))
    grade = entry.get("grade")
    achieved = entry.get("achievedScore")
    total = entry.get("totalScore")
    if achieved not in (None, "") and total not in (None, ""):
        return f"Score {achieved}/{total}"
    if grade not in (None, ""):
        return f"Grade {round(to_number(grade) * 100)}%"
    if reported_time:
        minutes = reported_minutes(reported_time)
        return f"{format_hours_number(minutes / 60)}h" if minutes > 0 else reported_time
    return clean_text(entry.get("module") or entry.get("week")) or "--"


def monthly_learning_tone(entry: dict) -> str:
    kind = clean_text(entry.get("kind")).lower()
    if is_evidence_entry(entry):
        return "emerald"
    if kind == "quiz":
        return "amber"
    if kind == "video":
        return "red"
    return "primary"


def monthly_event_display_date(event: dict) -> date | None:
    return date_only(event.get("scheduledDate") or event.get("date") or event.get("targetDate"))


def monthly_event_is_between(event: dict, start_date: date, end_date: date) -> bool:
    """Include a coaching event when either its target or booked date is in the month."""
    event_dates = {
        parsed
        for value in (event.get("scheduledDate"), event.get("targetDate"), event.get("date"))
        for parsed in [date_only(value)]
        if parsed
    }
    return any(start_date <= event_date <= end_date for event_date in event_dates)


def monthly_event_matches_learner(event: dict, learner: dict) -> bool:
    event_learner_id = clean_text(event.get("learnerId"))
    learner_id = clean_text(learner.get("id"))
    if event_learner_id and learner_id and event_learner_id == learner_id:
        return True

    event_email = normalize_email(event.get("email"))
    learner_email = normalize_email(learner.get("email"))
    return bool(event_email and learner_email and event_email == learner_email)


def build_monthly_activity_item(
    *,
    item_id: str,
    item_date: date,
    item_type: str,
    title: str,
    detail: str,
    tone: str,
    source: str,
    status: str = "",
    time_label: str = "",
) -> dict:
    return {
        "id": item_id,
        "date": item_date.isoformat(),
        "type": item_type,
        "title": title,
        "detail": detail,
        "tone": tone,
        "source": source,
        "status": status,
        "timeLabel": time_label,
    }
