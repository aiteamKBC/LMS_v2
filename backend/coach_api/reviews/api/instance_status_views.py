"""Review instance HTTP endpoints that change status: complete, mark in progress by hand and reopen."""
from coach_api.auth import (
    attributed_write_view,
    authenticated_coach_email,
    coach_access_required,
    is_coach_view_as,
)
from coach_api.calendar_booking.application.reservations import _owned_migrated_overlay
from coach_api.models import ImportedReviewInstance
from coach_api.reviews.application.definitions import (
    _coach_review_instance_definition,
    _imported_review_definition,
)
from coach_api.reviews.application.imported import _validated_imported_review_planning
from coach_api.reviews.application.status_sync import (
    _sync_calendar_record_to_review_instance_status,
)
from coach_api.shared.api.requests import parse_json_body
from coach_api.shared.domain.values import clean_text
from coach_api.validation import ValidationError, validation_error_response

import curriculum_api.review_management.application.instance_lifecycle as review_application_instance_lifecycle
import curriculum_api.review_management.application.instance_reopening as review_application_instance_reopening
import curriculum_api.review_management.infrastructure.instance_rows as review_infrastructure_instance_rows
from coach_api.reviews.api.access import _authorized_review_instance
from curriculum_api.meetings.domain.instants import parse_graph_datetime
from django.db import transaction
from django.http import JsonResponse
from django.utils import timezone


@coach_access_required
def coach_review_instance_complete(request, instance_id):
    if request.method != "POST":
        return JsonResponse({"detail": "Method not allowed."}, status=405)
    owner_email = authenticated_coach_email(request)
    if instance_id.startswith("imported-review:"):
        owner_email = owner_email.strip().casefold()
        definition = _imported_review_definition(owner_email, instance_id)
        if not definition:
            return JsonResponse({"detail": "Imported review not found for this coach."}, status=404)
        if definition.get("readOnly"):
            return JsonResponse({"detail": "This imported review is read-only."}, status=409)
        payload = {}
        if request.body:
            try:
                payload = parse_json_body(request)
            except ValidationError as exc:
                return validation_error_response(exc)
        if not isinstance(payload, dict):
            return JsonResponse({"detail": "Request body must be a JSON object."}, status=400)
        answers = payload.get("answers", {})
        if not isinstance(answers, dict):
            return JsonResponse({"detail": "answers must be an object keyed by field id."}, status=400)
        if definition.get("migratedForm"):
            with transaction.atomic():
                imported = _owned_migrated_overlay(owner_email, definition, lock=True, lock_calendar=True)
                if not imported or imported.status != ImportedReviewInstance.STATUS_IN_PROGRESS:
                    return JsonResponse({"detail": "Only an in-progress migrated review can be submitted."}, status=409)
                final_answers = payload.get("answers", imported.answers)
                from coach_api.migrated_summary_binding import AnswerConflict, check_answer_version, record_answer_edit
                try:
                    from coach_api.migrated_completion import submit
                    check_answer_version(imported, payload)
                    planning = _validated_imported_review_planning(imported, payload, owner_email, completing=True)
                    record_answer_edit(imported, final_answers, actor=owner_email,
                                       edited_fields=payload.get("editedFields") if isinstance(payload.get("editedFields"), list) else ())
                    submit(imported, final_answers)
                    if planning is not None:
                        from coach_api.migrated_review_planning import store_planning
                        store_planning(imported, planning)
                except AnswerConflict as exc:
                    return JsonResponse({"detail": str(exc), "code": "ANSWER_CONFLICT"}, status=409)
                except ValueError as exc:
                    return JsonResponse({"detail": str(exc)}, status=400)
                imported.save(update_fields=["meeting_intelligence"])
                from coach_api.migrated_completion_views import _mirror_status
                _mirror_status(imported)
            return JsonResponse(_imported_review_definition(owner_email, imported.event_key))
        field_ids = {
            field["id"]
            for section in definition.get("sections", [])
            for field in section.get("fields", [])
        }
        if any(field_id not in field_ids for field_id in answers):
            return JsonResponse({"detail": "answers contains a field that is not part of this review."}, status=400)
        imported, _created = ImportedReviewInstance.objects.get_or_create(
            owner_email=owner_email,
            event_key=definition["instance"]["id"],
            defaults={"learner_profile_id": definition["instance"]["learnerId"]},
        )
        if imported.status == ImportedReviewInstance.STATUS_COMPLETED:
            return JsonResponse({"detail": "This review has already been completed."}, status=409)
        imported.answers = answers
        imported.status = ImportedReviewInstance.STATUS_COMPLETED
        imported.completed_at = timezone.now()
        imported.save(update_fields=["answers", "status", "completed_at", "updated_at"])
        return JsonResponse(_imported_review_definition(owner_email, imported.event_key))

    instance_row, error = _authorized_review_instance(request, instance_id)
    if error:
        return error
    payload = {}
    if request.body:
        try:
            payload = parse_json_body(request)
        except ValidationError as exc:
            return validation_error_response(exc)
    if not isinstance(payload, dict):
        return JsonResponse({"detail": "Request body must be a JSON object."}, status=400)
    answers = payload.get("answers")
    if answers is not None and not isinstance(answers, dict):
        return JsonResponse({"detail": "answers must be an object keyed by field id."}, status=400)
    ok, errors = review_application_instance_lifecycle.complete_review_instance(
        instance_row, actor=owner_email, answers=answers,
    )
    if not ok:
        # errors is {'status': [...]} for an invalid lifecycle transition (not
        # editable, or already submitted/completed) or {'fields': [...]}
        # for unanswered required questions -- surface whichever one applies
        # as the headline message so the coach sees why, not a generic string.
        detail = (errors or {}).get("status", ["This review cannot be completed yet."])[0]
        return JsonResponse({"detail": detail, "errors": errors}, status=400)
    instance_row = review_infrastructure_instance_rows.get_review_instance(instance_row["id"])
    # Completion already mirrors the verified calendar link in its transaction.
    return JsonResponse(_coach_review_instance_definition(instance_row))


