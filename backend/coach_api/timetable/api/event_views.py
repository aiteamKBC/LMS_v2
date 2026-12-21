"""Timetable event HTTP endpoints: schedule, book, act on, and read meeting content."""

from coach_api.auth import authenticated_coach_email
from coach_api.auth import authenticated_coach_id
from coach_api.auth import coach_access_required
from coach_api.auth import is_coach_view_as
from coach_api.booking_hours import validate_coach_session_start
from coach_api.calendar_booking.application.reservations import CalendarSyncInProgress
from coach_api.calendar_booking.application.reservations import LearnerCalendarConflict
from coach_api.calendar_booking.application.reservations import booking_request_matches_record
from coach_api.calendar_booking.application.reservations import coach_learner_personal_calendar_conflicts
from coach_api.calendar_booking.application.reservations import persist_calendar_sync_reservation
from coach_api.calendar_booking.application.reservations import reserve_coach_calendar_booking
from coach_api.calendar_booking.application.reserved_events import cancel_reserved_calendar_event
from coach_api.calendar_booking.application.reserved_events import synchronize_reserved_calendar_event
from coach_api.calendar_booking.domain.policy import calendar_idempotency_key
from coach_api.caseload.infrastructure.profiles import build_learner_profile_map
from coach_api.caseload.infrastructure.profiles import fetch_caseload_learner_profiles
from coach_api.caseload.infrastructure.profiles import fetch_owner_active_learner_profiles
from coach_api.caseload.infrastructure.profiles import fetch_owner_name
from coach_api.errors import coach_error
from coach_api.meetings.api.views import coach_meeting_artifact_content_response
from coach_api.meetings.domain.sync_status import TEAMS_SYNC_LINK_MISSING_MESSAGE
from coach_api.meetings.domain.sync_status import public_graph_sync_warning
from coach_api.meetings.infrastructure.graph_snapshot import coach_meeting_artifact_record
from coach_api.models import CoachAbsenceReport
from coach_api.models import CoachCalendarEvent
from coach_api.review_sources import ReviewCreationBlocked
from coach_api.review_sources import native_review_creation_policy
from coach_api.reviews.application.definitions import _imported_review_definition
from coach_api.reviews.application.instances import ReviewTemplateUnavailableError
from coach_api.reviews.application.instances import require_review_template_for_first_linkage
from coach_api.reviews.application.status_sync import _sync_calendar_record_to_review_instance_status
from coach_api.reviews.domain.form_fields import MONTHLY_COACHING_AGREEMENT_RESPONSE_IDS
from coach_api.reviews.domain.form_fields import MONTHLY_COACHING_REQUIRED_RESPONSE_IDS
from coach_api.reviews.domain.form_fields import MONTHLY_COACHING_RESPONSE_IDS
from coach_api.reviews.domain.form_fields import MONTHLY_COACHING_YES_NO_RESPONSE_IDS
from coach_api.reviews.domain.form_fields import PROGRESS_REVIEW_KEY_THEMES
from coach_api.reviews.domain.form_fields import PROGRESS_REVIEW_RATING_RESPONSE_IDS
from coach_api.reviews.domain.form_fields import PROGRESS_REVIEW_REQUIRED_RESPONSE_IDS
from coach_api.reviews.domain.form_fields import PROGRESS_REVIEW_RESPONSE_IDS
from coach_api.reviews.domain.form_fields import PROGRESS_REVIEW_YES_NO_RESPONSE_IDS
from coach_api.shared.api.requests import parse_json_body
from coach_api.shared.domain.dates import parse_date_value
from coach_api.shared.domain.values import clean_email
from coach_api.shared.domain.values import clean_text
from coach_api.shared.domain.values import normalize_email
from coach_api.shared.infrastructure.log import logger
from coach_api.timetable.application.events import build_booked_calendar_event
from coach_api.timetable.application.events import build_catchup_calendar_event
from coach_api.timetable.application.events import overlay_calendar_record
from coach_api.timetable.application.generated import find_catchup_calendar_record
from coach_api.timetable.application.generated import find_catchup_template_event
from coach_api.timetable.application.generated import find_generated_timetable_event
from coach_api.timetable.domain.events import CATCH_UP_EVENT_TYPE
from coach_api.timetable.domain.events import COACH_BOOKABLE_EVENT_TYPES
from coach_api.timetable.domain.events import TIMETABLE_DEFAULT_DURATION_MINUTES
from coach_api.timetable.infrastructure.calendar_records import calendar_record_has_launch_url
from coach_api.timetable.infrastructure.calendar_records import calendar_record_needs_schedule_repair
from coach_api.timetable.infrastructure.calendar_records import save_calendar_sync_warning
from coach_api.validation import ObjectValidator
from coach_api.validation import ValidationError
from coach_api.validation import validation_error_response
from curriculum_api.catalogue.domain.values import parse_int
from datetime import date
from datetime import datetime
from django.db import DatabaseError
from django.db import transaction
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.http import require_GET
import curriculum_api.review_management.application.instance_lifecycle as review_application_instance_lifecycle
import curriculum_api.review_management.application.instance_signatures as review_application_instance_signatures
import curriculum_api.review_management.domain.instance_rules as review_domain_instance_rules
import curriculum_api.review_management.infrastructure.instance_rows as review_infrastructure_instance_rows


def coach_session_availability_error(kind, owner, day, start, duration, record=None):
    from coach_api.booking_availability import CoachAvailabilityUnavailable, ensure_coach_outlook_available, ensure_coach_support_slot_available
    from coach_api.booking_reservations import calendar_record_occupies_slot
    if kind not in {"student-support", "catch-up"}:
        return None
    if record and calendar_record_occupies_slot(record) and (
            record.scheduled_date, record.scheduled_time, record.duration_minutes) == (day, start, duration):
        return None
    check = ensure_coach_support_slot_available if kind == "student-support" else ensure_coach_outlook_available
    try:
        check(owner, day, start, duration, **({"record": record} if record else {}))
    except LearnerCalendarConflict as exc:
        return JsonResponse({"detail": str(exc)}, status=409)
    except CoachAvailabilityUnavailable as exc:
        return JsonResponse({"detail": str(exc)}, status=503)
    return None


