"""Attendance HTTP endpoints."""

from coach_api.attendance.application.learners import apply_curriculum_attendance_placements
from coach_api.attendance.application.learners import serialize_attendance_source_learner
from coach_api.attendance.application.learners import should_include_in_attendance_page
from coach_api.attendance.domain.metrics import build_attendance_detail_summary_payload
from coach_api.attendance.domain.metrics import serialize_attendance_learner
from coach_api.attendance.domain.metrics import should_include_in_attendance_metrics
from coach_api.auth import authenticated_coach_email
from coach_api.auth import coach_access_required
from coach_api.auth import is_coach_view_as
from coach_api.caseload.application.metrics import apply_audit_hour_totals
from coach_api.caseload.application.metrics import apply_canonical_learner_metrics
from coach_api.caseload.application.metrics import caseload_audit_hour_totals
from coach_api.caseload.application.metrics import caseload_canonical_metrics
from coach_api.caseload.domain.learner_rows import apply_evidenced_ksb_count
from coach_api.caseload.infrastructure.profiles import attach_caseload_source_rows
from coach_api.caseload.infrastructure.profiles import fetch_attendance_caseload_rows
from coach_api.caseload.infrastructure.profiles import fetch_source_schedule_rows
from coach_api.caseload.infrastructure.profiles import resolve_caseload_source_row
from coach_api.directory.infrastructure.staff import coach_staff_display_name
from coach_api.errors import coach_error
from coach_api.models import CoachAttendanceSourceAdjustment
from coach_api.models import CoachCalendarEvent
from coach_api.models import CoachManualAttendance
from coach_api.shared.domain.dates import format_date_value
from coach_api.shared.domain.values import clean_text
from coach_api.shared.domain.values import normalize_email
from coach_api.shared.domain.values import percentage
from coach_api.shared.domain.values import to_int
from coach_api.shared.infrastructure.log import logger
from coach_api.shared.infrastructure.perf import _coach_perf
from coach_api.timetable.domain.events import CATCH_UP_EVENT_TYPE
from coach_api.validation import ValidationError
from coach_api.validation import parse_json_object
from coach_api.validation import validation_error_response
from datetime import date
from django.http import JsonResponse
from django.views.decorators.http import require_GET
from django.views.decorators.http import require_http_methods
from time import perf_counter


def serialize_manual_attendance(row: CoachManualAttendance) -> dict:
    return {
        "learnerId": str(row.learner_id),
        "sessionId": f"manual-{row.id}",
        "manualId": str(row.id),
        "sessionTitle": row.session_title,
        "sessionType": row.module_name,
        "sessionDate": row.session_date.isoformat(),
        "sessionDateLabel": format_date_value(row.session_date),
        "status": row.status,
        "source": "coach-manual",
    }


def _manual_attendance_learner(owner_email: str, learner_id: str):
    rows = fetch_attendance_caseload_rows(owner_email, learner_id=learner_id)
    attach_caseload_source_rows(rows)
    if not rows:
        return None, None
    row = rows[0]
    return row, serialize_attendance_source_learner(row)


