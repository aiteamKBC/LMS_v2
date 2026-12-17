"""Absence report HTTP endpoint."""

from coach_api.absence.application.reports import count_previous_absences_from_detail_rows
from coach_api.absence.application.reports import fetch_absence_report_attendance_data
from coach_api.absence.application.reports import route_absence_report_evidence
from coach_api.absence.application.serializers import serialize_absence_report
from coach_api.auth import authenticated_coach_email
from coach_api.auth import authenticated_coach_id
from coach_api.auth import coach_access_required
from coach_api.caseload.infrastructure.profiles import build_learner_profile_map
from coach_api.caseload.infrastructure.profiles import fetch_owner_active_learner_profiles
from coach_api.caseload.infrastructure.profiles import fetch_owner_name
from coach_api.errors import coach_error
from coach_api.models import CoachAbsenceReport
from coach_api.shared.api.requests import parse_json_body
from coach_api.shared.domain.values import normalize_email
from coach_api.shared.infrastructure.log import logger
from coach_api.validation import ObjectValidator
from coach_api.validation import ValidationError
from coach_api.validation import validation_error_response
from django.http import JsonResponse
from learner_api.evidence_storage import move_blob
from learner_api.models import LearnerProfile


@coach_access_required
def coach_absence_reports(request):
    owner_email = authenticated_coach_email(request)
    owner_id = authenticated_coach_id(request)
    active_rows = fetch_owner_active_learner_profiles(owner_email)
    active_ids = {int(row.id) for row in active_rows}
    active_map = build_learner_profile_map(active_rows)

    if request.method == "PATCH":
        try:
            payload = parse_json_body(request)
            validator = ObjectValidator(payload)
            report_id = validator.integer("id", required=True, minimum=1)
            status = validator.text(
                "status",
                required=True,
                lower=True,
                choices={CoachAbsenceReport.STATUS_APPROVED, CoachAbsenceReport.STATUS_DECLINED},
            )
            coach_note = validator.text("coachNote", max_length=500)
            validator.check()
        except ValidationError as exc:
            return validation_error_response(exc)
        report = CoachAbsenceReport.objects.filter(
            id=report_id,
            owner_coach_id=owner_id,
            learner_profile_id__in=active_ids,
        ).first()
        if not report:
            return JsonResponse({"detail": "Absence report not found."}, status=404)
        moved_blob = None
        try:
            moved_blob = route_absence_report_evidence(report, status)
        except RuntimeError as exc:
            logger.exception("coach_absence_evidence_route_failed coach_account_id=%s report_id=%s", owner_email, report_id)
            if str(exc) == "Evidence storage is not configured.":
                return coach_error(
                    request,
                    code="storage_unavailable",
                    message="Evidence storage is not configured.",
                    status=503,
                )
            return coach_error(
                request,
                code="storage_unavailable",
                message="Could not move the evidence file in storage.",
                status=502,
            )
        except Exception:
            logger.exception("coach_absence_evidence_route_failed coach_account_id=%s report_id=%s", owner_email, report_id)
            return coach_error(
                request,
                code="storage_unavailable",
                message="Could not move the evidence file in storage.",
                status=502,
            )
        report.status = status
        report.coach_note = coach_note
        update_fields = ["status", "coach_note", "updated_at"]
        if moved_blob:
            update_fields.append("evidence_image_url")
        try:
            report.save(update_fields=update_fields)
        except Exception:
            if moved_blob:
                source_container, current_container, blob_name = moved_blob
                try:
                    move_blob(current_container, source_container, blob_name)
                except Exception:
                    pass
            logger.exception("coach_absence_decision_save_failed coach_account_id=%s report_id=%s", owner_email, report_id)
            return coach_error(
                request,
                code="database_unavailable",
                message="Could not save the absence report decision.",
                status=502,
            )
        recovery_warning = ''
        if status == CoachAbsenceReport.STATUS_APPROVED and report.catchup_event_key:
            try:
                from learner_api.session_recovery import refresh_catchup_attendance
                refresh_catchup_attendance(report.catchup_event_key)
            except Exception:
                recovery_warning = 'Decision saved. Attendance register update needs retry.'
                logger.warning('Catch-up register refresh needs retry for report %s', report.pk)
        report_profiles = list(
            LearnerProfile.objects.filter(id=report.learner_profile_id)
            .select_related("programme_record", "cohort_record", "group_record")
            .only(
                "id", "email", "enrolment_id", "programme_id", "cohort_id", "group_id",
                "lifecycle_status", "learner_type", "programme_record__name",
                "cohort_record__cohort_name", "group_record__group_name",
            )
        )
        active_map.update(build_learner_profile_map(report_profiles))
        attendance_data = fetch_absence_report_attendance_data(report_profiles, [report])
        attendance_rate = attendance_data["by_id"].get(report.learner_profile_id)
        if attendance_rate is None:
            attendance_rate = attendance_data["by_email"].get(normalize_email(report.learner_email))
        history = attendance_data["history_by_id"].get(report.learner_profile_id)
        previous_absences = (
            count_previous_absences_from_detail_rows(history, report.session_date)
            if history is not None
            else None
        )
        return JsonResponse({"item": serialize_absence_report(report, active_map.get(report.learner_profile_id), attendance_rate, previous_absences), "warning": recovery_warning})

    if request.method != "GET":
        return JsonResponse({"detail": "Method not allowed."}, status=405)

    records = list(CoachAbsenceReport.objects.filter(
        owner_coach_id=owner_id,
        learner_profile_id__in=active_ids,
    ).order_by("-session_date", "learner_name"))
    report_profile_ids = {report.learner_profile_id for report in records}
    report_profiles = list(
        LearnerProfile.objects.filter(id__in=report_profile_ids & active_ids)
        .select_related("programme_record", "cohort_record", "group_record")
        .only(
            "id", "email", "enrolment_id", "programme_id", "cohort_id", "group_id",
            "lifecycle_status", "learner_type", "programme_record__name",
            "cohort_record__cohort_name", "group_record__group_name",
        )
    )
    active_map.update(build_learner_profile_map(report_profiles))
    attendance_data = fetch_absence_report_attendance_data(report_profiles, records)
    from learner_api.alternative_recovery import alternative_target_details_bulk
    alternative_sessions = alternative_target_details_bulk({
        report.catchup_event_key for report in records
        if report.recovery_method == "alternative" and report.catchup_event_key
    })
    items = [
        serialize_absence_report(
            report,
            active_map.get(report.learner_profile_id),
            attendance_data["by_id"].get(report.learner_profile_id)
            if attendance_data["by_id"].get(report.learner_profile_id) is not None
            else attendance_data["by_email"].get(normalize_email(report.learner_email)),
            (
                count_previous_absences_from_detail_rows(
                    attendance_data["history_by_id"][report.learner_profile_id],
                    report.session_date,
                )
                if report.learner_profile_id in attendance_data["history_by_id"]
                else None
            ),
            alternative_sessions.get(report.catchup_event_key),
        )
        for report in records
    ]
    return JsonResponse({
        "owner": {"name": fetch_owner_name(owner_email), "email": owner_email},
        "summary": {
            "total": len(items),
            "pending": sum(1 for item in items if item["status"] == CoachAbsenceReport.STATUS_PENDING),
            "approved": sum(1 for item in items if item["status"] == CoachAbsenceReport.STATUS_APPROVED),
            "declined": sum(1 for item in items if item["status"] == CoachAbsenceReport.STATUS_DECLINED),
        },
        "items": items,
    })
