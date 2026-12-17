"""Read marking decisions; stored learner counters are not authoritative.

Current programme assignments count once per canonical component using the
tutor's submission verdict. Reflection counts retain their existing scope.
"""
import logging

from django.db import DatabaseError, connections
from .assignment_marking import current_assignment_submissions_sql, decision_order_sql

logger = logging.getLogger(__name__)

#: Component types assessed as a work product. Mirrors
#: coach_api.views.ASSIGNMENT_ACTIVITY_TYPES.
ASSIGNMENT_TYPES = ("assignment",)

#: Coach decisions that count as accepted, and as rejected. 'partial' counts as
#: accepted because the learner was awarded something; 'escalated' and
#: 'submitted_for_tutor_review' are neither -- nobody has decided yet.
ACCEPTED_STATUSES = ("accepted", "partial")
REJECTED_STATUSES = ("rejected", "referred")

TALLY_COLUMNS = (
    "accepted_assignments",
    "rejected_assignments",
    "accepted_reflections",
    "rejected_reflections",
)


def _learner_owner(cur, profile_id):
    """Return the canonical reflection owner identity for one profile."""
    cur.execute(
        'select id, learner_type from "Learner".learners where id = %s',
        [profile_id],
    )
    row = cur.fetchone()
    return row if row and row[0] is not None and row[1] else None


def compute_tally(profile_id):
    """The learner's marking counts, read from the submissions themselves.

    Returns a dict keyed by TALLY_COLUMNS, or None when the counts could not be
    read. No caller should interpret unavailable counts as zero.
    """
    try:
        with connections["enrolment"].cursor() as cur:
            owner = _learner_owner(cur, profile_id)
            if not owner:
                return None

            cur.execute(
                f"""
                WITH decisions AS (
                    SELECT DISTINCT ON (s.canonical_component_id) s.status
                    FROM {current_assignment_submissions_sql()} s
                    WHERE s.learner_id=%s AND s.learner_kind=%s
                    ORDER BY s.canonical_component_id,{decision_order_sql('s')}
                )
                SELECT 'assignment',status,count(*) FROM decisions GROUP BY status
                UNION ALL
                select coalesce(lower(btrim(c.type)), lower(btrim(s.activity_type))) as kind,
                       s.status,
                       count(*)
                  from "Learner"."learning_reflection_submissions" s
                  left join curriculum.components c on c.id = s.activity_id
                 where s.learner_id = %s and s.learner_kind = %s
                   and coalesce(lower(btrim(c.type)), lower(btrim(s.activity_type))) <> 'assignment'
                   and lower(btrim(s.activity_type)) <> 'assignment'
                 group by 1, 2
                """,
                [owner[0], owner[1], owner[0], owner[1]],
            )
            rows = cur.fetchall()
    except DatabaseError as exc:
        logger.warning("Could not compute the marking tally for %s: %s", profile_id, exc)
        return None

    tally = {column: 0 for column in TALLY_COLUMNS}
    for activity_kind, status, count in rows:
        status = str(status or "").strip().lower()
        is_assignment = str(activity_kind or "").strip().lower() in ASSIGNMENT_TYPES
        if status in ACCEPTED_STATUSES:
            key = "accepted_assignments" if is_assignment else "accepted_reflections"
        elif status in REJECTED_STATUSES:
            key = "rejected_assignments" if is_assignment else "rejected_reflections"
        else:
            # Still waiting on a coach; counted in neither.
            continue
        tally[key] += int(count or 0)
    return tally


def refresh_tally(profile_id):
    """Compatibility entry point: recount without writing legacy counters."""
    return compute_tally(profile_id)


def refresh_tally_for_submission(learner_kind, learner_id):
    """Recompute the canonical profile named by a submission owner."""
    try:
        with connections["enrolment"].cursor() as cur:
            cur.execute(
                'select id from "Learner".learners where id = %s and learner_type = %s',
                [learner_id, learner_kind],
            )
            row = cur.fetchone()
    except DatabaseError as exc:
        logger.warning("Could not resolve learner %s for the tally: %s", learner_id, exc)
        return None
    if not row:
        return None
    return refresh_tally(row[0])
