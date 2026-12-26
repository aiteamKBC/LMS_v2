"""Review reconciliation HTTP endpoints: inspect one owned Aptem learner's reviews without
creating an instance or booking, and check a coach's future Review reservations against
Outlook before a date's slots are shown.
"""
from coach_api.auth import authenticated_coach_email, coach_access_required
from coach_api.caseload.infrastructure.aptem_ids import resolve_effective_aptem_ids
from coach_api.caseload.infrastructure.profiles import (
    fetch_caseload_learner_ids,
    fetch_owner_active_learner_profiles,
)
from coach_api.errors import request_id_for
from coach_api.shared.api.requests import parse_json_body
from coach_api.shared.infrastructure.log import logger
from coach_api.validation import ObjectValidator, ValidationError, validation_error_response
from django.db import DatabaseError
from django.http import JsonResponse
from django.views.decorators.http import require_POST


@coach_access_required
def coach_aptem_review_reconciliation_preview(request, learner_id):
    """Inspect one owned Aptem learner without creating an instance or booking."""
    from coach_api.aptem_review_reconciliation import build_aptem_review_reconciliation_preview

    if request.method != "GET":
        return JsonResponse({"detail": "Method not allowed."}, status=405)
    owner_email = authenticated_coach_email(request)
    learner = next(
        (row for row in fetch_owner_active_learner_profiles(owner_email) if row.id == learner_id),
        None,
    )
    if learner is None:
        return JsonResponse({"detail": "Learner not found in your caseload."}, status=404)
    aptem_ids, conflicts = resolve_effective_aptem_ids([learner])
    if learner_id in conflicts:
        return JsonResponse({"detail": "Aptem learner identity is conflicting."}, status=409)
    if learner_id not in aptem_ids:
        return JsonResponse({"detail": "This learner has no Aptem review identity."}, status=404)
    learner.effective_aptem_id = aptem_ids[learner_id]
    try:
        preview = build_aptem_review_reconciliation_preview(learner, owner_email)
    except (DatabaseError, RuntimeError):
        logger.exception("Aptem review reconciliation preview unavailable for learner %s", learner_id)
        return JsonResponse({"detail": "Review reconciliation preview is unavailable."}, status=503)
    return JsonResponse(preview)


@coach_access_required
@require_POST
def coach_review_outlook_reconcile(request):
    """Check this coach's future Review reservations before showing a date's slots."""
    owner_email = authenticated_coach_email(request).strip().casefold()
    try:
        payload = parse_json_body(request)
        validator = ObjectValidator(payload)
        day = validator.iso_date("date", required=True)
        validator.check()
    except ValidationError as exc:
        return validation_error_response(exc)
    from coach_api.outlook_review_reconciliation import (
        OutlookReconciliationUnavailable, reconcile_owner_day,
    )

    def unverified(message: str) -> JsonResponse:
        """Report an unfinished check in the body instead of as a 5xx.

        The caller still refuses to show slots while this flag is set, so the
        check stays fail-closed. A 503 was counted as a server error by the
        load balancer, which failed the post-deploy error watch even when the
        release itself was healthy.
        """
        body = {"released": 0, "releasedEventKeys": [], "needsReview": 0,
                "unverified": True, "error": "AVAILABILITY_UNAVAILABLE",
                "message": message, "request_id": request_id_for(request)}
        response = JsonResponse(body)
        response["Cache-Control"] = "private, no-store"
        return response

    try:
        allowed = fetch_caseload_learner_ids(owner_email)
        result = reconcile_owner_day(owner_email, day, allowed_learner_ids=allowed)
    except OutlookReconciliationUnavailable as exc:
        logger.warning("coach_review_outlook_reconciliation_unavailable: %s", exc)
        return unverified(str(exc))
    except Exception:
        logger.exception("coach_review_outlook_reconciliation_failed")
        return unverified("Could not verify the Review bookings with Outlook. Retry.")
    response = JsonResponse(result)
    response["Cache-Control"] = "private, no-store"
    return response