@coach_access_required
@attributed_write_view
def coach_review_instance_mark_in_progress_manually(request, instance_id):
    """Authorised fallback: scheduled -> in-progress when Teams attendance
    cannot be detected (Graph outage, delayed report, meeting held outside
    Teams, scheduler failure, etc). See
    curriculum_api.review_instances.mark_review_instance_in_progress_manually
    for the lifecycle/data rules this enforces; this view is only
    authorization + request parsing + actor attribution.

    Reachable by the assigned coach, or by a super-admin who has opened that
    coach's workspace via viewAsCoach -- coach_access_required already
    refuses an unrelated coach or a super-admin with no coach selected, and
    _authorized_review_instance below refuses a coach whose own email does
    not own this instance. @attributed_write_view is what lets the super-
    admin write here at all (view-as is otherwise read-only); the actor
    string below is what keeps that write correctly attributed rather than
    silently recorded as the coach whose workspace happens to be open.
    """
    if request.method != "POST":
        return JsonResponse({"detail": "Method not allowed."}, status=405)
    instance_row, error = _authorized_review_instance(request, instance_id)
    if error:
        return error
    try:
        payload = parse_json_body(request)
    except ValidationError as exc:
        return validation_error_response(exc)

    owner_email = authenticated_coach_email(request)
    actor = owner_email
    if is_coach_view_as(request):
        admin = getattr(request, "coach_view_as_admin", None)
        admin_identity = clean_text(getattr(admin, "username", "") or getattr(admin, "email", "")) or "Administrator"
        actor = f"{admin_identity} (for {owner_email})"

    reason_code = clean_text(payload.get("reasonCode"))
    note = clean_text(payload.get("note"))
    started_at_raw = clean_text(payload.get("startedAt"))
    started_at = None
    if started_at_raw:
        started_at = parse_graph_datetime(started_at_raw)
        if started_at is None:
            return JsonResponse({"detail": "startedAt must be a valid date/time.", "errors": {"startedAt": ["Invalid date/time."]}}, status=400)
        if started_at.tzinfo is not None:
            started_at = started_at.astimezone(timezone.UTC).replace(tzinfo=None)

    ok, result = review_application_instance_lifecycle.mark_review_instance_in_progress_manually(
        instance_row, reason_code=reason_code, note=note, started_at=started_at, actor=actor,
    )
    if not ok:
        detail = next(iter(result.values()))[0] if result else "This review cannot be marked in progress."
        return JsonResponse({"detail": detail, "errors": result}, status=400)

    updated_instance = review_infrastructure_instance_rows.get_review_instance(instance_row["id"])
    _sync_calendar_record_to_review_instance_status(updated_instance)
    return JsonResponse(_coach_review_instance_definition(updated_instance))


@coach_access_required
@attributed_write_view
def coach_review_instance_reopen(request, instance_id):
    """Reopen a completed/awaiting-signature review so the coach can correct it.

    See curriculum_api.review_instances.reopen_review_instance_for_editing for
    the lifecycle/data rules this enforces -- including that every signature
    already collected is cleared, with the pre-reopen answers and signatures
    frozen into curriculum.review_instance_reopens first. This view is only
    authorization + request parsing + actor attribution.

    Same authorization model as coach_review_instance_mark_in_progress_manually
    above: coach_access_required refuses an unrelated coach or a super-admin
    with no coach selected, _authorized_review_instance refuses a coach whose
    own email does not own this instance, and @attributed_write_view is what
    lets a super-admin in view-as mode write here at all while keeping the
    write attributed to them rather than to the coach whose workspace is open.

    Unlike that view this does NOT call
    _sync_calendar_record_to_review_instance_status afterwards: the reopen
    already moved the linked Calendar row inside its own transaction (see
    _mirror_linked_calendar_after_reopen), and that helper only knows how to
    project completed/awaiting-signature forwards, so calling it here would be
    a second, competing writer.
    """
    if request.method != "POST":
        return JsonResponse({"detail": "Method not allowed."}, status=405)
    instance_row, error = _authorized_review_instance(request, instance_id)
    if error:
        return error
    try:
        payload = parse_json_body(request)
    except ValidationError as exc:
        return validation_error_response(exc)

    owner_email = authenticated_coach_email(request)
    actor = owner_email
    if is_coach_view_as(request):
        admin = getattr(request, "coach_view_as_admin", None)
        admin_identity = clean_text(getattr(admin, "username", "") or getattr(admin, "email", "")) or "Administrator"
        actor = f"{admin_identity} (for {owner_email})"

    reason_code = clean_text(payload.get("reasonCode"))
    note = clean_text(payload.get("note"))

    try:
        ok, result = review_application_instance_reopening.reopen_review_instance_for_editing(
            instance_row, reason_code=reason_code, note=note, actor=actor,
        )
    except ValueError as exc:
        # A Calendar row that no longer matches its instance -- reconciliation,
        # not user input. Same handling as the signature endpoint.
        return JsonResponse({"detail": str(exc)}, status=400)
    if not ok:
        detail = next(iter(result.values()))[0] if result else "This review cannot be reopened."
        return JsonResponse({"detail": detail, "errors": result}, status=400)

    updated_instance = review_infrastructure_instance_rows.get_review_instance(instance_row["id"])
    return JsonResponse(_coach_review_instance_definition(updated_instance))
