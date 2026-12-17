"""Timetable HTTP endpoint."""

from coach_api.auth import authenticated_coach_email
from coach_api.auth import coach_access_required
from coach_api.errors import coach_error
from coach_api.shared.domain.values import clean_text
from coach_api.shared.infrastructure.log import logger
from coach_api.timetable.application.generated import collect_generated_timetable
from coach_api.validation import ObjectValidator
from coach_api.validation import ValidationError
from coach_api.validation import validation_error_response
from django.http import JsonResponse
from django.views.decorators.http import require_GET


@coach_access_required
@require_GET
def coach_timetable(request):
    owner_email = authenticated_coach_email(request)
    validator = ObjectValidator(request.GET)
    start_date = validator.iso_date("start")
    end_date = validator.iso_date("end")
    if start_date and end_date and start_date > end_date:
        validator.error("end", "Must be on or after start.")
    try:
        validator.check()
    except ValidationError as exc:
        return validation_error_response(exc)
    include_live_sessions = clean_text(request.GET.get("include_live_sessions", "1")).casefold() not in {"0", "false", "no", "off"}
    include_scheduler_queues = clean_text(request.GET.get("include_scheduler_queues", "1")).casefold() not in {"0", "false", "no", "off"}
    # Catch-ups only: close this coach's elapsed catch-ups before listing them.
    from learner_api.catchup_outcomes import sync_catchup_outcomes
    sync_catchup_outcomes(owner_email=owner_email)

    try:
        # Read before projection: a concurrent booking change will trigger revalidation.
        from coach_api.outlook_review_links import review_booking_revision
        revision = (review_booking_revision(owner_email)
                    if request.headers.get('X-Review-Booking-Revision') == '1' else None)
        timetable_payload = collect_generated_timetable(
            owner_email,
            start_date=start_date,
            end_date=end_date,
            include_live_sessions=include_live_sessions,
            include_scheduler_queues=include_scheduler_queues,
            include_unlinked_bookings=True,
            include_progress_review_signoff=request.GET.get('include_progress_review_signoff') == '1',
        )
        # Elapsed meetings show Ended, or Completed when the learner attended.
        from coach_api.meeting_outcomes import annotate_meeting_outcomes
        annotate_meeting_outcomes(timetable_payload["events"])
        # Live sessions keep their own rule: Completed when any learner attended.
        from coach_api.live_session_outcomes import annotate_live_session_outcomes
        annotate_live_session_outcomes(timetable_payload["events"])
    except Exception:
        logger.exception("coach_timetable_load_failed coach_account_id=%s", owner_email)
        return coach_error(
            request,
            code="database_unavailable",
            message="Unable to load coach timetable data.",
            status=503,
        )

    return JsonResponse(
        {
            "owner": {"name": timetable_payload["owner_name"], "email": owner_email},
            "summary": timetable_payload["summary"],
            "events": timetable_payload["events"],
            "reviewGenerationIssues": timetable_payload.get("reviewGenerationIssues", []),
            "schedulerQueues": timetable_payload.get("schedulerQueues", {}),
            **({"reviewBookingRevision": revision} if revision is not None else {}),
        }
    )
