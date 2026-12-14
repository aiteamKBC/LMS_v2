"""Per-coach caseload counts and performance metrics for the coach directory."""

from coach_api.caseload.domain.status import normalize_program_status
from coach_api.marking.domain.activity_types import ASSIGNMENT_ACTIVITY_TYPES
from coach_api.shared.domain.values import clean_text
from datetime import date
from datetime import timedelta
from django.db import connections
from django.db import router
from django.db.models.functions import Lower
from django.db.models.functions import Trim
from django.utils import timezone
from learner_api.models import LearnerProfile
from learner_api.review_history import REVIEW_TYPES


def caseload_counts_by_coach(coach_emails: set[str]) -> dict[str, dict[str, int]]:
    """Learner counts per coach email, in one pass over the caseload table.

    Reusing ``fetch_caseload_dashboard_profiles`` per coach would issue a query
    and serialise a full caseload for every card on the picker; each card shows
    two integers.
    """
    counts: dict[str, dict[str, int]] = {}
    if not coach_emails:
        return counts

    # Not ``.iterator()``: the pooled connection this runs over rejects the
    # server-side cursor it opens ("portal does not exist"). Three short columns
    # for the coached learners is a small result set to hold.
    rows = (
        LearnerProfile.objects.annotate(
            coach_email_key=Lower(Trim("coach_record__email")),
        )
        .filter(coach_email_key__in=sorted(coach_emails))
        .values_list("coach_email_key", "programme_status", "full_name")
    )
    for email_key, programme_status, full_name in rows:
        # The same "has a name" guard the caseload fetches apply — a row without
        # one is a placeholder and is not counted as a learner anywhere else.
        if not clean_text(full_name):
            continue
        bucket = counts.setdefault(email_key, {"total": 0, "active": 0})
        bucket["total"] += 1
        if normalize_program_status(programme_status) == "active":
            bucket["active"] += 1
    return counts


