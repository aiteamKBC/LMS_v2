"""Where a learner's review schedule starts and ends: the schedule window, the anchor
date reviews count from, and the debug line written when a learner's reviews are skipped
for a missing or invalid anchor.
"""
from coach_api.reviews.domain.types import (
    REVIEW_ANCHOR_INVALID_START,
    REVIEW_ANCHOR_MISSING_ROW,
    REVIEW_ANCHOR_MISSING_START,
)
from coach_api.shared.domain.dates import parse_date_value
from coach_api.shared.domain.values import clean_text
from coach_api.shared.infrastructure.log import logger
from datetime import date, datetime
from types import SimpleNamespace

import curriculum_api.review_management.application.learner_occurrences as review_application_learner_occurrences
from learner_api.models import CommercialUser, EnrolmentUser, LearnerProfile


def resolve_schedule_window(
    learner_id: int,
    commercial_rows: dict[int, CommercialUser],
    enrolment_rows: dict[int, EnrolmentUser],
    learner: LearnerProfile | None = None,
    *,
    prefer_learner_dates: bool = False,
) -> tuple[date | None, date | None]:
    """Resolve bounds, opting native review projections into personal dates.

    Imported reconciliation keeps the general programme window by default.
    Missing personal bounds retain the existing fallback; a supplied invalid
    personal date is parsed as missing, never replaced with a cohort date.
    """
    commercial_row = commercial_rows.get(learner_id)
    if commercial_row:
        start_value = (
            getattr(commercial_row, "start_date", None)
            or getattr(commercial_row, "learner_start_date", None)
        )
        end_value = (
            getattr(commercial_row, "end_date", None)
            or getattr(commercial_row, "learner_end_date", None)
        )
    else:
        enrolment_row = enrolment_rows.get(learner_id)
        start_value = (
            getattr(enrolment_row, "start_date", None)
            or getattr(enrolment_row, "learner_start_date", None)
        ) if enrolment_row else None
        end_value = (
            getattr(enrolment_row, "end_date", None)
            or getattr(enrolment_row, "learner_end_date", None)
            or getattr(enrolment_row, "apprenticeship_end_date", None)
            or getattr(enrolment_row, "practical_period_end_date", None)
        ) if enrolment_row else None

    if prefer_learner_dates:
        source_row = commercial_row or enrolment_rows.get(learner_id)
        start_value = getattr(source_row, "learner_start_date", None) or start_value
        end_value = getattr(source_row, "learner_end_date", None) or end_value

    start_value = start_value or getattr(learner, "start_date", None)
    end_value = end_value or getattr(learner, "end_date", None)
    start_date = parse_date_value(start_value)
    end_date = parse_date_value(end_value)
    if isinstance(start_date, datetime):
        start_date = start_date.date()
    if isinstance(end_date, datetime):
        end_date = end_date.date()
    return start_date, end_date


def resolve_learner_review_end_date(source) -> date | None:
    end_date = parse_date_value(getattr(source, "learner_end_date", None))
    return end_date.date() if isinstance(end_date, datetime) else end_date


def resolve_review_anchor_date(
    learner_id: int,
    commercial_rows: dict[int, CommercialUser],
    enrolment_rows: dict[int, EnrolmentUser],
) -> tuple[date | None, str | None]:
    """The anchor Review recurrence counts from -- STRICTLY the learner's own
    enrolment."Created_users"."Learner_start_date", or nothing at all.

    This is a distinct column from "Created_users"."Start_date" (the general
    enrolment/programme start date resolve_schedule_window and other
    scheduling legitimately read) -- the two can and do disagree for real
    learners, and only Learner_start_date is the authoritative business date
    for when Curriculum Review recurrence should count from. Using Start_date
    here was a bug: it produced missing/incorrect anchors for learners whose
    Start_date was blank or predated their actual Learner_start_date.

    Deliberately NOT ``resolve_schedule_window``. That helper ends with

        start_value = start_value or getattr(learner, "start_date", None)

    and "Learner"."learners".start_date is the profile mirror, which
    ``active_users.mirror_learner_placement`` stamps with the COHORT delivery
    window on every placement edit. For a window bound that fallback is
    reasonable -- it only decides how far ahead occurrences are listed. For the
    ANCHOR it is not: it silently turns "we do not know when this learner
    started" into "they started when their cohort did", and every Review date
    downstream inherits that guess with nothing to show it was guessed. A
    learner with no usable Learner_start_date must generate no Reviews,
    loudly -- never Start_date, never the profile mirror, never an Aptem
    column, never a cohort/programme date.

    The source-row preference (commercial first, then enrolment) matches
    ``resolve_schedule_window`` exactly, so no learner whose enrolment row
    carries a usable date sees their anchor move.

    The column is TEXT in Postgres (see EnrolmentUser.learner_start_date), so
    the raw value is always put through ``parse_date_value`` -- never compared
    to a ``date`` directly.

    Returns ``(anchor, None)`` or ``(None, reason)`` where reason is one of the
    REVIEW_ANCHOR_* constants above.
    """
    source_row = commercial_rows.get(learner_id) or enrolment_rows.get(learner_id)
    if source_row is None:
        return None, REVIEW_ANCHOR_MISSING_ROW

    raw_start = getattr(source_row, "learner_start_date", None)
    if not clean_text(raw_start):
        return None, REVIEW_ANCHOR_MISSING_START

    parsed = parse_date_value(raw_start)
    if isinstance(parsed, datetime):
        parsed = parsed.date()
    if parsed is None:
        return None, REVIEW_ANCHOR_INVALID_START
    return parsed, None


def log_review_anchor_skip(
    learner: LearnerProfile | SimpleNamespace,
    reason: str,
    *,
    programme_id: str | None,
    template_cache: dict[str, list[dict]] | None = None,
) -> None:
    """Say which Reviews were NOT generated for this learner, and why.

    One line per Review template the programme would have produced, so the
    message names the actual review_template_id / review_type_code a coach is
    missing rather than only the learner. Identifiers only -- no dates, no
    progress data, nothing beyond what is needed to find and fix the record.
    """
    try:
        templates = review_application_learner_occurrences.programme_review_template_identifiers(
            programme_id, template_cache=template_cache,
        )
    except Exception:  # a diagnostic must never be the thing that breaks a page
        templates = []

    base = (
        "Review generation skipped: no learner-specific start date. "
        "learner_id=%s learner_email=%s learner_name=%s programme_id=%s "
        "review_template_id=%s review_type_code=%s reason=%s"
    )
    learner_id = getattr(learner, "id", None)
    learner_email = clean_text(getattr(learner, "email", ""))
    learner_name = clean_text(getattr(learner, "full_name", "")) or clean_text(getattr(learner, "username", ""))
    if not templates:
        logger.debug(base, learner_id, learner_email, learner_name, programme_id, None, None, reason)
        return
    for template_id, type_code in templates:
        logger.debug(base, learner_id, learner_email, learner_name, programme_id, template_id, type_code, reason)
