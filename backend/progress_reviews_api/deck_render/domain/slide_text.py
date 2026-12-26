"""Slide text values: NOT_AVAILABLE-aware numbers, date and month labels, RAG wording and the breadcrumb."""

from __future__ import annotations

from progress_reviews_api.pptx_theme import THEME
from progress_reviews_api.review_pack import NOT_AVAILABLE


MONTH_LABEL = "%B"


def _s(value) -> str:
    return NOT_AVAILABLE if value is None else str(value)


def _pct(value) -> str:
    return f"{value}%" if value not in (None, NOT_AVAILABLE) else NOT_AVAILABLE


def _hours(value) -> str:
    """'{value}h', or NOT_AVAILABLE untouched -- appending the unit straight
    to _s()'s output would otherwise read as the malformed "Not availableh"."""
    return f"{value}h" if value not in (None, NOT_AVAILABLE) else NOT_AVAILABLE


def _month_range_label(start_iso: str, end_iso: str) -> str:
    from datetime import date

    try:
        start = date.fromisoformat(start_iso)
        end = date.fromisoformat(end_iso)
    except (TypeError, ValueError):
        return NOT_AVAILABLE
    if start.year == end.year and start.month == end.month:
        return start.strftime(f"{MONTH_LABEL} %Y")
    if start.year == end.year:
        return f"{start.strftime(MONTH_LABEL)} to {end.strftime(MONTH_LABEL)} {end.year}"
    return f"{start.strftime('%d %b %Y')} to {end.strftime('%d %b %Y')}"


def _date_label(iso_value: str) -> str:
    from datetime import date

    try:
        return date.fromisoformat(iso_value).strftime("%d %b %Y")
    except (TypeError, ValueError):
        return NOT_AVAILABLE


def _rag_label_and_tone(otj_status: str):
    """Maps this project's real 3-level OTJH status to the deck's RAG word and
    colour. Deliberately 3 levels, not the 5 the reference decks show in one
    example ("Amber-Green") — that finer grain has no source data behind it
    here, and this feature does not invent a distinction it cannot justify."""
    status = (otj_status or "").strip().lower()
    if status == "on track":
        return "Green", THEME.rag_green
    if status == "need attention":
        return "Amber", THEME.rag_amber
    if status == "at risk":
        return "Red", THEME.rag_red
    return NOT_AVAILABLE, THEME.text_muted


def _breadcrumb(pack) -> str:
    learner = pack["learner"]
    label = pack["review"].get("review_label") or "Progress Review"
    return f"{_s(learner.get('programme'))} | {label} | {_s(learner.get('full_name'))}"
