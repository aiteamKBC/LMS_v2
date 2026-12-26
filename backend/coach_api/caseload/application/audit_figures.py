"""Audit-mirror figures for a caseload in one query each: evidenced KSB counts and whole-
programme OTJ hours, keyed by LearnerProfile id. An unreachable mirror leaves the stored
figures in place.
"""

from audit_api.last_audit_ledger_views import _connection as audit_connection
from coach_api.caseload.infrastructure.aptem_ids import caseload_aptem_ids
from coach_api.shared.infrastructure.log import logger

from django.db import DatabaseError
from django.db.utils import ConnectionDoesNotExist
from learner_api.student_activity_data import (
    read_audit_hour_totals_bulk,
    read_evidenced_ksb_counts_bulk,
)


def caseload_evidenced_ksb_counts(rows) -> dict[int, int]:
    """Evidenced KSB counts for a caseload, keyed by LearnerProfile id.

    The coach surfaces recompute KSB progress per learner from the curriculum
    profile and every progress entry -- about a quarter-second each, which a
    40-learner caseload cannot absorb, and which reads 0 for learners whose
    evidence lives in the audit mirror rather than the LMS training plan. This
    is the same audit KSB mapping the figure is drawn from there, in one query.
    """
    aptem_by_profile = caseload_aptem_ids(rows)
    if not aptem_by_profile:
        return {}
    try:
        with audit_connection().cursor() as cursor:
            counts = read_evidenced_ksb_counts_bulk(cursor, aptem_by_profile.values())
    except (ConnectionDoesNotExist, DatabaseError) as exc:
        # A display upgrade, not a dependency: the caseload still renders.
        logger.warning("Could not read audit KSB counts for caseload: %s", exc)
        return {}
    return {
        profile_id: counts[aptem_id]
        for profile_id, aptem_id in aptem_by_profile.items()
        if aptem_id in counts
    }


def caseload_audit_hour_totals(rows) -> dict[int, dict]:
    """Whole-programme OTJ hours for a caseload, keyed by LearnerProfile id.

    The coach surfaces used to quote `Learner.learners.completed_hours`, which
    only counts time reflected against the LMS training plan. The learner's own
    workspace shows the Audit figures instead (TP Planned from
    "Last_audit".learners, LMS Actual from the accepted manual ledger), so a
    coach and their learner were reading two different numbers for the same
    thing. This pulls the learner-page figures for the whole caseload in one
    query so both sides agree.

    `aptem_id` is not on LearnerProfile; it comes off the enrolment source row
    already attached as `_caseload_source` by fetch_caseload_learner_profiles.
    Learners with no Aptem link, or with no row in the audit mirror, are absent
    from the result and keep their existing figures.
    """
    aptem_by_profile = caseload_aptem_ids(rows)
    if not aptem_by_profile:
        return {}
    try:
        with audit_connection().cursor() as cursor:
            totals = read_audit_hour_totals_bulk(cursor, aptem_by_profile.values())
    except (ConnectionDoesNotExist, DatabaseError) as exc:
        # The caseload must still render on its stored figures if the audit
        # mirror is unreachable -- this is a display upgrade, not a dependency.
        logger.warning("Could not read audit OTJ totals for caseload: %s", exc)
        return {}
    return {
        profile_id: totals[aptem_id]
        for profile_id, aptem_id in aptem_by_profile.items()
        if aptem_id in totals
    }