@coach_access_required
@require_GET
def coach_timetable_event_artifact_content(request, event_key, artifact_type, artifact_id):
    if event_key.startswith("imported-review:") and is_coach_view_as(request):
        return JsonResponse({"detail": "Admin view-as cannot fetch migrated Teams content.", "code": "coach_view_as_read_only"}, status=403)
    owner_email = authenticated_coach_email(request)
    record = coach_meeting_artifact_record(owner_email, event_key)
    if not record:
        return JsonResponse({"detail": "Calendar event not found for this coach."}, status=404)
    if event_key.startswith('imported-review:'):
        definition = _imported_review_definition(owner_email, event_key)
        if not definition:
            return JsonResponse({'detail': 'Imported Review is not available for this coach.'}, status=404)
        family = (definition.get('template') or {}).get('reviewTypeCode')
        if family in {'aptem_mcm', 'aptem_progress_review'}:
            from coach_api.migrated_intelligence_views import _association
            from coach_api.bound_actual_session import BoundSessionConflict, bound_session

            overlay, linked, _definition = _association(request, event_key)
            if not overlay or not linked or linked.pk != record.pk:
                return JsonResponse({'detail': 'Imported meeting association is unavailable.'}, status=404)
            try:
                bound = bound_session(linked, overlay=overlay)
            except BoundSessionConflict:
                return JsonResponse({'detail': 'The meeting association changed. Reload the Review.',
                                     'code': 'ACTUAL_SESSION_CLAIM_CONFLICT'}, status=409)
            return coach_meeting_artifact_content_response(request, linked, event_key,
                artifact_type, artifact_id, imported_review=True,
                session=bound.context if bound else None,
                transcript_ready=(overlay.meeting_intelligence or {}).get('transcriptStatus') == 'available')
    return coach_meeting_artifact_content_response(request, record, event_key, artifact_type, artifact_id)


