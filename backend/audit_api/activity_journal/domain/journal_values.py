"""The rules a journal-hours proposal follows: which columns a run fills, the auditor's
offset and how each row's own offset is derived, the value a row gets (elapsed range,
media runtime or the reading+quiz reference), the reading-only test, the exact
planned-hour split and the comment check. Pure values, no database.
"""
from __future__ import annotations

import hashlib
from decimal import Decimal

from audit_api.actual_hours import rules
from audit_api.actual_hours.service import ServiceError


# Only these categories get a calculated value.
ELIGIBLE_CATEGORIES = ("reading+quiz", "video", "audio")
PLANNED_BASIS_LMS_SHARE = "aptem_lms_component_share"
BASIS_REFERENCE = "reading_quiz_reference"
BASIS_MEDIA = "media_duration"
BASIS_ELAPSED = "timestamp_elapsed"
# The journal's own column is capped at 50 hours by a CHECK constraint.
MAX_JOURNAL_HOURS = Decimal("50")


def _fingerprint(row, seconds, offset_minutes):
    payload = "|".join(str(value) for value in (
        row["id"], row["category"], row["activity_id"], row["timestamp_label"],
        row["actual_hours"], seconds, offset_minutes, rules.RULE_VERSION,
    ))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


FIELD_ACTUAL = "actual"
FIELD_PLANNED = "planned"
FIELD_BOTH = "both"
CALCULATION_FIELDS = (FIELD_BOTH, FIELD_ACTUAL, FIELD_PLANNED)


def validate_fields(value) -> str:
    """Which column(s) this run proposes: actual hours, planned hours or both."""
    if value in (None, ""):
        return FIELD_BOTH
    field = str(value).strip().lower()
    if field not in CALCULATION_FIELDS:
        raise ServiceError(f"fields must be one of: {', '.join(CALCULATION_FIELDS)}.",
                           status=400, code="invalid_fields")
    return field


MODE_FIXED = "fixed"
MODE_SPREAD = "spread"
OFFSET_MODES = (MODE_SPREAD, MODE_FIXED)


def validate_offset_mode(value) -> str:
    if value in (None, ""):
        return MODE_SPREAD
    mode = str(value).strip().lower()
    if mode not in OFFSET_MODES:
        raise ServiceError(f"offset_mode must be one of: {', '.join(OFFSET_MODES)}.",
                           status=400, code="invalid_offset_mode")
    return mode


def row_offset_minutes(row, mode: str, offset_minutes: int) -> int:
    """The offset for ONE row.

    ``fixed`` → the auditor's chosen offset for every row.
    ``spread`` → an offset derived from this row's own identity. It is a hash,
    not a random draw: the same row yields the same offset on every run, so a
    month can be recalculated and reproduced exactly, and every value can be
    explained from the row it belongs to.
    """
    if mode == MODE_FIXED:
        return offset_minutes
    seed = f"{row['id']}|{row.get('activity_id')}|{row['category']}|{rules.RULE_VERSION}"
    digest = hashlib.sha256(seed.encode("utf-8")).digest()
    index = int.from_bytes(digest[:8], "big") % len(rules.PERMITTED_OFFSET_MINUTES)
    return rules.PERMITTED_OFFSET_MINUTES[index]


def validate_offset_minutes(value) -> int:
    """The one offset an auditor picked for this run."""
    if value in (None, ""):
        return 0
    try:
        offset = int(value)
    except (TypeError, ValueError) as error:
        raise ServiceError("offset_minutes must be a whole number of minutes.",
                           status=400, code="invalid_offset") from error
    if offset not in rules.PERMITTED_OFFSET_MINUTES:
        allowed = ", ".join(f"{item:+d}" for item in rules.PERMITTED_OFFSET_MINUTES)
        raise ServiceError(f"offset_minutes must be one of: {allowed}.",
                           status=400, code="invalid_offset")
    return offset


