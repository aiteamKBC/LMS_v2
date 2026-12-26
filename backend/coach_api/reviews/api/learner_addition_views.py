"""Learner-specific additional Review HTTP endpoints: the enabled templates a coach may add
from for one learner's programme, and the create call that produces a not-scheduled
canonical occurrence (never a standalone calendar event or Teams meeting).
"""
import curriculum_api.review_management.application.instance_creation as review_application_instance_creation
import curriculum_api.review_management.application.learner_occurrences as review_application_learner_occurrences
import curriculum_api.review_management.domain.instance_rules as review_domain_instance_rules
import curriculum_api.review_management.domain.occurrence_identity as review_domain_occurrence_identity
from coach_api.auth import authenticated_coach_email, coach_access_required
from coach_api.caseload.infrastructure.profiles import fetch_owner_active_learner_profiles
from coach_api.review_sources import ReviewCreationBlocked, native_review_creation_policy
from coach_api.reviews.infrastructure.templates import resolve_curriculum_programme_id
from coach_api.shared.api.requests import parse_json_body
from coach_api.shared.domain.values import clean_text
from coach_api.validation import ObjectValidator, ValidationError, validation_error_response
from curriculum_api.catalogue.domain.values import parse_int
from django.http import JsonResponse


@coach_access_required
def coach_review_learner_addition_templates(request):
    """Enabled Review templates a coach may add a learner-specific Review
    from, scoped to ONE learner's own programme.

    GET /coach/reviews/learner-additions/templates?learnerId=<id>

    Read-only, so the super-admin view-as default (safe for GET) already
    covers it -- no coach_view_as_safe marker needed. Never returns a
    disabled template or one from a different programme: the coach's
    eventual POST is independently re-validated against this exact same
    resolution, never trusting whatever the frontend last rendered.
    """
    import curriculum_api.review_management.infrastructure.type_rows as review_infrastructure_type_rows

    if request.method != "GET":
        return JsonResponse({"detail": "Method not allowed."}, status=405)
    owner_email = authenticated_coach_email(request)
    learner_id = parse_int(request.GET.get("learnerId"), 0)
    if not learner_id:
        return JsonResponse({"detail": "learnerId is required."}, status=400)

    # Same caseload resolution every other coach endpoint uses (see
    # collect_generated_timetable) -- a learner not in this coach's active
    # caseload is refused exactly like any other coach route would refuse it.
    learner = next(
        (row for row in fetch_owner_active_learner_profiles(owner_email) if row.id == learner_id), None,
    )
    if learner is None:
        return JsonResponse({"detail": "Learner not found in your caseload."}, status=404)

    policy = native_review_creation_policy(learner)
    if not policy["canAddReview"]:
        return JsonResponse({"learnerId": learner_id, "programmeId": None, "templates": [], **policy})

    programme_id = resolve_curriculum_programme_id(learner.programme)
    if not programme_id:
        return JsonResponse({"learnerId": learner_id, "programmeId": None, "templates": [], **policy})

    type_index = review_infrastructure_type_rows.review_type_index()
    templates = []
    for template_row in review_application_learner_occurrences.list_enabled_review_templates(programme_id):
        type_row = type_index.get(clean_text(template_row.get("review_type_id")))
        templates.append({
            "id": template_row.get("id"),
            "name": clean_text(template_row.get("name")),
            "reviewTypeId": clean_text(template_row.get("review_type_id")) or None,
            "reviewTypeCode": clean_text((type_row or {}).get("code")) or None,
            "reviewTypeName": clean_text((type_row or {}).get("name")) or None,
        })
    return JsonResponse({"learnerId": learner_id, "programmeId": programme_id, "templates": templates, **policy})