@coach_access_required
@require_http_methods(["POST", "PATCH", "DELETE"])
def coach_manual_attendance(request, record_id=None):
    owner_email = authenticated_coach_email(request)
    if is_coach_view_as(request):
        return JsonResponse({"detail": "Manual attendance changes are unavailable in read-only view-as mode."}, status=403)

    record = None
    if record_id is not None:
        record = CoachManualAttendance.objects.filter(id=record_id, owner_email__iexact=owner_email).first()
        if record is None:
            return JsonResponse({"detail": "Manual attendance record not found."}, status=404)
        if request.method == "DELETE":
            record.delete()
            return JsonResponse({}, status=204)

    try:
        payload = parse_json_object(request)
    except ValidationError as exc:
        return validation_error_response(exc)

    learner_id = clean_text(payload.get("learnerId")) if record is None else str(record.learner_profile_id)
    if not learner_id.isdigit():
        return JsonResponse({"detail": "Learner id must be a valid number."}, status=400)
    profile, learner = _manual_attendance_learner(owner_email, learner_id)
    if profile is None or learner is None:
        return JsonResponse({"detail": "Learner not found in this coach caseload."}, status=404)

    try:
        session_date = date.fromisoformat(clean_text(payload.get("date")))
    except (TypeError, ValueError):
        return JsonResponse({"detail": "Date must be a valid ISO date."}, status=400)
    module_name = clean_text(payload.get("module"))
    session_title = clean_text(payload.get("sessionTitle"))
    status = clean_text(payload.get("status")).lower()
    errors = {}
    if not module_name:
        errors["module"] = ["Module is required."]
    if not session_title:
        errors["sessionTitle"] = ["Lecture / Session is required."]
    if status not in {"present", "absent"}:
        errors["status"] = ["Status must be present or absent."]
    if errors:
        return JsonResponse({"detail": "Please correct the highlighted fields.", "errors": errors}, status=400)

    values = {
        "session_date": session_date,
        "module_name": module_name,
        "session_title": session_title,
        "status": status,
    }
    if record is None:
        # Identical retries reuse a record; ambiguous entries remain separate.
        existing = CoachManualAttendance.objects.filter(
            learner_profile_id=int(learner["id"]), **values).order_by("id").first()
        if existing is not None:
            return JsonResponse(serialize_manual_attendance(existing), status=200)
        record = CoachManualAttendance.objects.create(
            owner_email=owner_email,
            owner_coach_id=profile.coach_id,
            learner_profile_id=int(learner["id"]),
            learner_name=learner["name"],
            learner_email=learner.get("email") or "",
            created_by=owner_email,
            **values,
        )
        status_code = 201
    else:
        for field, value in values.items():
            setattr(record, field, value)
        record.save(update_fields=[*values.keys(), "updated_at"])
        status_code = 200
    return JsonResponse(serialize_manual_attendance(record), status=status_code)


@coach_access_required
@require_http_methods(["PATCH", "DELETE"])
def coach_source_attendance(request):
    owner_email = authenticated_coach_email(request)
    if is_coach_view_as(request):
        return JsonResponse({"detail": "Attendance changes are unavailable in read-only view-as mode."}, status=403)
    try:
        payload = parse_json_object(request)
    except ValidationError as exc:
        return validation_error_response(exc)

    learner_id = clean_text(payload.get("learnerId"))
    source_name = clean_text(payload.get("source"))
    source_id = clean_text(payload.get("sourceId"))
    if not learner_id.isdigit() or source_name not in {"microsoft-teams", "kbc-attendance"} or not source_id:
        return JsonResponse({"detail": "A valid learner and attendance source are required."}, status=400)
    profile, learner = _manual_attendance_learner(owner_email, learner_id)
    if profile is None or learner is None:
        return JsonResponse({"detail": "Learner not found in this coach caseload."}, status=404)

    from learner_api.attendance_lectures import lecture_register
    enrolment_source = getattr(profile, '_caseload_source', None)
    if enrolment_source is None:
        return JsonResponse({"detail": "Learner attendance source is unavailable."}, status=404)
    register = lecture_register(enrolment_source, learner_profile_id=profile.id, apply_adjustments=False)
    if not any(row.get('source') == source_name and str(row.get('session_id')) == source_id for row in register):
        return JsonResponse({"detail": "Attendance source does not belong to this learner register."}, status=404)

    lookup = {
        "owner_coach_id": profile.coach_id,
        "learner_profile_id": int(learner_id),
        "source": source_name,
        "source_id": source_id,
    }
    if request.method == "DELETE":
        CoachAttendanceSourceAdjustment.objects.update_or_create(
            **lookup,
            defaults={"owner_email": owner_email, "updated_by": owner_email, "is_deleted": True},
        )
        return JsonResponse({}, status=204)

    try:
        session_date = date.fromisoformat(clean_text(payload.get("date")))
    except (TypeError, ValueError):
        return JsonResponse({"detail": "Date must be a valid ISO date."}, status=400)
    module_name = clean_text(payload.get("module"))
    session_title = clean_text(payload.get("sessionTitle"))
    status = clean_text(payload.get("status")).lower()
    if not module_name or not session_title or status not in {"present", "absent"}:
        return JsonResponse({"detail": "Date, module, session and a valid status are required."}, status=400)
    CoachAttendanceSourceAdjustment.objects.update_or_create(
        **lookup,
        defaults={
            "owner_email": owner_email,
            "session_date": session_date,
            "module_name": module_name,
            "session_title": session_title,
            "status": status,
            "is_deleted": False,
            "updated_by": owner_email,
        },
    )
    return JsonResponse({"ok": True})


