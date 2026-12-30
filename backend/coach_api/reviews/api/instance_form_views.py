"""Review instance HTTP endpoints for the form: read it, save answers, freeze progress figures and sign."""
from coach_api.auth import (
    attributed_write_view,
    authenticated_coach_email,
    coach_access_required,
    is_coach_view_as,
)
from coach_api.calendar_booking.application.reservations import _owned_migrated_overlay
from coach_api.caseload.infrastructure.profiles import fetch_source_schedule_rows
from coach_api.migrated_reviews import EDITABLE_STATUSES as MIGRATED_EDITABLE_STATUSES
from coach_api.migrated_reviews import validate_answers as validate_migrated_answers
from coach_api.models import ImportedReviewInstance
from coach_api.reviews.application.definitions import (
    _coach_review_instance_definition,
    _imported_review_definition,
)
from coach_api.reviews.application.imported import _validated_imported_review_planning
from coach_api.reviews.domain.types import REVIEW_ANCHOR_MISSING_START, REVIEW_TYPE_CODE_MCM
from coach_api.shared.api.requests import parse_json_body
from coach_api.shared.domain.values import clean_text
from coach_api.shared.infrastructure.log import logger
from coach_api.timetable.application.review_events import resolve_review_anchor_date
from coach_api.validation import ValidationError, validation_error_response

import curriculum_api.review_management.application.instance_answers as review_application_instance_answers
import curriculum_api.review_management.application.instance_definitions as review_application_instance_definitions
import curriculum_api.review_management.application.instance_progress as review_application_instance_progress
import curriculum_api.review_management.application.instance_signatures as review_application_instance_signatures
import curriculum_api.review_management.domain.classification as review_domain_classification
import curriculum_api.review_management.infrastructure.instance_rows as review_infrastructure_instance_rows
from coach_api.reviews.api.access import _authorized_review_instance
from django.db import DatabaseError, transaction
from django.http import JsonResponse
from django.utils import timezone
from learner_api.models import LearnerProfile
from learner_api.review_progress_snapshot import (
    UnresolvedTrainingPlanTarget,
    build_progress_snapshot,
)


@coach_access_required
def coach_review_instance_detail(request, instance_id):
    if request.method != "GET":
        return JsonResponse({"detail": "Method not allowed."}, status=405)
    if instance_id.startswith("imported-review:"):
        definition = _imported_review_definition(
            authenticated_coach_email(request), instance_id,
            preview_only=is_coach_view_as(request),
        )
        if not definition:
            return JsonResponse({"detail": "Imported review not found for this coach."}, status=404)
        if not is_coach_view_as(request):
            from coach_api.migrated_template_sync import synchronize_on_open
            definition = synchronize_on_open(authenticated_coach_email(request), instance_id, definition)
            if not definition:
                return JsonResponse({"detail": "Imported review not found for this coach."}, status=404)
        response = JsonResponse(definition)
        response["Cache-Control"] = "private, no-store"
        return response
    instance_row, error = _authorized_review_instance(request, instance_id)
    if error:
        return error
    from coach_api.reconciliation_links import for_native
    link = for_native(instance_id)
    if link:
        definition = _imported_review_definition(authenticated_coach_email(request), link.overlay.event_key,
                                                 preview_only=is_coach_view_as(request))
        if not definition:
            return JsonResponse({"detail": "Imported review not available for this coach."}, status=404)
        return JsonResponse(definition)
    # Opening this form is not evidence the Teams meeting started -- it used
    # to flip status to in-progress here. The real trigger is a confirmed
    # Microsoft Teams attendance signal; see
    # apply_teams_attendance_status_transition.
    return JsonResponse(_coach_review_instance_definition(instance_row))


