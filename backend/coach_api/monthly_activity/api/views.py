"""Monthly activity HTTP endpoint."""

from coach_api.auth import authenticated_coach_email
from coach_api.auth import coach_access_required
from coach_api.caseload.application.metrics import apply_canonical_learner_metrics
from coach_api.caseload.application.metrics import apply_otjh_to_date_metrics
from coach_api.caseload.application.metrics import caseload_canonical_metrics
from coach_api.caseload.application.otjh import curriculum_expected_otjh_by_component_id
from coach_api.caseload.application.otjh import monthly_target_training_plan
from coach_api.caseload.application.otjh import parse_month_bounds
from coach_api.caseload.application.serializers import serialize_caseload_dashboard_learner
from coach_api.caseload.infrastructure.profiles import fetch_caseload_dashboard_profiles
from coach_api.directory.infrastructure.staff import coach_staff_display_name
from coach_api.errors import coach_error
from coach_api.monthly_activity.application.learners import build_monthly_activity_learner
from coach_api.monthly_activity.application.learners import monthly_activity_progress_by_profile
from coach_api.monthly_activity.domain.entries import monthly_event_is_between
from coach_api.monthly_activity.domain.targets import curriculum_monthly_target_hours_weeks
from coach_api.shared.domain.values import clean_text
from coach_api.shared.domain.values import to_int
from coach_api.shared.infrastructure.log import logger
from coach_api.timetable.application.generated import collect_generated_timetable
from coach_api.validation import ValidationError
from coach_api.validation import validation_error_response
from collections import defaultdict
from django.http import JsonResponse
from django.views.decorators.http import require_GET
from learner_api.teams_attendance import fetch_verified_teams_attendance_rows


@coach_access_required
@require_GET
def coach_monthly_activity(request):
    owner_email = authenticated_coach_email(request)
    try:
        start_date, end_date, month_label, month_key = parse_month_bounds(request.GET.get("month"))
    except ValidationError as exc:
        return validation_error_response(exc)
    try:
        rows = fetch_caseload_dashboard_profiles(owner_email)
        monthly_progress = monthly_activity_progress_by_profile(rows)
        canonical_metrics = caseload_canonical_metrics(rows, learner_workspace=True)
        for row in rows:
            row._monthly_activity_progress = monthly_progress.get(int(row.id), [])
        timetable_payload = collect_generated_timetable(
            owner_email,
            # Attendance is loaded from its dedicated projection below, and
            # Monthly Cycle does not render timetable scheduler queues.
            include_live_sessions=False,
            include_scheduler_queues=False,
        )
        events = [
            event
            for event in timetable_payload.get("events", [])
            if monthly_event_is_between(event, start_date, end_date)
        ]
        active_pairs = [
            (row, learner)
            for row in rows
            for learner in [apply_canonical_learner_metrics(
                apply_otjh_to_date_metrics(serialize_caseload_dashboard_learner(row)),
                canonical_metrics.get(int(row.id)),
                learner_workspace=True,
            )]
            if learner.get("enrollmentStatus") == "active"
        ]
        # Curriculum is the attendance source of truth: live-session
        # occurrences and their imported Microsoft Teams attendance reports.
        attendance_rows = fetch_verified_teams_attendance_rows(
            [row.id for row, _learner in active_pairs if getattr(row, "id", None)],
            start_date=start_date,
            end_date=end_date,
        )
        attendance_by_learner_id: dict[int, list[dict]] = defaultdict(list)
        for attendance_row in attendance_rows:
            learner_id = to_int(attendance_row.get("learner_id"))
            if learner_id:
                attendance_by_learner_id[learner_id].append(attendance_row)
        expected_otjh_by_component_id = curriculum_expected_otjh_by_component_id(
            [
                component_id
                for row, _learner in active_pairs
                for component_ids in curriculum_monthly_target_hours_weeks(monthly_target_training_plan(row))
                for component_id in component_ids
            ]
        )
        learners = [
            build_monthly_activity_learner(
                row,
                learner,
                events,
                start_date,
                end_date,
                attendance_rows=attendance_by_learner_id.get(to_int(learner.get("id")), []),
                expected_otjh_by_component_id=expected_otjh_by_component_id,
            )
            for row, learner in active_pairs
        ]
    except Exception:
        logger.exception("coach_monthly_activity_load_failed coach_account_id=%s month=%s", owner_email, month_key)
        return coach_error(
            request,
            code="database_unavailable",
            message="Unable to load monthly activity data.",
            status=503,
        )

    owner_name = coach_staff_display_name(owner_email) or next(
        (clean_text(getattr(row, "coach_name", "")) for row, _learner in active_pairs if clean_text(getattr(row, "coach_name", ""))),
        timetable_payload.get("owner_name") or "Coach",
    )
    on_track = sum(1 for learner in learners if learner["status"] == "on-track")
    need_attention = sum(1 for learner in learners if learner["status"] == "need-attention")
    at_risk = sum(1 for learner in learners if learner["status"] == "at-risk")
    all_ksb_codes = {
        code
        for learner in learners
        for code in learner["ksb"].get("codes", [])
    }

    return JsonResponse(
        {
            "owner": {"name": owner_name, "email": owner_email},
            "month": month_key,
            "monthLabel": month_label,
            "dateRange": {"start": start_date.isoformat(), "end": end_date.isoformat()},
            "summary": {
                "activeLearners": len(learners),
                "timelineItems": sum(len(learner["activities"]) for learner in learners),
                "learningActivities": sum(learner["learning"]["total"] for learner in learners),
                "quizzes": sum(learner["learning"]["quizzes"] for learner in learners),
                "videos": sum(learner["learning"]["videos"] for learner in learners),
                "components": sum(learner["learning"]["components"] for learner in learners),
                "coachingSessions": sum(learner["coaching"]["total"] for learner in learners),
                "bookedSessions": sum(learner["coaching"]["booked"] for learner in learners),
                "needsSchedule": sum(learner["coaching"]["needsSchedule"] for learner in learners),
                "evidence": sum(learner["evidence"]["submitted"] for learner in learners),
                "ksbTouched": len(all_ksb_codes),
                "otjhHours": round(sum(learner["otjh"]["monthlyHours"] for learner in learners), 1),
                "needsAction": sum(1 for learner in learners if learner["needsAction"]),
                "onTrack": on_track,
                "needAttention": need_attention,
                "atRisk": at_risk,
            },
            "learners": learners,
        }
    )
