"""The learner's lecture register, cut to the review window."""

from __future__ import annotations

import logging

from progress_reviews_api.pack_assembly.domain.pack_values import (
    NOT_AVAILABLE,
    _clean,
    _parse_date,
    _within,
)
from progress_reviews_api.period import ReviewPeriod

logger = logging.getLogger('progress_reviews_api.review_pack')


def _build_attendance_section(source, period: ReviewPeriod, warnings: list) -> dict:
    """The learner's lecture register — the same rows the learner page's
    attendance view summarises (attendance_lectures.lecture_register) — cut to
    the review window. Upcoming sessions are not attendance yet."""
    try:
        from learner_api.attendance import _summarize_attendance
        from learner_api.attendance_lectures import lecture_register

        rows = [row for row in lecture_register(source) if row.get("attendance_status") != "upcoming"]
    except Exception as exc:  # live external DB: network/config errors are expected
        logger.warning("Progress review: attendance lookup failed for learner %s: %s", source.id, exc)
        warnings.append("Attendance register could not be reached; attendance section is 'Not available'.")
        return {
            "attendance_percentage": NOT_AVAILABLE,
            "monthly_summary": [],
            "missed_sessions": NOT_AVAILABLE,
            "catch_ups_completed": NOT_AVAILABLE,
            "catch_ups_needed": NOT_AVAILABLE,
            "engagement_notes": NOT_AVAILABLE,
        }

    window_rows = [
        row for row in rows
        if _within(row.get("session_date"), period.review_period_start, period.review_period_end)
    ]
    summary = _summarize_attendance(window_rows) if window_rows else None
    if summary is None:
        warnings.append("No attendance register rows fall inside this review window.")
        return {
            "attendance_percentage": NOT_AVAILABLE,
            "monthly_summary": [],
            "missed_sessions": 0,
            "catch_ups_completed": 0,
            "catch_ups_needed": 0,
            "engagement_notes": "No recorded sessions in this review period.",
        }

    # sessionHistory statuses are attended/missed/late.
    status_bucket = {"attended": "present", "present": "present", "missed": "absent", "absent": "absent", "late": "late"}
    monthly: dict[tuple, dict] = {}
    for entry in summary.get("sessionHistory") or []:
        entry_date = _parse_date(entry.get("date"))
        if not entry_date:
            continue
        bucket = monthly.setdefault(
            (entry_date.year, entry_date.month),
            {"month": entry_date.strftime("%B %Y"), "sessions": 0, "present": 0, "absent": 0, "late": 0},
        )
        bucket["sessions"] += 1
        key = status_bucket.get(_clean(entry.get("status")).lower())
        if key:
            bucket[key] += 1

    absent = summary.get("absent", 0) or 0
    catchup = summary.get("catchup", 0) or 0
    catch_ups_needed = max(0, absent - catchup)
    rate = summary.get("attendanceRate")

    if rate is not None and rate >= 90:
        notes = "Attendance is strong across the review period; no engagement concerns identified."
    elif rate is not None and rate >= 80:
        notes = "Attendance is broadly on track; monitor missed sessions and confirm catch-ups are booked."
    elif rate is not None:
        notes = "Attendance is below the expected threshold for this period; agree a recovery plan with the learner."
    else:
        notes = NOT_AVAILABLE

    return {
        "attendance_percentage": rate if rate is not None else NOT_AVAILABLE,
        "monthly_summary": [monthly[key] for key in sorted(monthly)],
        "missed_sessions": absent,
        "catch_ups_completed": catchup,
        "catch_ups_needed": catch_ups_needed,
        "engagement_notes": notes,
    }