@coach_access_required
def coach_review_instance_answers(request, instance_id):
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
        try:
            payload = parse_json_body(request)
        except ValidationError as exc:
            return validation_error_response(exc)
        answers = payload.get("answers")
        if not isinstance(answers, dict):
            return JsonResponse({"detail": "answers must be an object keyed by field id."}, status=400)
        if definition.get("migratedForm"):
            from coach_api.migrated_summary_binding import AnswerConflict, check_answer_version, record_answer_edit
            from coach_api.migrated_template_sync import TemplateSyncConflict, preserve_inactive_answers, synchronize_definition_locked
            with transaction.atomic():
                imported = _owned_migrated_overlay(owner_email, definition, lock=True,
                    lock_calendar=definition.get("template", {}).get("reviewTypeCode") == "aptem_psp")
                if not imported or imported.status not in MIGRATED_EDITABLE_STATUSES:
                    return JsonResponse({"detail": "Imported review association or status mismatch."}, status=409)
                try:
                    check_answer_version(imported, payload)
                    if synchronize_definition_locked(imported, definition):
                        return JsonResponse({"detail": "The review template changed. Reopen the review to check its latest questions before saving. Your unsaved answers have been kept on screen.", "code": "template_sync_changed"}, status=409)
                    validate_migrated_answers(imported.template_snapshot, answers)
                    planning = _validated_imported_review_planning(imported, payload, owner_email, completing=False)
                    from coach_api.migrated_skills_radar import check_role_edits
                    check_role_edits(imported.template_snapshot, imported.answers or {}, answers, 'advisor')
                except TemplateSyncConflict as exc:
                    return JsonResponse({"detail": str(exc), "templateSync": exc.response()}, status=409)
                except AnswerConflict as exc:
                    return JsonResponse({"detail": str(exc), "code": "ANSWER_CONFLICT"}, status=409)
                except ValueError as exc:
                    return JsonResponse({"detail": str(exc)}, status=400)
                record_answer_edit(imported, answers, actor=owner_email,
                                   edited_fields=payload.get("editedFields") if isinstance(payload.get("editedFields"), list) else ())
                if planning is not None:
                    from coach_api.migrated_review_planning import store_planning
                    store_planning(imported, planning)
                imported.answers = preserve_inactive_answers(imported.template_snapshot, imported.answers or {}, answers)
                imported.save(update_fields=["answers", "meeting_intelligence", "updated_at"])
                from coach_api.migrated_completion import complete_personal_support_if_ready
                complete_personal_support_if_ready(imported)
                # Return answers and their version from the same locked state.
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
            return JsonResponse({"detail": "This review has already been completed and is read-only."}, status=409)
        imported.answers = answers
        imported.save(update_fields=["answers", "updated_at"])
        return JsonResponse(_imported_review_definition(owner_email, imported.event_key))

    instance_row, error = _authorized_review_instance(request, instance_id)
    if error:
        return error
    try:
        payload = parse_json_body(request)
    except ValidationError as exc:
        return validation_error_response(exc)
    answers = payload.get("answers")
    if not isinstance(answers, dict):
        return JsonResponse({"detail": "answers must be an object keyed by field id."}, status=400)
    try:
        review_application_instance_answers.save_review_instance_answers(instance_row, answers, actor=owner_email)
    except ValueError as exc:
        return JsonResponse({'detail': str(exc)}, status=409)
    return JsonResponse(_coach_review_instance_definition(
        review_infrastructure_instance_rows.get_review_instance(instance_row["id"])
    ))


@coach_access_required
@attributed_write_view
def coach_review_instance_progress(request, instance_id):
    """Calculate (or recalculate) and FREEZE this Progress Review's learner
    progress figures.

    Explicit action only. Nothing recalculates on open, reload, completion or
    PDF download -- a stored snapshot is returned as it was stored, and only
    this endpoint ever replaces it.

    The target cutoff is this server's one timezone-aware clock reading now.
    The learner start remains snapshot metadata; target inclusion itself comes
    from the resolved plan's authoritative curriculum week dates. A timestamp,
    target date, or scheduled date sent by the browser is never used.

    Authorization retains the selected coach's ownership gate. A super-admin
    using view-as is attributed as the actor of this one explicit write.
    """
    if request.method != "POST":
        return JsonResponse({"detail": "Method not allowed."}, status=405)
    instance_row, error = _authorized_review_instance(request, instance_id)
    if error:
        return error

    definition = review_application_instance_definitions.review_instance_form_definition(instance_row)
    if definition["template"].get("reviewTypeCode") != review_domain_classification.REVIEW_TYPE_CODE_PROGRESS_REVIEW:
        # Identified by the Review Type's stable code, never by the template's
        # name -- another Review Type simply has no progress snapshot.
        return JsonResponse({"detail": "Calculating progress is only available on a Progress Review."}, status=404)

    learner_profile = LearnerProfile.objects.filter(pk=instance_row.get("learner_id")).first()
    if learner_profile is None:
        return JsonResponse({"detail": "This review's learner record could not be found."}, status=404)

    commercial_rows, enrolment_rows = fetch_source_schedule_rows([learner_profile])
    learner_start_date, anchor_reason = resolve_review_anchor_date(
        int(learner_profile.id), commercial_rows, enrolment_rows,
    )
    if learner_start_date is None:
        # Never fall back to a cohort/group/programme date: an absent
        # learner-specific start date means this cannot be calculated at all.
        return JsonResponse({
            "detail": "This learner has no individual programme start date, so progress cannot be calculated.",
            "errors": {"learnerStartDate": [anchor_reason or REVIEW_ANCHOR_MISSING_START]},
        }, status=409)

    source = commercial_rows.get(int(learner_profile.id)) or enrolment_rows.get(int(learner_profile.id))
    owner_email = authenticated_coach_email(request)
    actor = owner_email
    if is_coach_view_as(request):
        admin = request.coach_view_as_admin
        admin_identity = clean_text(getattr(admin, "username", "") or getattr(admin, "email", "")) or "Administrator"
        actor = f"{admin_identity} (for {owner_email})"
    try:
        snapshot = build_progress_snapshot(
            source or learner_profile, learner_profile,
            learner_start_date=learner_start_date,
            # The authoritative calculated_at: this server's clock, taken here.
            calculated_at=timezone.now(),
            calculated_by=actor,
        )
        review_application_instance_progress.save_review_instance_progress_snapshot(
            instance_row, snapshot, actor=actor,
        )
    except UnresolvedTrainingPlanTarget as exc:
        return JsonResponse({
            "detail": str(exc),
            "errors": {"targetSchedule": exc.calculation.get("unresolvedReasons") or []},
        }, status=409)
    except ValueError as exc:
        return JsonResponse({"detail": str(exc)}, status=409)
    except DatabaseError:
        logger.warning("Progress Review snapshot failed for instance %s", instance_id, exc_info=True)
        return JsonResponse({"detail": "Progress could not be calculated. Please try again."}, status=503)

    return JsonResponse(
        _coach_review_instance_definition(
            review_infrastructure_instance_rows.get_review_instance(instance_row["id"]),
        )
    )