def _reference_seconds(row, offset_minutes: int = 0):
    """The calculated value for one row, or ``(None, None, reason)`` when there
    is none.

    Nothing is invented: a genuine time range wins and is never shifted, a media
    row needs its configured duration, and reading+quiz uses the 29-minute
    reference from the contract. The run's offset applies to the reference
    values only, and a result under one minute is skipped rather than clamped.
    """
    label = (row.get("timestamp_label") or "").strip()
    if rules.source_category(None, label) == rules.SOURCE_TIMESTAMPED:
        start, _, end = label.partition("-")
        try:
            import datetime
            elapsed = rules.elapsed_seconds(datetime.time.fromisoformat(start.strip()),
                                            datetime.time.fromisoformat(end.strip()))
        except ValueError:
            return None, None, "unreadable timestamp range"
        if elapsed is None or elapsed < rules.MINIMUM_DURATION_SECONDS:
            return None, None, "timestamp range is under one minute"
        return elapsed, BASIS_ELAPSED, None

    offset_seconds = int(offset_minutes) * rules.MINUTE
    if row["category"] == "reading+quiz":
        # Input Reading/Quiz has no measured duration behind it, so the value is
        # reported on a 5-minute grid: 29 + offset snapped to the nearest 5,
        # giving 15/20/25/30/35/40. The top offset would snap to 45, one minute
        # above the contract's 44-minute normal upper bound, so it steps down to
        # the last in-band grid point instead of pushing the month into the
        # long-tail band.
        seconds = rules.snap_to_grid(rules.READING_QUIZ_REFERENCE_SECONDS + offset_seconds)
        while seconds > rules.INPUT_READING_NORMAL_MAX:
            seconds -= rules.INPUT_GRID_SECONDS
        basis = BASIS_REFERENCE
    else:
        # Video/audio report the media's own runtime. A real measured length is
        # used as it stands — no offset, no rounding.
        media = rules.minutes_to_seconds(row.get("configured_duration_min"))
        if not media:
            return None, None, "no configured media duration"
        seconds = media
        basis = BASIS_MEDIA
    if seconds < rules.MINIMUM_DURATION_SECONDS:
        return None, None, f"{offset_minutes:+d} min would leave it under one minute"
    return seconds, basis, None


def is_reading_only(row) -> bool:
    """A reading with no quiz attached — the rows the Aptem LMS plan is shared
    across. A row that carries a quiz, or has no reading content at all, is not
    one of them."""
    if row.get("category") != "reading+quiz":
        return False
    if row.get("quiz_id") is not None:
        return False
    return bool(row.get("reading_type") or row.get("reading_iframe_url")
                or row.get("reading_text_body"))


def planned_share(total_hours: Decimal, row_count: int) -> Decimal | None:
    """The even share of the month's LMS planned hours, for display/limit checks."""
    if not row_count or total_hours is None or total_hours <= 0:
        return None
    return (Decimal(total_hours) / Decimal(row_count)).quantize(rules.HOURS_QUANTUM)


def planned_allocation(total_hours: Decimal, row_ids) -> dict:
    """Split the month's LMS planned hours across the reading-only rows so the
    parts add back up to the total **exactly**.

    An even share rounded to 4 dp would drift (23h over 22 rows leaves 0.001h
    unaccounted), and a monthly plan that no longer sums to Aptem's figure is a
    reporting error. Each row takes the difference between two running totals,
    so the rounding remainder lands on real rows instead of vanishing.
    """
    ordered = list(row_ids)
    if not ordered or total_hours is None or Decimal(total_hours) <= 0:
        return {}
    total = Decimal(total_hours)
    count = len(ordered)
    allocation = {}
    previous = Decimal("0")
    for index, row_id in enumerate(ordered, start=1):
        running = (total * index / count).quantize(rules.HOURS_QUANTUM)
        allocation[row_id] = running - previous
        previous = running
    return allocation


def _same(left, right) -> bool:
    """Two proposed values are the same, treating NULL as a value."""
    if left is None or right is None:
        return left is None and right is None
    return Decimal(str(left)) == Decimal(str(right))


def validate_comment(comment):
    """Empty legacy payloads are compatible; entered comments cannot be stored."""
    if comment not in (None, ""):
        raise ServiceError("Revision comments are no longer supported; no decision was saved.",
                           status=400, code="revision_comment_not_supported")
