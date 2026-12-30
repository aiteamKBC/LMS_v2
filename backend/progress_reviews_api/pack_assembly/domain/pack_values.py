"""Pack values: the NOT_AVAILABLE marker, text, number and date parsing, and the evidence pool a deck draws from."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal, InvalidOperation


NOT_AVAILABLE = "Not available"


def _clean(value) -> str:
    return str(value or "").strip()


def _num(value, default=None):
    if value is None or value == "":
        return default
    if isinstance(value, (int, float, Decimal)):
        return float(value)
    try:
        return float(Decimal(str(value)))
    except (InvalidOperation, ValueError, TypeError):
        return default


def _parse_date(value):
    """Best-effort date parsing. EnrolmentUser.start_date/end_date are stored
    as TextField despite the name (see progress_reviews_api README), so a
    string, a date, a datetime, or None all need to resolve the same way."""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(text[:10] if fmt == "%Y-%m-%d" else text, fmt).date()
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(text).date()
    except ValueError:
        return None


def _iso(value):
    parsed = _parse_date(value) if not isinstance(value, (date, datetime)) else value
    if isinstance(parsed, datetime):
        parsed = parsed.date()
    return parsed.isoformat() if isinstance(parsed, date) else None


def evidence_pool_keys(pack: dict) -> tuple:
    """The pack lists the deck's evidence slides draw from, in order: the list
    an edit saved in the owner's chosen order (see edits.py), else the
    classified assignments and workplace activities, or — when neither has
    anything — every evidence row."""
    if "slide_evidence" in pack:
        return ("slide_evidence",)
    # A linked reading, video, podcast, PowerPoint or live session is learning
    # evidence, but it is neither an assignment nor a workplace activity. If
    # one is present, use the flat pool so future decks do not silently drop it.
    classified_count = len(pack.get("assignments") or []) + len(pack.get("workplace_activities") or [])
    if len(pack.get("evidence") or []) > classified_count:
        return ("evidence",)
    if pack.get("assignments") or pack.get("workplace_activities"):
        return ("assignments", "workplace_activities")
    return ("evidence",)


def _within(day, start, end) -> bool:
    return bool(day and start and end and start <= day <= end)