@coach_access_required
def coach_timetable_schedule_event(request):
    if request.method not in ("POST", "PATCH"):
        return JsonResponse({"detail": "Method not allowed."}, status=405)

    try:
        payload = parse_json_body(request)
        owner_email = authenticated_coach_email(request)
        validator = ObjectValidator(payload)
        event_key = validator.text("eventKey", required=True, max_length=255)
        scheduled_date = validator.iso_date("scheduledDate", required=True)
        scheduled_time = validator.clock_time("scheduledTime", required=True)
        duration_minutes = validator.integer(
            "durationMinutes", default=TIMETABLE_DEFAULT_DURATION_MINUTES, minimum=15, maximum=480
        )
        timezone_offset_minutes = validator.integer(
            "timezoneOffsetMinutes", default=0, minimum=-840, maximum=840
        )
        validator.check()
    except ValidationError as exc:
        return validation_error_response(exc)

    if event_key.startswith("imported-review:"):
        from coach_api.reconciliation_links import records_for_key
        mapped_records = records_for_key(event_key)
        if len(mapped_records) != 1 or clean_email(mapped_records[0].owner_email) != clean_email(owner_email):
            return coach_error(request, code="BOOKING_CONFLICT", message="Open the migrated review and use Book Meeting to schedule it.", status=409)
        event_key = mapped_records[0].event_key

    catchup_record, owner_name = find_catchup_calendar_record(owner_email, event_key)
    if catchup_record:
        try:
            validate_coach_session_start(catchup_record.event_type, scheduled_date, scheduled_time, duration_minutes,
                                         existing=catchup_record)
        except ValueError as exc:
            return validation_error_response(ValidationError({"scheduledTime": [str(exc)]}))
        learner_rows = fetch_owner_active_learner_profiles(owner_email)
        learner_map = build_learner_profile_map(learner_rows)
        learner = learner_map.get(catchup_record.learner_id)
        if learner and coach_learner_personal_calendar_conflicts(
            learner, scheduled_date, scheduled_time, duration_minutes, timezone_offset_minutes,
            exclude_record=catchup_record,
        ):
            return JsonResponse({"detail": "This learner is busy at that time. Choose another time."}, status=409)
        error = coach_session_availability_error(catchup_record.event_type, owner_email, scheduled_date,
                                                scheduled_time, duration_minutes, catchup_record)
        if error is not None:
            return error
        catchup_record.owner_name = owner_name or catchup_record.owner_name
        catchup_record.scheduled_date = scheduled_date
        catchup_record.scheduled_time = scheduled_time
        catchup_record.duration_minutes = duration_minutes
        catchup_record.target_date = catchup_record.target_date or scheduled_date
        catchup_record.status = CoachCalendarEvent.STATUS_SCHEDULED

        try:
            catchup_record = persist_calendar_sync_reservation(catchup_record)
        except LearnerCalendarConflict as exc:
            return JsonResponse({"detail": str(exc)}, status=409)
        except CalendarSyncInProgress:
            return coach_error(
                request,
                code="calendar_sync_in_progress",
                message="Calendar event synchronization is already in progress.",
                status=409,
            )
        base_event = build_catchup_calendar_event(
            catchup_record,
            owner_name=owner_name,
            learner=learner_map.get(catchup_record.learner_id),
        )
        if catchup_record.event_type == "student-support":
            base_event["_bookingInitiator"] = "coach"
        catchup_record, warning, _attempted = synchronize_reserved_calendar_event(
            catchup_record.pk, base_event
        )
        if not calendar_record_has_launch_url(catchup_record):
            warning = warning or TEAMS_SYNC_LINK_MISSING_MESSAGE
            catchup_record = save_calendar_sync_warning(catchup_record, reason=warning)
        else:
            catchup_record.last_graph_sync_error = public_graph_sync_warning(warning)
            catchup_record.save()

        updated_event = build_catchup_calendar_event(
            catchup_record,
            owner_name=owner_name,
            learner=learner_map.get(catchup_record.learner_id),
        )
        return JsonResponse({"event": updated_event, "warning": warning})

    catchup_template_event, owner_name = find_catchup_template_event(owner_email, event_key)
    if catchup_template_event:
        try:
            validate_coach_session_start("catch-up", scheduled_date, scheduled_time, duration_minutes)
        except ValueError as exc:
            return validation_error_response(ValidationError({"scheduledTime": [str(exc)]}))
        learner_rows = fetch_owner_active_learner_profiles(owner_email)
        learner_map = build_learner_profile_map(learner_rows)
        learner_id = int(catchup_template_event["learnerId"])
        learner = learner_map.get(learner_id)
        if learner and coach_learner_personal_calendar_conflicts(
            learner, scheduled_date, scheduled_time, duration_minutes, timezone_offset_minutes
        ):
            return JsonResponse({"detail": "This learner is busy at that time. Choose another time."}, status=409)
        error = coach_session_availability_error("catch-up", owner_email, scheduled_date, scheduled_time, duration_minutes)
        if error is not None:
            return error
        target_date = scheduled_date

        record, _ = CoachCalendarEvent.objects.get_or_create(
            event_key=event_key,
            defaults={
                "owner_email": owner_email,
                "owner_name": owner_name,
                "learner_profile_id": learner_id,
                "learner_name": clean_text(catchup_template_event.get("learner")),
                "learner_email": clean_text(catchup_template_event.get("email")),
                "event_type": CATCH_UP_EVENT_TYPE,
                "sequence": int(catchup_template_event.get("sequence") or 1),
                "target_date": target_date,
            },
        )
        record.learner_id = learner_id
        record.event_type = CATCH_UP_EVENT_TYPE
        record.sequence = int(catchup_template_event.get("sequence") or 1)
        record.target_date = target_date
        record.scheduled_date = scheduled_date
        record.scheduled_time = scheduled_time
        record.duration_minutes = duration_minutes
        record.status = CoachCalendarEvent.STATUS_SCHEDULED

        try:
            record = persist_calendar_sync_reservation(record)
        except LearnerCalendarConflict as exc:
            return JsonResponse({"detail": str(exc)}, status=409)
        except CalendarSyncInProgress:
            return coach_error(
                request,
                code="calendar_sync_in_progress",
                message="Calendar event synchronization is already in progress.",
                status=409,
            )
        base_event = build_catchup_calendar_event(
            record,
            owner_name=owner_name,
            learner=learner_map.get(record.learner_id),
        )
        record, warning, _attempted = synchronize_reserved_calendar_event(record.pk, base_event)
        if not calendar_record_has_launch_url(record):
            warning = warning or TEAMS_SYNC_LINK_MISSING_MESSAGE
            record = save_calendar_sync_warning(record, reason=warning)
        else:
            record.last_graph_sync_error = public_graph_sync_warning(warning)
            record.save()

        updated_event = build_catchup_calendar_event(
            record,
            owner_name=owner_name,
            learner=learner_map.get(record.learner_id),
        )
        return JsonResponse({"event": updated_event, "warning": warning})

    # A saved Native appointment remains manageable by its owner after Aptem
    # data arrives, even though it is absent from the primary Review list.
    existing_native = CoachCalendarEvent.objects.filter(
        event_key=event_key, owner_email__iexact=owner_email,
        event_type__in={"mcr", "progress-review", "review"},
        scheduled_date__isnull=False, scheduled_time__isnull=False,
    ).exclude(review_instance_id="").exclude(review_instance_id__isnull=True).first()
    try:
        base_event, owner_name = find_generated_timetable_event(owner_email, event_key)
    except DatabaseError:
        if not existing_native:
            raise
        base_event = None
    if not base_event and existing_native:
        from coach_api.reconciliation_links import for_calendar
        if for_calendar(existing_native):
            return JsonResponse({"detail": "The reconciled imported Review is unavailable. Reload before rescheduling."}, status=409)
        base_event = build_booked_calendar_event(existing_native)
        owner_name = existing_native.owner_name
    if not base_event:
        return JsonResponse({"detail": "Calendar event not found for this coach."}, status=404)
    session_type = clean_text(base_event.get("source")).lower()
    if session_type in {"catch-up", "student-support"}:
        current_session = CoachCalendarEvent.objects.filter(
            event_key=event_key, owner_email__iexact=owner_email,
            learner_profile_id=int(base_event["learnerId"]), event_type=session_type,
        ).first()
        try:
            validate_coach_session_start(session_type, scheduled_date, scheduled_time, duration_minutes,
                                         existing=current_session)
        except ValueError as exc:
            return validation_error_response(ValidationError({"scheduledTime": [str(exc)]}))
        error = coach_session_availability_error(session_type, owner_email, scheduled_date, scheduled_time,
                                                duration_minutes, current_session)
        if error is not None:
            return error
    if (
        base_event.get("reviewSource") == "aptem"
        and base_event.get("status") == CoachCalendarEvent.STATUS_COMPLETED
    ):
        return JsonResponse({"detail": "This historical imported review is read-only."}, status=409)

    target_date = parse_date_value(base_event.get("targetDate"))
    if isinstance(target_date, datetime):
        target_date = target_date.date()
    if not isinstance(target_date, date):
        return JsonResponse({"detail": "Target date is missing for this event."}, status=400)

    review_booking = (base_event.get("reviewSource") == "aptem"
                      or clean_text(base_event.get("source")).lower() in {"mcr", "progress-review", "review"})
    if review_booking:
        if payload.get("durationMinutes") in (None, ""):
            return JsonResponse({"detail": "durationMinutes is required for Review bookings."}, status=400)
        try:
            from coach_api.booking_hours import validate_review_time_precision
            validate_review_time_precision(payload.get("scheduledTime"))
        except ValueError as exc:
            return coach_error(request, code="INVALID_REVIEW_TIME", message=str(exc), status=400)

    learner_rows = fetch_owner_active_learner_profiles(owner_email)
    learner_map = build_learner_profile_map(learner_rows)
    base_learner = learner_map.get(int(base_event["learnerId"]))
    current_review_booking = None
    review_slot_is_replay = False
    if review_booking:
        current_review_booking = CoachCalendarEvent.objects.filter(
            event_key=event_key, owner_email__iexact=owner_email,
            learner_profile_id=int(base_event["learnerId"]),
        ).first()
        review_slot_is_replay = bool(current_review_booking
                                     and current_review_booking.status in {CoachCalendarEvent.STATUS_SCHEDULED, CoachCalendarEvent.STATUS_IN_PROGRESS}
                                     and (current_review_booking.scheduled_date,
                                          current_review_booking.scheduled_time,
                                          current_review_booking.duration_minutes)
                                     == (scheduled_date, scheduled_time, duration_minutes))
        if not review_slot_is_replay:
            try:
                from coach_api.booking_hours import validate_review_interval
                validate_review_interval(scheduled_date, scheduled_time, duration_minutes)
            except ValueError as exc:
                return coach_error(request, code="INVALID_REVIEW_TIME", message=str(exc), status=400)
    if base_event.get("reviewSource") != "aptem" and base_event.get("source") in {"mcr", "progress-review", "review"}:
        existing = CoachCalendarEvent.objects.filter(
            event_key=event_key, owner_email__iexact=owner_email,
            learner_profile_id=int(base_event["learnerId"]),
        ).first()
        if not (existing and existing.review_instance_id and existing.scheduled_date and existing.scheduled_time):
            policy = native_review_creation_policy(base_learner)
            if not policy["canAddReview"]:
                return JsonResponse(policy, status=409)

    if base_learner and not review_slot_is_replay and coach_learner_personal_calendar_conflicts(
        base_learner, scheduled_date, scheduled_time, duration_minutes,
        timezone_offset_minutes, exclude_record=current_review_booking,
        **({"business_time_zone": "Europe/London"} if review_booking else {}),
    ):
        return JsonResponse({"detail": "This learner is busy at that time. Choose another time."}, status=409)
    if review_booking and not review_slot_is_replay:
        try:
            from coach_api.booking_availability import ensure_coach_review_slot_available
            ensure_coach_review_slot_available(owner_email, scheduled_date, scheduled_time,
                                               duration_minutes, record=current_review_booking)
        except LearnerCalendarConflict as exc:
            return JsonResponse({"detail": str(exc)}, status=409)
        except Exception as exc:
            from coach_api.booking_availability import CoachAvailabilityUnavailable
            if isinstance(exc, CoachAvailabilityUnavailable):
                return coach_error(request, code="AVAILABILITY_UNAVAILABLE", message=str(exc), status=503)
            raise

    record, _ = CoachCalendarEvent.objects.get_or_create(
        event_key=event_key,
        defaults={
            "owner_email": owner_email,
            "owner_name": owner_name,
            "learner_profile_id": int(base_event["learnerId"]),
            "learner_name": clean_text(base_event.get("learner")),
            "learner_email": clean_text(base_event.get("email")),
            "event_type": clean_text(base_event.get("source")),
            "sequence": int(base_event.get("sequence") or 1),
            "target_date": target_date,
        },
    )
    if record.status in {
        CoachCalendarEvent.STATUS_AWAITING_SIGNATURE,
        CoachCalendarEvent.STATUS_COMPLETED,
    }:
        return JsonResponse(
            {"detail": "A submitted or completed review cannot be scheduled again."},
            status=409,
        )
    review_template_id = clean_text(base_event.get("reviewTemplateId"))
    # A review-driven event must not become scheduled unless canonical
    # linkage is guaranteed. Rescheduling an already-linked row (record
    # already carries review_instance_id) never re-resolves the template --
    # that instance stays valid even if its template is later archived.
    first_time_linkage = bool(review_template_id) and not record.review_instance_id
    if first_time_linkage:
        try:
            require_review_template_for_first_linkage(review_template_id)
        except (ReviewTemplateUnavailableError, ReviewCreationBlocked) as exc:
            return JsonResponse(getattr(exc, "policy", {"detail": str(exc)}), status=409)

    expected_booking = None
    if record.status == CoachCalendarEvent.STATUS_IN_PROGRESS:
        expected = payload.get('expectedBooking')
        if not isinstance(expected, dict) or base_learner is None:
            return JsonResponse({'detail': 'Reload the existing booking before rescheduling.'}, status=409)
        try:
            expected_validator = ObjectValidator(expected)
            expected_booking = (
                expected_validator.iso_date('scheduledDate', required=True),
                expected_validator.clock_time('scheduledTime', required=True),
                expected_validator.integer('durationMinutes', required=True, minimum=15, maximum=480),
            )
            expected_validator.check()
        except ValidationError as exc:
            return validation_error_response(exc)
        if record.owner_email.casefold() != owner_email.casefold() or record.learner_id != int(base_event['learnerId']):
            return JsonResponse({'detail': 'The booking association changed. Reload the Review.'}, status=409)

    record.learner_id = int(base_event["learnerId"])
    record.event_type = clean_text(base_event.get("source"))
    record.sequence = int(base_event.get("sequence") or 1)
    record.target_date = target_date
    record.scheduled_date = scheduled_date
    record.scheduled_time = scheduled_time
    record.duration_minutes = duration_minutes
    record.status = CoachCalendarEvent.STATUS_SCHEDULED

    if review_template_id:
        record.review_template_id = review_template_id
        record.occurrence_number = (
            None if base_event.get("occurrenceSource") == review_domain_instance_rules.OCCURRENCE_SOURCE_MANUAL
            else parse_int(base_event.get("occurrenceNumber"), record.sequence)
        )

    try:
        record = persist_calendar_sync_reservation(record, review_event=base_event,
            **({"coach_reschedule": True, "expected_booking": expected_booking}
               if expected_booking is not None else {}))
    except (ReviewTemplateUnavailableError, ReviewCreationBlocked) as exc:
        return JsonResponse(getattr(exc, "policy", {"detail": str(exc)}), status=409)
    except LearnerCalendarConflict as exc:
        return JsonResponse({"detail": str(exc)}, status=409)
    except CalendarSyncInProgress:
        return coach_error(
            request,
            code="calendar_sync_in_progress",
            message="Calendar event synchronization is already in progress.",
            status=409,
        )

    record, warning, _attempted = synchronize_reserved_calendar_event(record.pk, base_event)
    if not calendar_record_has_launch_url(record):
        warning = warning or TEAMS_SYNC_LINK_MISSING_MESSAGE
        record = save_calendar_sync_warning(record, reason=warning)
    else:
        record.last_graph_sync_error = public_graph_sync_warning(warning)
        record.save()

    updated_event = overlay_calendar_record(base_event, record)
    return JsonResponse({"event": updated_event, "warning": warning})