@coach_access_required
@require_GET
def coach_attendance_details(request):
    from coach_api.attendance_detail import detail_records
    from coach_api.attendance_projection import AttendancePaginationError, pagination_params

    owner_email = authenticated_coach_email(request)
    learner_id = clean_text(request.GET.get("learner_id"))
    learner_email = normalize_email(request.GET.get("learner_email"))
    try:
        pagination_params(request.GET)
    except AttendancePaginationError as error:
        return JsonResponse({"detail": str(error)}, status=400)

    try:
        rows = fetch_attendance_caseload_rows(owner_email, learner_id=learner_id or None, include_plan=False)
        profile = next((row for row in rows if
            (learner_id and str(row.id) == learner_id) or
            (learner_email and normalize_email(row.email) == learner_email)), None)
        if profile is None:
            return JsonResponse({"detail": "Learner not found in this coach caseload."}, status=404)
        commercial, enrolment = fetch_source_schedule_rows([profile], fields=(
            'id', 'username', 'email', 'aptem_id', 'employer_id', 'learner_type',
            'learner_start_date', 'learner_end_date'))
        source = resolve_caseload_source_row(profile, commercial_rows=commercial, enrolment_rows=enrolment)
        if source is None:
            return JsonResponse({"detail": "Learner attendance source is unavailable."}, status=404)
        detail = detail_records(source, profile.id, request.GET)
        learner = {
            "id": str(profile.id), "name": clean_text(profile.username) or "Unknown learner",
            "email": clean_text(profile.email) or None,
            "programme": clean_text(profile.programme) or "--",
            "cohort": clean_text(profile.cohort) or "--",
            "group": clean_text(profile.group_name) or "--",
        }
        # Verified PDF-report fields; omit absent dates instead of extra nulls.
        for field, key in (("learner_start_date", "learnerStartDate"), ("learner_end_date", "learnerEndDate")):
            if value := clean_text(getattr(source, field, None)):
                learner[key] = value
        return JsonResponse({"learner": learner,
            "coach": {"name": clean_text(profile.coach_name) or "Coach", "email": owner_email},
            "tutor": None, **detail})
    except Exception:
        logger.exception("coach_attendance_details_failed coach_account_id=%s learner_id=%s", owner_email, learner_id)
        return coach_error(request, code="database_unavailable",
            message="Unable to load learner attendance details.", status=503)