def coach_performance_metrics_by_coach(
    coach_emails: set[str], *, today: date | None = None,
) -> dict[str, dict]:
    """Summarise coach performance from the authoritative learner sources.

    Attendance and OTJH remain compact values in the shared dashboard read
    model. PR and MCM figures come from ``Learner.reviews`` and pending work
    comes from the assignment marking table; neither may be inferred from
    generated calendar events in a read-model payload.
    """
    if not coach_emails:
        return {}

    today = today or timezone.localdate()
    pr_start = today - timedelta(weeks=12)
    mcm_start = today - timedelta(weeks=4)
    # Production model names use Django's schema-qualified ``Schema\".\"table``
    # convention and therefore need the same outer quotes Django adds.
    from coach_api.read_model import MODEL_KEY, SCOPE_TYPE
    from coach_api.services.dashboard.service import CoachDashboardService
    from read_models.models import ReadModel

    table = '"platform_read_models"'
    database = router.db_for_read(ReadModel)

    # Do not select ``payload`` into Python. A single projection can contain
    # hundreds of full review-event objects; transferring and decoding all
    # projections made this directory request hit the 60-second DB timeout. Let
    # Postgres expand the JSONB and return only the small aggregate row.
    sql = f"""
        WITH selected AS (
            SELECT lower(trim(scope_id)) AS email, payload
              FROM {table}
             WHERE model_key = %s AND scope_type = %s AND schema_version = %s
               AND status = 'ready' AND lower(trim(scope_id)) = ANY(%s)
        ), coach_profiles AS (
            SELECT lower(trim(coaches.email)) AS email,
                   learners.id AS profile_id,
                   learners.enrolment_id,
                   learners.learner_type,
                   learners.full_name,
                   learners.programme_status
              FROM "Learner".learners AS learners
              JOIN curriculum.coaches AS coaches
                ON coaches.id = learners.coach_id
             WHERE lower(trim(coaches.email)) = ANY(%s)
               AND nullif(trim(learners.full_name), '') IS NOT NULL
        ), learner_profiles AS (
            SELECT email, profile_id, enrolment_id, learner_type
              FROM coach_profiles
             WHERE enrolment_id IS NOT NULL
               AND regexp_replace(
                   lower(coalesce(programme_status, '')), '[^a-z0-9]', '', 'g'
               ) IN ('active', 'delivery')
        ), learner_metrics AS (
            SELECT selected.email,
                   round(avg((learner->>'attendanceRate')::numeric)
                       FILTER (WHERE learner->>'enrollmentStatus' = 'active'
                               AND learner->>'attendanceRateAvailable' = 'true'
                               AND learner->>'attendanceRate' IS NOT NULL))::int AS attendance_rate,
                   count(*) FILTER (WHERE learner->>'enrollmentStatus' = 'active'
                                     AND learner->>'otjhRagStatus' = 'on-track')::int AS on_track,
                   count(*) FILTER (WHERE learner->>'enrollmentStatus' = 'active'
                                     AND learner->>'otjhRagStatus' = 'need-attention')::int AS need_attention,
                   count(*) FILTER (WHERE learner->>'enrollmentStatus' = 'active'
                                     AND learner->>'otjhRagStatus' = 'at-risk')::int AS at_risk
              FROM selected
              CROSS JOIN LATERAL jsonb_array_elements(
                  coalesce(selected.payload->'learners', '[]'::jsonb)
              ) AS learner
             GROUP BY selected.email
        ), review_rows AS (
            SELECT profiles.email,
                   CASE
                     WHEN lower(trim(reviews.review_type)) = ANY(%s) THEN 'progress-review'
                     WHEN lower(trim(reviews.review_type)) = ANY(%s) THEN 'mcm'
                   END AS family,
                   lower(trim(coalesce(reviews.status, ''))) IN (
                       'completed', 'complete', 'finished'
                   ) AS is_completed,
                   coalesce(reviews.completed_date, reviews.planned_scheduled_date)::date AS review_date
              FROM learner_profiles AS profiles
              JOIN "Learner".reviews AS reviews
                ON reviews.learner_id = profiles.profile_id
             WHERE lower(trim(reviews.review_type)) = ANY(%s)
                OR lower(trim(reviews.review_type)) = ANY(%s)
        ), review_metrics AS (
            SELECT email,
                   count(*) FILTER (WHERE is_completed)::int AS completed_reviews,
                   count(*) FILTER (WHERE family = 'progress-review'
                                     AND review_date BETWEEN %s AND %s)::int AS pr_required,
                   count(*) FILTER (WHERE family = 'progress-review' AND is_completed
                                     AND review_date BETWEEN %s AND %s)::int AS pr_completed,
                   count(*) FILTER (WHERE family = 'progress-review' AND NOT is_completed
                                     AND review_date BETWEEN %s AND %s AND review_date < %s)::int AS pr_overdue,
                   count(*) FILTER (WHERE family = 'mcm'
                                     AND review_date BETWEEN %s AND %s)::int AS mcm_required,
                   count(*) FILTER (WHERE family = 'mcm' AND is_completed
                                     AND review_date BETWEEN %s AND %s)::int AS mcm_completed,
                   count(*) FILTER (WHERE family = 'mcm' AND NOT is_completed
                                     AND review_date BETWEEN %s AND %s AND review_date < %s)::int AS mcm_overdue
              FROM review_rows
             GROUP BY email
        ), pending_assignment_metrics AS (
            SELECT profiles.email, count(*)::int AS pending_assignments
              FROM coach_profiles AS profiles
              JOIN "Learner".learning_reflection_submissions AS assignments
                ON assignments.learner_id = profiles.profile_id
               AND assignments.learner_kind = profiles.learner_type
             WHERE assignments.status IN ('submitted_for_tutor_review', 'escalated')
               AND lower(trim(assignments.activity_type)) = ANY(%s)
             GROUP BY profiles.email
        )
        SELECT selected.email,
               learner_metrics.attendance_rate,
               coalesce(pending_assignment_metrics.pending_assignments, 0),
               coalesce(learner_metrics.on_track, 0),
               coalesce(learner_metrics.need_attention, 0),
               coalesce(learner_metrics.at_risk, 0),
               coalesce(review_metrics.completed_reviews, 0),
               coalesce(review_metrics.pr_required, 0),
               coalesce(review_metrics.pr_completed, 0),
               coalesce(review_metrics.pr_overdue, 0),
               coalesce(review_metrics.mcm_required, 0),
               coalesce(review_metrics.mcm_completed, 0),
               coalesce(review_metrics.mcm_overdue, 0)
          FROM selected
          LEFT JOIN learner_metrics USING (email)
          LEFT JOIN review_metrics USING (email)
          LEFT JOIN pending_assignment_metrics USING (email)
    """
    progress_review_types = [value.casefold() for value in REVIEW_TYPES["progress-review"]]
    monthly_review_types = [value.casefold() for value in REVIEW_TYPES["monthly-coaching"]]
    params = [
        MODEL_KEY, SCOPE_TYPE, CoachDashboardService.SCHEMA_VERSION,
        sorted(coach_emails),
        sorted(coach_emails),
        progress_review_types, monthly_review_types,
        progress_review_types, monthly_review_types,
        pr_start, today, pr_start, today, pr_start, today, today,
        mcm_start, today, mcm_start, today, mcm_start, today, today,
        list(ASSIGNMENT_ACTIVITY_TYPES),
    ]
    with connections[database].cursor() as cursor:
        cursor.execute(sql, params)
        rows = cursor.fetchall()

    result: dict[str, dict] = {}
    for row in rows:
        (
            email, attendance_rate, pending_marking,
            on_track, need_attention, at_risk, completed_reviews,
            pr_required, pr_completed, pr_overdue,
            mcm_required, mcm_completed, mcm_overdue,
        ) = row
        progress_reviews = {
            "required": pr_required,
            "completed": pr_completed,
            "overdue": pr_overdue,
        }
        result[email] = {
            "available": True,
            "attendanceRate": attendance_rate,
            "progressReviewRate": (
                round(pr_completed / pr_required * 100) if pr_required else None
            ),
            "pendingMarking": pending_marking,
            "completedReviews": completed_reviews,
            "otjh": {
                "onTrack": on_track,
                "needAttention": need_attention,
                "atRisk": at_risk,
            },
            "progressReviews": progress_reviews,
            "monthlyCoaching": {
                "required": mcm_required,
                "completed": mcm_completed,
                "overdue": mcm_overdue,
            },
        }
    return result