@coach_access_required
def coach_timetable_book_event(request):
    if request.method != "POST":
        return JsonResponse({"detail": "Method not allowed."}, status=405)

    try:
        payload = parse_json_body(request)
        owner_email = authenticated_coach_email(request)
        owner_id = authenticated_coach_id(request)
        validator = ObjectValidator(payload)
        learner_id = validator.integer("learnerId", required=True, minimum=1)
        # Deliberately narrower than BOOKED_EVENT_TITLES: onboarding reviews
        # are booked by the learner against their case owner, not here.
        session_type = validator.text(
            "sessionType", required=True, lower=True, choices=set(COACH_BOOKABLE_EVENT_TYPES)
        )
        scheduled_date = validator.iso_date("scheduledDate", required=True)
        scheduled_time = validator.clock_time("scheduledTime", required=True)
        duration_minutes = validator.integer(
            "durationMinutes", default=TIMETABLE_DEFAULT_DURATION_MINUTES, minimum=15, maximum=480
        )
        timezone_offset_minutes = validator.integer(
            "timezoneOffsetMinutes", default=0, minimum=-840, maximum=840
        )
        notes = validator.text("notes", max_length=500)
        absence_report_id = validator.integer("absenceReportId", minimum=1) if payload.get("absenceReportId") not in (None, "") else None
        if absence_report_id and session_type != "catch-up":
            validator.error("absenceReportId", "Only catch-up sessions can be linked to a missed lecture.")
        if scheduled_date and scheduled_date < date.today():
            validator.error("scheduledDate", "Choose today or a future date for this session.")
        validator.check()
    except ValidationError as exc:
        return validation_error_response(exc)
    caseload_rows = fetch_caseload_learner_profiles(owner_email)
    learner = next((row for row in caseload_rows if int(getattr(row, "id", 0) or 0) == learner_id), None)
    if not learner:
        return JsonResponse({"detail": "Learner not found in this coach caseload."}, status=404)

    def linked_report(expected_event_key=""):
        if not absence_report_id:
            return None
        report = CoachAbsenceReport.objects.filter(
            pk=absence_report_id,
            owner_coach_id=owner_id,
            learner_profile_id=learner.id,
        ).first()
        if not report:
            raise LearnerCalendarConflict("Missed lecture not found in this coach caseload.")
        if report.status == CoachAbsenceReport.STATUS_DECLINED:
            raise LearnerCalendarConflict("A declined absence report cannot have a catch-up meeting.")
        if report.recovery_method and report.recovery_method != "catch-up":
            raise LearnerCalendarConflict("This missed lecture already has a different recovery plan.")
        if report.catchup_event_key and report.catchup_event_key != expected_event_key:
            raise LearnerCalendarConflict("This missed lecture already has a catch-up meeting.")
        if scheduled_date < report.session_date:
            raise LearnerCalendarConflict("Choose a catch-up on or after the missed lecture date.")
        return report

    try:
        linked_report()
    except LearnerCalendarConflict as exc:
        return JsonResponse({"detail": str(exc)}, status=409)

    owner_name = fetch_owner_name(owner_email, fallback=clean_text(getattr(learner, "coach_name", None)) or "Med Maher")
    learner_name = clean_text(getattr(learner, "username", None)) or "Unknown learner"
    learner_email = clean_text(getattr(learner, "email", None))
    try:
        idempotency_key = calendar_idempotency_key(request)
    except ValueError as exc:
        return validation_error_response(ValidationError({"Idempotency-Key": [str(exc)]}))

    replay = CoachCalendarEvent.objects.filter(
        owner_email=normalize_email(owner_email),
        idempotency_key=idempotency_key,
    ).first()
    if replay:
        if not booking_request_matches_record(
            replay,
            learner_id=learner_id,
            session_type=session_type,
            scheduled_date=scheduled_date,
            scheduled_time=scheduled_time,
            duration_minutes=duration_minutes,
            notes=notes,
        ):
            return JsonResponse(
                {"detail": "Idempotency-Key was already used for a different booking."},
                status=409,
            )
        try:
            replay, warning, _attempted = synchronize_reserved_calendar_event(
                replay.pk, {**build_booked_calendar_event(replay), "_bookingInitiator": "coach"}
            )
        except Exception:
            logger.exception(
                "coach_calendar_booking_replay_failed",
                extra={"event": "coach_calendar_booking_replay_failed", "operation_id": str(replay.operation_id)},
            )
            return coach_error(
                request,
                code="calendar_sync_failed",
                message="The calendar operation could not be completed.",
                status=500,
            )
        if absence_report_id:
            try:
                report = linked_report(replay.event_key)
                if report:
                    from learner_api.session_recovery import record_linked_catchup_for_profile
                    with transaction.atomic():
                        report = CoachAbsenceReport.objects.select_for_update().get(pk=report.pk)
                        if report.catchup_event_key and report.catchup_event_key != replay.event_key:
                            raise LearnerCalendarConflict("This missed lecture already has a catch-up meeting.")
                        if not report.catchup_event_key:
                            report.catchup_event_key = replay.event_key
                            report.recovery_method = "catch-up"
                            report.status = CoachAbsenceReport.STATUS_APPROVED
                            report.save(update_fields=["catchup_event_key", "recovery_method", "status", "updated_at"])
                            record_linked_catchup_for_profile(learner_id, report.attendance_id, replay.event_key)
            except LearnerCalendarConflict as exc:
                return JsonResponse({"detail": str(exc)}, status=409)
        event = build_catchup_calendar_event(replay, owner_name=owner_name, learner=learner)
        return JsonResponse(
            {
                "event": event,
                "warning": warning,
                "operation": {
                    "id": str(replay.operation_id),
                    "syncState": replay.sync_state,
                    "attemptCount": replay.sync_attempt_count,
                    "replayed": True,
                },
            },
            status=200,
        )

    try:
        validate_coach_session_start(session_type, scheduled_date, scheduled_time, duration_minutes)
    except ValueError as exc:
        return validation_error_response(ValidationError({"scheduledTime": [str(exc)]}))

    if coach_learner_personal_calendar_conflicts(
        learner, scheduled_date, scheduled_time, duration_minutes, timezone_offset_minutes
    ):
        return JsonResponse({"detail": "This learner is busy at that time. Choose another time."}, status=409)

    error = coach_session_availability_error(session_type, owner_email, scheduled_date, scheduled_time, duration_minutes)
    if error is not None:
        return error

    try:
        record, created = reserve_coach_calendar_booking(
            owner_email=owner_email,
            owner_name=owner_name,
            learner_id=learner_id,
            learner_name=learner_name,
            learner_email=learner_email,
            session_type=session_type,
            scheduled_date=scheduled_date,
            scheduled_time=scheduled_time,
            duration_minutes=duration_minutes,
            notes=notes,
            idempotency_key=idempotency_key,
        )
        record, warning, attempted = synchronize_reserved_calendar_event(
            record.pk,
            {**build_booked_calendar_event(record), "_bookingInitiator": "coach"},
        )
    except LearnerCalendarConflict as exc:
        return coach_error(
            request,
            code="learner_schedule_conflict",
            message=str(exc),
            status=409,
        )
    except ValueError as exc:
        if "already used" in str(exc):
            return coach_error(
                request,
                code="idempotency_conflict",
                message="Idempotency-Key was already used for a different booking.",
                status=409,
            )
        return validation_error_response(ValidationError({"body": ["The booking could not be validated."]}))
    except Exception:  # noqa: BLE001
        logger.exception(
            "coach_calendar_booking_failed coach_account_id=%s learner_id=%s event_type=%s",
            owner_email,
            learner_id,
            session_type,
        )
        return coach_error(
            request,
            code="calendar_sync_failed",
            message="The calendar operation could not be completed.",
            status=500,
        )

    if absence_report_id:
        try:
            from learner_api.session_recovery import record_linked_catchup_for_profile
            with transaction.atomic():
                # learner_id is the canonical Learner.learners profile pk.
                report = CoachAbsenceReport.objects.select_for_update().filter(
                    pk=absence_report_id,
                    owner_coach_id=owner_id,
                    learner_profile_id=learner.id,
                ).first()
                if not report:
                    raise LearnerCalendarConflict("Missed lecture not found in this coach caseload.")
                if report.status == CoachAbsenceReport.STATUS_DECLINED or report.catchup_event_key:
                    raise LearnerCalendarConflict("This missed lecture is no longer available for a catch-up meeting.")
                if report.recovery_method and report.recovery_method != "catch-up":
                    raise LearnerCalendarConflict("This missed lecture already has a different recovery plan.")
                if scheduled_date < report.session_date:
                    raise LearnerCalendarConflict("Choose a catch-up on or after the missed lecture date.")
                report.catchup_event_key = record.event_key
                report.recovery_method = "catch-up"
                report.status = CoachAbsenceReport.STATUS_APPROVED
                report.save(update_fields=["catchup_event_key", "recovery_method", "status", "updated_at"])
                record_linked_catchup_for_profile(learner_id, report.attendance_id, record.event_key)
        except LearnerCalendarConflict as exc:
            try:
                cancel_reserved_calendar_event(record)
            except Exception:
                logger.exception("coach_catchup_link_rollback_failed event_key=%s", record.event_key)
                return JsonResponse({"detail": f"{exc} The booking was kept; please link or cancel it from the calendar."}, status=409)
            return JsonResponse({"detail": f"{exc} The booking was cancelled."}, status=409)
        except Exception:
            logger.exception("coach_catchup_link_failed event_key=%s report_id=%s", record.event_key, absence_report_id)
            try:
                cancel_reserved_calendar_event(record)
            except Exception:
                logger.exception("coach_catchup_link_rollback_failed event_key=%s", record.event_key)
            return JsonResponse({"detail": "The catch-up could not be linked to the missed lecture. The booking was cancelled."}, status=409)

    event = build_catchup_calendar_event(record, owner_name=owner_name, learner=learner)
    return JsonResponse(
        {
            "event": event,
            "warning": warning,
            "operation": {
                "id": str(record.operation_id),
                "syncState": record.sync_state,
                "attemptCount": record.sync_attempt_count,
                "replayed": not created,
            },
        },
        status=201 if created else 200,
    )