@coach_access_required
@require_GET
def coach_attendance(request):
    endpoint_started = perf_counter()
    owner_email = authenticated_coach_email(request)

    try:
        # Current-week/target labels come from the canonical Learner source
        # attached immediately below; the full normalized plan graph is not an
        # attendance input and can exceed the statement timeout for this page.
        caseload_rows = fetch_attendance_caseload_rows(owner_email, include_plan=False)
        attach_caseload_source_rows(caseload_rows)
        attendance_audit_totals = caseload_audit_hour_totals(caseload_rows)
        attendance_canonical_metrics = caseload_canonical_metrics(caseload_rows)
        caseload_learners = []
        for row in caseload_rows:
            metrics = attendance_canonical_metrics.get(int(row.id))
            learner = apply_audit_hour_totals(
                serialize_attendance_source_learner(row),
                attendance_audit_totals.get(int(row.id)),
            )
            if metrics is not None and "_ksb_evidence_sources" in metrics:
                evidenced_codes = {
                    clean_text(code).upper()
                    for source in metrics.get("_ksb_evidence_sources") or []
                    for code in source.get("codes") or []
                    if clean_text(code)
                }
                apply_evidenced_ksb_count(learner, len(evidenced_codes))
            apply_canonical_learner_metrics(learner, metrics)
            if should_include_in_attendance_page(learner):
                caseload_learners.append(learner)
        apply_curriculum_attendance_placements(caseload_learners, caseload_rows)
        active_learners = [
            learner for learner in caseload_learners if should_include_in_attendance_metrics(learner)
        ]
        from coach_api.attendance_group import group_contracts
        attendance_contracts = group_contracts(caseload_rows)
        canonical_by_profile = {}
        canonical_history = []
        attendance_records = []
        for profile in caseload_rows:
            contract = attendance_contracts.get(str(profile.id))
            if contract is None:
                continue
            canonical_by_profile[int(profile.id)] = contract['summary']
            attendance_records.extend(contract['recentAttendance'])
            canonical_history.extend(contract['history'])
        catchup_records = list(
            CoachCalendarEvent.objects.filter(
                owner_email__iexact=owner_email,
                event_type__iexact=CATCH_UP_EVENT_TYPE,
            )
        )
        catchups_by_learner_id: dict[int, int] = {}
        for record in catchup_records:
            if record.status != CoachCalendarEvent.STATUS_COMPLETED:
                continue
            catchups_by_learner_id[record.learner_id] = catchups_by_learner_id.get(record.learner_id, 0) + 1

        attendance_learners = []
        for learner in caseload_learners:
            profile_id = int(learner["id"])
            metrics = canonical_by_profile.get(profile_id)
            attendance_learners.append(
                serialize_attendance_learner(
                    learner,
                    metrics,
                    catchups_by_learner_id.get(profile_id, 0),
                )
            )
    except Exception:
        logger.exception("coach_attendance_load_failed coach_account_id=%s", owner_email)
        return coach_error(
            request,
            code="database_unavailable",
            message="Unable to load coach attendance data.",
            status=503,
        )

    metric_learners = [
        learner
        for learner in attendance_learners
        if learner["includedInAttendanceMetrics"]
    ]
    learners_with_attendance = [learner for learner in metric_learners if learner["hasAttendance"]]
    total_sessions = sum(learner["sessions"] or 0 for learner in learners_with_attendance)
    total_present = sum(learner["present"] or 0 for learner in learners_with_attendance)
    total_absent = sum(learner["absent"] or 0 for learner in learners_with_attendance)
    total_recorded_sessions = total_present + total_absent
    pending_catchups = [
        record
        for record in catchup_records
        if record.status not in {CoachCalendarEvent.STATUS_COMPLETED, CoachCalendarEvent.STATUS_CANCELLED}
    ]
    scheduled_catchups = [
        record
        for record in catchup_records
        if record.status in {CoachCalendarEvent.STATUS_SCHEDULED, CoachCalendarEvent.STATUS_IN_PROGRESS}
    ]
    today = date.today()
    overdue_catchups = [
        record
        for record in pending_catchups
        if (record.scheduled_date or record.target_date) < today
    ]
    stored_catchups = sum(learner["catchup"] or 0 for learner in metric_learners)
    absence_reasons: dict[str, int] = {}
    for learner in metric_learners:
        for reason, count in (learner.get("absenceReasons") or {}).items():
            absence_reasons[reason] = absence_reasons.get(reason, 0) + to_int(count)

    summary = {
        "totalLearners": len(attendance_learners),
        "activeLearners": len(metric_learners),
        "onBreakLearners": sum(1 for learner in attendance_learners if learner["isOnBreak"]),
        "learnersWithAttendance": len(learners_with_attendance),
        "cohortCount": len({learner["cohort"] for learner in attendance_learners if learner["cohort"]}),
        "averageAttendance": percentage(total_present, total_recorded_sessions) if total_recorded_sessions else None,
        "totalSessions": total_sessions,
        "totalPresent": total_present,
        "totalAbsent": total_absent,
        "onTrack": sum(1 for learner in learners_with_attendance if learner["risk"] == "green"),
        "needsAttention": sum(1 for learner in learners_with_attendance if learner["risk"] == "amber"),
        "atRisk": sum(1 for learner in learners_with_attendance if learner["risk"] == "red"),
        "unknown": len(metric_learners) - len(learners_with_attendance),
        "catchupsPending": max(len(pending_catchups), stored_catchups),
        "scheduledCatchups": len(scheduled_catchups),
        "overdueCatchups": len(overdue_catchups),
        "absenceReasons": absence_reasons,
    }

    owner_name = (
        caseload_learners[0]["coachName"]
        if caseload_learners
        else coach_staff_display_name(owner_email) or "Coach"
    )
    active_ids = {str(learner['id']) for learner in active_learners}
    trend_rows = [
        {'learner_id': row['learnerId'], 'session_id': row['sessionId'],
         'session_date': row['sessionDate'], 'attendance_status': row['status']}
        for row in canonical_history if row['counted'] and row['learnerId'] in active_ids
    ]
    active_trends = build_attendance_detail_summary_payload(trend_rows)['trends']
    _coach_perf("attendance", "total", endpoint_started, learner_count=len(caseload_learners))
    return JsonResponse(
        {
            "owner": {"name": owner_name, "email": owner_email},
            "summary": summary,
            "learners": attendance_learners,
            "attendanceRecords": attendance_records,
            "trends": active_trends,
        }
    )
