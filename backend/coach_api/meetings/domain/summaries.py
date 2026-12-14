"""Meeting summaries: summary types, action items, the brief plain-text summary and when a stored summary can be reused. Pure: no Django, DB or Graph."""

from coach_api.reviews.domain.types import GENERIC_REVIEW_EVENT_TYPE
from coach_api.shared.domain.values import clean_text
from dataclasses import dataclass


COACH_MEETING_SUMMARY_TYPES = {"mcr", "progress-review", GENERIC_REVIEW_EVENT_TYPE}


def compact_text(value, limit=280) -> str:
    text = " ".join(clean_text(value).split())
    if len(text) <= limit:
        return text
    return text[: max(limit - 1, 0)].rstrip() + "..."


def normalized_summary_list(value, *, limit=5, item_limit=180) -> list[str]:
    if not isinstance(value, list):
        return []
    items = []
    for item in value:
        text = compact_text(item, item_limit)
        if text and text not in items:
            items.append(text)
        if len(items) >= limit:
            break
    return items


def normalize_meeting_summary_action(value) -> dict | None:
    if isinstance(value, str):
        title = compact_text(value, 180)
        return {"title": title, "owner": "Learner", "dueDate": "", "status": "To do"} if title else None
    if not isinstance(value, dict):
        return None
    title = compact_text(value.get("title") or value.get("action") or value.get("task"), 180)
    if not title:
        return None
    owner = compact_text(value.get("owner") or value.get("responsible") or "Not agreed", 60)
    status = compact_text(value.get("status") or "To do", 40)
    due_date = compact_text(value.get("dueDate") or value.get("due") or "", 40)
    return {
        "title": title,
        "owner": owner or "Not agreed",
        "dueDate": due_date,
        "status": status or "To do",
    }


# The brief schema's caps, applied here rather than trusted to the model. Each
# is a little above the limit the prompt asks for, so an answer that lands just
# over its target is kept whole instead of ending in an ellipsis.
BRIEF_SUMMARY_LIMITS = {
    'strengths': (2, 110),
    'developmentAreas': (2, 110),
    'previousTargets': (3, 100),
    'agreedTargets': (2, 140),
    'support': (1, 130),
}


BRIEF_SUMMARY_ACTIONS = 3


BRIEF_SUMMARY_ACTION_TITLE = 130


def _brief_action_line(number: int, item: dict) -> str:
    """One readable action line: what, who, by when, and how firm it is.

    'Not agreed' is the model's marker for a detail nobody settled. Printed
    raw it reads as a rejected action, and next to a named owner it is simply
    confusing, so each is spelled out as the open question it actually is.
    """
    text = clean_text(item.get("title")).rstrip('.')
    owner = clean_text(item.get("owner"))
    due = clean_text(item.get("dueDate"))
    detail = [
        "owner to be agreed" if owner in {"", "Not agreed"} else owner,
        "deadline to be agreed" if due in {"", "Not agreed"} else f"by {due}",
    ]
    status = clean_text(item.get("status")).casefold() or "proposed"
    if item.get("carriedOver") is True:
        status = f"{status}, carried over"
    return f"{number}. {text} — {', '.join(detail)} ({status})"


def _brief_summary_text(parts: list, summary: dict, layout) -> str:
    """The brief layout: blank lines between sections and numbered actions.

    Kept apart from the earlier schemas' renderer so a stored summary still
    reads exactly as the answer that was saved from it.
    """
    for heading, key in layout:
        values = summary.get(key) or []
        if key == "agreedTargets" and not values:
            # Saying a target was not "found" reads as a gap in the review. The
            # commitments are above; only a separate development target is absent.
            parts.extend(("", heading,
                          "The commitments agreed in this meeting are listed in the action plan above."))
            continue
        if not values:
            continue
        parts.extend(("", heading))
        for position, item in enumerate(values, start=1):
            if key == "actions" and isinstance(item, dict):
                parts.append(_brief_action_line(position, item))
            elif not isinstance(item, dict) and clean_text(item):
                parts.append(f"• {clean_text(item)}")
    return "\n".join(parts)


def meeting_summary_plain_text(summary: dict) -> str:
    parts = []
    title = clean_text(summary.get("title"))
    overview = clean_text(summary.get("overview"))
    if title:
        parts.append(title)
    if overview:
        parts.append(overview)
    has_agreed_targets = "agreedTargets" in summary
    brief = "previousTargets" in summary
    # The brief layout leads with what the last review left open, so the plan
    # is read against it. Stored summaries from the earlier schemas keep their
    # original heading order, which is what their saved answers were built from.
    layout = (
        ("Strengths", "strengths"),
        ("Areas for development", "developmentAreas"),
        ("From last time", "previousTargets"),
        ("Action plan", "actions"),
        ("Agreed targets", "agreedTargets"),
        ("Support", "support"),
    ) if brief else (
        ("Key points", "keyPoints"),
        ("Strengths", "strengths"),
        ("Areas for development", "developmentAreas"),
        ("Agreed targets", "agreedTargets"),
        ("Action plan" if has_agreed_targets else "Actions", "actions"),
        ("Not agreed / withdrawn", "notAgreed"),
        ("Next steps", "nextSteps"),
        ("Support", "support"),
    )
    if brief:
        return _brief_summary_text(parts, summary, layout)
    for heading, key in layout:
        values = summary.get(key) or []
        if key == "agreedTargets" and has_agreed_targets and not values:
            parts.extend((heading, "- No agreed target found in the available transcript."))
            continue
        if not values:
            continue
        parts.append(heading)
        for item in values:
            if isinstance(item, dict):
                text = clean_text(item.get("title"))
                owner = clean_text(item.get("owner"))
                due = clean_text(item.get("dueDate"))
                if owner or due:
                    text = f"{text} ({', '.join(part for part in [owner, due] if part)})"
                status = clean_text(item.get("status"))
                if key == "actions" and has_agreed_targets and status in {"Agreed", "Proposed"}:
                    text = f"{status}: {text}"
                if key == "actions" and item.get("carriedOver") is True:
                    text = f"{text} [carried over]"
            else:
                text = clean_text(item)
            if text:
                parts.append(f"- {text}")
    return "\n".join(parts)


@dataclass(frozen=True)
class MeetingSummaryContext:
    """The only meeting facts the recap prompt reads.

    ``CoachCalendarEvent`` already has this shape, which is why
    ``openai_meeting_summary`` takes either. A Review whose meeting was held
    outside Teams has no calendar row to read these from, but it still has a
    learner, a coach and a Review template -- see
    ``_review_instance_meeting_summary_context``.
    """

    event_type: str = ""
    review_template_id: str | None = None
    learner_name: str = ""
    owner_name: str = ""
    review_context: dict | None = None


def should_reuse_coach_meeting_summary(
    existing,
    transcript_hash: str,
    *,
    retry_failed: bool = False,
) -> bool:
    """Keep valid/edited summaries, but allow an explicit retry of a failed row."""
    if not existing:
        return False
    existing_hash = clean_text(existing[0])
    existing_status = clean_text(existing[1])
    if existing_status == "edited":
        return True
    if existing_hash != transcript_hash:
        return False
    return not (retry_failed and existing_status == "failed")