@coach_access_required
def coach_timetable_event_action(request):
    if request.method not in ("POST", "PATCH"):
        return JsonResponse({"detail": "Method not allowed."}, status=405)

    try:
        payload = parse_json_body(request)
        validator = ObjectValidator(payload)
        event_key = validator.text("eventKey", required=True, max_length=255)
        action = validator.text(
            "action", required=True, lower=True, choices={"start", "complete", "sign", "cancel"}
        )
        validator.check()
    except ValidationError as exc:
        return validation_error_response(exc)

    if event_key.startswith("imported-review:"):
        if action != "cancel":
            return coach_error(request, code="BOOKING_CONFLICT", message="Open the migrated review for its meeting actions.", status=409)
        from coach_api.imported_review_cancellation import cancel, ImportedMeetingCancelConflict
        try:
            cancel(authenticated_coach_email(request), event_key)
        except ImportedMeetingCancelConflict as exc:
            return coach_error(request, code="BOOKING_CONFLICT", message=str(exc), status=409)
        updated_event, _ = find_generated_timetable_event(authenticated_coach_email(request), event_key)
        if not updated_event:
            return coach_error(request, code="BOOKING_CONFLICT", message="Meeting cancelled. Reload the Review to see its current state.", status=409)
        return JsonResponse({"event": updated_event, "warning": ""})

    owner_email = authenticated_coach_email(request)

    catchup_record, owner_name = find_catchup_calendar_record(owner_email, event_key)
    if catchup_record:
        warning = ""
        if action == "sign":
            return JsonResponse({"detail": "Only progress reviews can be signed off."}, status=400)
        if action == "start" and not calendar_record_has_launch_url(catchup_record):
            return JsonResponse({"detail": "This event does not have a Teams link yet. Schedule it again first."}, status=409)
        if action == "start" and catchup_record.status != CoachCalendarEvent.STATUS_SCHEDULED:
            return JsonResponse({"detail": "Only a scheduled event can be started."}, status=409)
        if action == "start" and catchup_record.scheduled_date and catchup_record.scheduled_date > date.today():
            return JsonResponse({"detail": "Join Meeting becomes available on the scheduled day."}, status=409)
        if action == "complete" and catchup_record.status != CoachCalendarEvent.STATUS_IN_PROGRESS:
            return JsonResponse({"detail": "Start the event before completing it."}, status=409)
        if action == "start":
            catchup_record.status = CoachCalendarEvent.STATUS_IN_PROGRESS
        elif action == "complete":
            catchup_record.status = CoachCalendarEvent.STATUS_COMPLETED
        elif action == "cancel":
            try:
                catchup_record, warning = cancel_reserved_calendar_event(catchup_record)
            except LearnerCalendarConflict as exc:
                return JsonResponse({"detail": str(exc)}, status=409)

        catchup_record.last_graph_sync_error = public_graph_sync_warning(warning)
        catchup_record.save()
        if action == "complete":
            from learner_api.session_recovery import refresh_catchup_attendance
            try:
                refresh_catchup_attendance(event_key)
            except Exception:
                logger.exception("Catch-up saved but lecture register update needs retry")
                warning = "Catch-up completed. The lecture attendance register still needs synchronization."

        learner = fetch_owner_active_learner_profiles(owner_email)
        learner_map = build_learner_profile_map(learner)
        updated_event = build_catchup_calendar_event(
            catchup_record,
            owner_name=owner_name,
            learner=learner_map.get(catchup_record.learner_id),
        )
        return JsonResponse({"event": updated_event, "warning": warning})

    base_event, owner_name = find_generated_timetable_event(owner_email, event_key)
    if not base_event:
        return JsonResponse({"detail": "Calendar event not found for this coach."}, status=404)
    if (
        base_event.get("reviewSource") == "aptem"
        and base_event.get("status") == CoachCalendarEvent.STATUS_COMPLETED
    ):
        return JsonResponse({"detail": "This historical imported review is read-only."}, status=409)

    record = CoachCalendarEvent.objects.filter(owner_email__iexact=owner_email, event_key=event_key).first()
    if not record:
        return JsonResponse({"detail": "This event has not been scheduled yet."}, status=400)
    from coach_api.reconciliation_links import for_calendar
    reconciliation = for_calendar(record)
    if reconciliation:
        return JsonResponse({"detail": "Use the reconciled imported Review form for lifecycle actions.",
                             "code": "REVIEW_RECONCILED", "instanceId": reconciliation.overlay.event_key}, status=409)
    if calendar_record_needs_schedule_repair(record):
        save_calendar_sync_warning(
            record,
            reason=clean_text(record.last_graph_sync_error),
        )
        return JsonResponse({"detail": "This event does not have a Teams link. Retry calendar synchronization before continuing."}, status=409)

    warning = ""
    review_responses = None
    completion_source = base_event.get("source")
    response_ids = (
        PROGRESS_REVIEW_RESPONSE_IDS
        if completion_source == "progress-review"
        else MONTHLY_COACHING_RESPONSE_IDS
        if completion_source == "mcr"
        else None
    )
    required_response_ids = (
        PROGRESS_REVIEW_REQUIRED_RESPONSE_IDS
        if completion_source == "progress-review"
        else MONTHLY_COACHING_REQUIRED_RESPONSE_IDS
        if completion_source == "mcr"
        else response_ids
    )
    # A row linked to a Curriculum-driven review_instances row must not be
    # completed/signed through this legacy hard-coded payload -- that engine
    # is the canonical one for it (see the "complete"/"sign" branches below).
    # Skipping the legacy validation here, rather than running it and then
    # discarding the result, avoids maintaining two competing definitions of
    # "valid answers" for the same review.
    if action == "complete" and response_ids and not record.review_instance_id:
        submitted_responses = payload.get("reviewResponses")
        if not isinstance(submitted_responses, dict):
            return validation_error_response(ValidationError({
                "reviewResponses": ["Responses are required as a JSON object before completing the session."]
            }))
        invalid_response_text = {
            f"reviewResponses.{key}": ["Must be a string of at most 4000 characters."]
            for key, value in submitted_responses.items()
            if key in response_ids and (not isinstance(value, str) or len(value.strip()) > 4000)
        }
        if invalid_response_text:
            return validation_error_response(ValidationError(invalid_response_text))
        review_responses = {
            key: clean_text(submitted_responses.get(key))
            for key in response_ids
        }
        missing = sorted(
            key
            for key in (required_response_ids or set())
            if not review_responses.get(key)
        )
        if missing:
            return validation_error_response(ValidationError({
                f"reviewResponses.{key}": ["This response is required."] for key in missing
            }))
        if completion_source == "progress-review":
            invalid_ratings = sorted(
                key
                for key in PROGRESS_REVIEW_RATING_RESPONSE_IDS
                if not review_responses.get(key, "").isdigit()
                or not 1 <= int(review_responses[key]) <= 10
            )
            if invalid_ratings:
                return validation_error_response(ValidationError({
                    f"reviewResponses.{key}": ["Must be a whole number between 1 and 10."]
                    for key in invalid_ratings
                }))
            invalid_yes_no = sorted(
                key
                for key in PROGRESS_REVIEW_YES_NO_RESPONSE_IDS
                if review_responses.get(key) not in {"Yes", "No"}
            )
            if invalid_yes_no:
                return validation_error_response(ValidationError({
                    f"reviewResponses.{key}": ["Must be Yes or No."] for key in invalid_yes_no
                }))
            if review_responses.get("key_theme") not in PROGRESS_REVIEW_KEY_THEMES:
                return validation_error_response(ValidationError({
                    "reviewResponses.key_theme": ["Select a valid key theme."]
                }))
            conditional_requirements = {
                ("other_progress_issues", "Yes"): "other_progress_issues_detail",
                ("safeguarding_concerns", "Yes"): "safeguarding_concerns_detail",
                ("key_theme", "Other"): "key_theme_other",
                ("additional_learning_support", "Yes"): "additional_learning_support_detail",
                ("health_adjustments", "Yes"): "health_adjustments_detail",
                ("other_support_circumstances", "Yes"): "other_support_detail",
                ("previous_targets_achieved", "No"): "previous_targets_detail",
            }
            missing_conditional = sorted(
                detail_id
                for (answer_id, trigger_value), detail_id in conditional_requirements.items()
                if review_responses.get(answer_id) == trigger_value
                and not review_responses.get(detail_id)
            )
            if missing_conditional:
                return validation_error_response(ValidationError({
                    f"reviewResponses.{key}": ["This follow-up detail is required."]
                    for key in missing_conditional
                }))
        if completion_source == "mcr":
            invalid_yes_no = sorted(
                key
                for key in MONTHLY_COACHING_YES_NO_RESPONSE_IDS
                if review_responses.get(key) not in {"Yes", "No"}
            )
            if invalid_yes_no:
                return validation_error_response(ValidationError({
                    f"reviewResponses.{key}": ["Must be Yes or No."] for key in invalid_yes_no
                }))
            valid_agreement_values = {"Agree", "Neutral", "Disagree", "Not discussed"}
            invalid_agreements = sorted(
                key
                for key in MONTHLY_COACHING_AGREEMENT_RESPONSE_IDS
                if review_responses.get(key) not in valid_agreement_values
            )
            if invalid_agreements:
                return validation_error_response(ValidationError({
                    f"reviewResponses.{key}": ["Select a valid agreement response."]
                    for key in invalid_agreements
                }))
            if review_responses.get("mcm_previous_meeting") not in {
                "Previous Monthly Coaching Meeting",
                "No previous meeting",
            }:
                return validation_error_response(ValidationError({
                    "reviewResponses.mcm_previous_meeting": ["Select a valid previous meeting."]
                }))
            try:
                date.fromisoformat(review_responses.get("mcm_next_meeting_date", ""))
            except ValueError:
                return validation_error_response(ValidationError({
                    "reviewResponses.mcm_next_meeting_date": ["Enter a valid date in YYYY-MM-DD format."]
                }))
        outcome_key = "rag_status" if completion_source == "progress-review" else "mcm_outcome"
        if review_responses[outcome_key].lower() not in {"green", "amber", "red"}:
            return validation_error_response(ValidationError({
                f"reviewResponses.{outcome_key}": ["Must be Green, Amber or Red."]
            }))

    if action == "start" and not calendar_record_has_launch_url(record):
        return JsonResponse({"detail": "This event does not have a Teams link yet. Schedule it again first."}, status=409)
    if action == "start" and record.status != CoachCalendarEvent.STATUS_SCHEDULED:
        return JsonResponse({"detail": "Only a scheduled event can be started."}, status=409)
    if action == "start" and record.scheduled_date and record.scheduled_date > date.today():
        return JsonResponse({"detail": "Join Meeting becomes available on the scheduled day."}, status=409)
    if action == "complete" and record.status != CoachCalendarEvent.STATUS_IN_PROGRESS:
        return JsonResponse({"detail": "Start the review before completing it."}, status=409)
    if action == "sign":
        if completion_source != "progress-review":
            return JsonResponse({"detail": "Only progress reviews require a manager signature."}, status=400)
        if record.status != CoachCalendarEvent.STATUS_AWAITING_SIGNATURE:
            return JsonResponse({"detail": "This progress review is not awaiting a manager signature."}, status=409)
    if action == "start" and not record.review_instance_id:
        record.status = CoachCalendarEvent.STATUS_IN_PROGRESS
    elif action == "start":
        # Linked row: opening Teams is not evidence that anybody attended.
        # Confirmed attendance or the Review Instance manual override owns the
        # scheduled -> in-progress transition.
        pass
    elif action == "complete" and record.review_instance_id:
        # Linked row: the Curriculum-driven review_instances engine is the
        # only writable source for this review's answers/status now (see the
        # skipped legacy validation above). Delegate to the exact same domain
        # function the canonical /coach/reviews/<id>/complete endpoint calls,
        # rather than re-deriving "complete" from the legacy reviewResponses
        # shape -- there is no safe translation from the hard-coded MCM/PR
        # field ids to this review's own Curriculum-defined fields, and the
        # instance's answers are already the canonical saved state (entered
        # via "Open form" / ReviewInstanceModal, not this payload).
        instance_row = review_infrastructure_instance_rows.get_review_instance(record.review_instance_id)
        if not instance_row:
            return JsonResponse({"detail": "This review's canonical record could not be found."}, status=404)
        ok, errors = review_application_instance_lifecycle.complete_review_instance(instance_row, actor=owner_email)
        if not ok:
            detail = (errors or {}).get(
                "status",
                ["This review cannot be completed yet. Open its form to finish any unanswered required questions."],
            )[0]
            return JsonResponse({"detail": detail, "errors": errors}, status=400)
        instance_row = review_infrastructure_instance_rows.get_review_instance(instance_row["id"])
        _sync_calendar_record_to_review_instance_status(instance_row)
        record.refresh_from_db()
    elif action == "complete":
        record.status = (
            CoachCalendarEvent.STATUS_AWAITING_SIGNATURE
            if completion_source == "progress-review"
            else CoachCalendarEvent.STATUS_COMPLETED
        )
        if review_responses is not None:
            record.review_responses = review_responses
            record.review_completed_at = timezone.now()
    elif action == "sign" and record.review_instance_id:
        # Linked row: record the signature only against the canonical
        # review_instances engine, which flips the instance to Completed once
        # every signature its Curriculum template requires is present AND
        # projects that onto this calendar row inside the same transaction
        # (see _mirror_linked_calendar_after_signature). No second status write
        # here -- one canonical transition, one mirror. The legacy
        # manager_signed_at/by columns are left untouched so they never
        # disagree with review_instance_signatures for a linked row.
        instance_row = review_infrastructure_instance_rows.get_review_instance(record.review_instance_id)
        if not instance_row:
            return JsonResponse({"detail": "This review's canonical record could not be found."}, status=404)
        try:
            review_application_instance_signatures.record_review_instance_signature(
                instance_row, "advisor",
                signed_by=owner_email, signed_name=clean_text(payload.get("managerName")) or "Line Manager",
                signature="signed", actor=owner_email,
            )
        except ValueError as exc:
            return JsonResponse({"detail": str(exc)}, status=400)
        record.refresh_from_db()
    elif action == "sign":
        record.status = CoachCalendarEvent.STATUS_COMPLETED
        record.manager_signed_at = timezone.now()
        record.manager_signed_by = clean_text(payload.get("managerName")) or "Line Manager"
    elif action == "cancel":
        try:
            record, warning = cancel_reserved_calendar_event(record)
        except LearnerCalendarConflict as exc:
            return JsonResponse({"detail": str(exc)}, status=409)

    record.last_graph_sync_error = public_graph_sync_warning(warning)
    record.save()
    updated_event = overlay_calendar_record(base_event, record)
    return JsonResponse({"event": updated_event, "warning": warning})