@coach_access_required
def coach_review_instance_signature(request, instance_id):
    if request.method != "POST":
        return JsonResponse({"detail": "Method not allowed."}, status=405)
    if instance_id.startswith("imported-review:"):
        definition = _imported_review_definition(authenticated_coach_email(request), instance_id)
        if not definition:
            return JsonResponse({"detail": "Imported review not found for this coach."}, status=404)
        return JsonResponse({"detail": "Imported review signatures cannot be changed here."}, status=409)
    instance_row, error = _authorized_review_instance(request, instance_id)
    if error:
        return error
    try:
        payload = parse_json_body(request)
    except ValidationError as exc:
        return validation_error_response(exc)
    role = clean_text(payload.get("role")).lower()
    if role != "advisor":
        return JsonResponse({"detail": "A coach may only sign as the coach."}, status=403)
    retry_log = payload.get('retryMonthlyLogSignature', False)
    if type(retry_log) is not bool:
        return JsonResponse({"detail": "retryMonthlyLogSignature must be a boolean."}, status=400)
    if retry_log:
        if 'signature' in payload:
            return JsonResponse({"detail": "Retry uses the saved MCM signature."}, status=400)
        definition = _coach_review_instance_definition(instance_row)
        saved = definition.get('signatures', {}).get('advisor', {})
        if definition.get('template', {}).get('reviewTypeCode') != REVIEW_TYPE_CODE_MCM or not saved.get('signed'):
            return JsonResponse({"detail": "There is no signed MCM Monthly Log to retry."}, status=409)
        from coach_api import mcm_monthly_log
        definition['coachMonthlyLog'] = mcm_monthly_log.sync(
            instance_row.get('learner_id'), instance_row.get('target_date'),
            saved.get('signature'), saved.get('signedName'))
        return JsonResponse(definition)
    owner_email = authenticated_coach_email(request)
    try:
        result = review_application_instance_signatures.record_review_instance_signature(
            instance_row, role,
            signed_by=owner_email, signed_name=clean_text(payload.get("signedName")),
            signature=clean_text(payload.get("signature")), actor=owner_email,
        )
    except ValueError as exc:
        return JsonResponse({"detail": str(exc)}, status=400)
    # The canonical review/calendar transaction has committed. Monthly Logs is
    # a separate reporting write; a failure must leave the MCM signed and be
    # visible to the coach for a retry using the saved mark.
    definition = _coach_review_instance_definition(
        review_infrastructure_instance_rows.get_review_instance(instance_row["id"]))
    if definition.get('template', {}).get('reviewTypeCode') == REVIEW_TYPE_CODE_MCM:
        from coach_api import mcm_monthly_log
        saved = result.get('signatures', {}).get('advisor', {})
        definition['coachMonthlyLog'] = mcm_monthly_log.sync(
            instance_row.get('learner_id'), instance_row.get('target_date'),
            saved.get('signature'), saved.get('signedName'))
    return JsonResponse(definition)