@coach_access_required
def coach_review_learner_additions_create(request):
    """Create a learner-specific additional Review -- the ONLY way a
    coach-initiated single-learner Review occurrence is created (see
    curriculum_api.review_instances.create_learner_review_addition). Never
    creates a standalone CoachCalendarEvent, never leaves
    review_template_id/review_instance_id blank, never creates a Teams
    meeting -- this endpoint only produces a not-scheduled canonical
    occurrence. Scheduling it (and the Teams meeting) is a separate,
    existing action: POST the returned eventKey to
    coach/timetable/events/schedule, exactly as any other generated Review
    occurrence is scheduled.

    POST /coach/reviews/learner-additions
    {
      "learnerId": 669, "reviewTemplateId": "REV-123",
      "targetDate": "2026-10-30",
      "reasonCode": "additional-coaching", "reason": "..."
    }

    A repeated identical request (same learner + template + targetDate)
    returns the SAME addition/occurrence -- see
    create_learner_review_addition's own idempotent get-or-create.
    """
    import curriculum_api.review_management.infrastructure.type_rows as review_infrastructure_type_rows

    if request.method != "POST":
        return JsonResponse({"detail": "Method not allowed."}, status=405)
    # Super-admin view-as is read-only by default (see coach_access_required)
    # -- deliberately NOT overridden here. Creating a Review on a coach's
    # behalf is a write with the same audit-trail concern every other
    # coach_view_as-gated write already has.
    try:
        payload = parse_json_body(request)
        owner_email = authenticated_coach_email(request)
        validator = ObjectValidator(payload)
        learner_id = validator.integer("learnerId", required=True, minimum=1)
        review_template_id = validator.text("reviewTemplateId", required=True, max_length=128)
        target_date = validator.iso_date("targetDate", required=True)
        reason_code = validator.text("reasonCode", required=False, max_length=64, default="")
        reason = validator.text("reason", required=False, max_length=1000, default="")
        validator.check()
    except ValidationError as exc:
        return validation_error_response(exc)

    if reason_code and reason_code not in review_domain_instance_rules.LEARNER_REVIEW_ADDITION_REASON_CODES:
        return JsonResponse({"detail": "Unrecognised reasonCode."}, status=400)

    learner = next(
        (row for row in fetch_owner_active_learner_profiles(owner_email) if row.id == learner_id), None,
    )
    if learner is None:
        return JsonResponse({"detail": "Learner not found in your caseload."}, status=404)

    policy = native_review_creation_policy(learner)
    if not policy["canAddReview"]:
        return JsonResponse(policy, status=409)

    programme_id = resolve_curriculum_programme_id(learner.programme)
    if not programme_id:
        return JsonResponse({"detail": "This learner has no Curriculum programme mapping."}, status=422)

    # The backend independently re-resolves the template from the learner's
    # OWN programme -- a coach can never submit a review_template_id that
    # belongs to a different programme, regardless of what the frontend sent.
    template_row = None
    for candidate in review_application_learner_occurrences.list_enabled_review_templates(programme_id):
        if candidate.get("id") == review_template_id:
            template_row = candidate
            break
    if template_row is None:
        return JsonResponse(
            {"detail": "That Review template is not enabled for this learner's programme."}, status=404,
        )

    try:
        addition = review_application_instance_creation.create_learner_review_addition(
            review_template_id=review_template_id,
            programme_id=programme_id,
            learner_id=learner_id,
            target_date=target_date,
            reason_code=reason_code,
            reason=reason,
            actor=owner_email or "coach",
        )
        occurrence_ref = f"{review_domain_instance_rules.OCCURRENCE_SOURCE_MANUAL}:{addition['id']}"
        instance = review_application_instance_creation.ensure_review_instance(
            template_row,
            learner_id=learner_id,
            learner_kind="",
            programme_id=programme_id,
            occurrence_number=None,
            target_date=target_date,
            coach_email=owner_email,
            actor=owner_email or "coach",
            occurrence_source=review_domain_instance_rules.OCCURRENCE_SOURCE_MANUAL,
            occurrence_ref=occurrence_ref,
        )
    except ReviewCreationBlocked as exc:
        return JsonResponse(exc.policy, status=409)
    event_key = review_domain_occurrence_identity.review_calendar_event_key_manual(
        learner_id, review_template_id, addition["id"],
    )
    type_row = review_infrastructure_type_rows.review_type_index().get(clean_text(template_row.get("review_type_id")))
    return JsonResponse({
        "additionId": addition["id"],
        "eventKey": event_key,
        "reviewInstanceId": instance.get("id"),
        "reviewTemplateId": review_template_id,
        "reviewName": clean_text(template_row.get("name")),
        "reviewTypeCode": clean_text((type_row or {}).get("code")) or None,
        "occurrenceRef": occurrence_ref,
        "targetDate": target_date.isoformat(),
        "status": instance.get("status"),
    }, status=201)
