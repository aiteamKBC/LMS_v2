"""Persist the coach's chosen successor once it has an LMS appointment."""
from django.db import transaction
from django.http import JsonResponse
from django.views.decorators.http import require_http_methods

from .auth import coach_access_required
from .booking_reservations import review_occupies_slot
from .migrated_completion_views import _coach_review, _locked_overlay, _payload
from .migrated_reviews import EDITABLE_STATUSES
from .review_sources import ReviewIdentityConflict, booking_for_overlay


STATE_KEY = "nextMcmReviewKey"
IMPORTED_PREFIX = "imported-review:"


def _is_imported_mcm(definition):
    return bool(definition and definition.get("template", {}).get("reviewTypeCode") == "aptem_mcm")


def _valid_key(value):
    return isinstance(value, str) and value.startswith(IMPORTED_PREFIX) and len(IMPORTED_PREFIX) < len(value) <= 255


def _selection_response(overlay):
    response = JsonResponse({"reviewKey": (overlay.meeting_intelligence or {}).get(STATE_KEY)})
    response["Cache-Control"] = "private, no-store"
    return response


@coach_access_required
@require_http_methods(["GET", "POST"])
def next_mcm_selection(request, review_id):
    from .views import _owned_migrated_overlay, lock_learner_calendar

    owner, current = _coach_review(request, review_id, pdf_only=True)
    if not _is_imported_mcm(current):
        return JsonResponse({"detail": "Monthly Coaching Meeting not found for this coach."}, status=404)
    if request.method == "GET":
        overlay = _owned_migrated_overlay(owner, current)
        if not overlay:
            return JsonResponse({"detail": "Monthly Coaching Meeting not found for this coach."}, status=404)
        return _selection_response(overlay)
    if current.get("readOnly"):
        return JsonResponse({"detail": "This review is read-only."}, status=409)

    data = _payload(request)
    selected_key = data.get("reviewKey") if data else None
    expected_key = data.get("expectedReviewKey") if data else None
    if not _valid_key(selected_key) or (expected_key is not None and not _valid_key(expected_key)):
        return JsonResponse({"detail": "Choose the next Monthly Coaching Meeting."}, status=400)
    learner_id = current["instance"]["learnerId"]
    _, selected = _coach_review(request, selected_key, pdf_only=True)
    if (not _is_imported_mcm(selected) or selected["instance"]["learnerId"] != learner_id
            or selected["instance"]["id"] == current["instance"]["id"]
            or selected["historicalReview"]["id"] == current["historicalReview"]["id"]):
        return JsonResponse({"detail": "Choose another Monthly Coaching Meeting for this learner."}, status=404)

    try:
        with transaction.atomic():
            # Match the booking lifecycle's lock order: learner, appointment, form.
            lock_learner_calendar(learner_id)
            successor = _owned_migrated_overlay(owner, selected)
            booking = booking_for_overlay(successor, lock=True) if successor else None
            if (not review_occupies_slot(booking) or booking.event_type != "mcr"
                    or booking.status not in {"scheduled", "in-progress"}):
                return JsonResponse({"detail": "The selected meeting has no active LMS booking."}, status=409)
            overlay = _locked_overlay(owner, current)
            if not overlay or overlay.status not in EDITABLE_STATUSES:
                return JsonResponse({"detail": "This review is read-only."}, status=409)
            state = dict(overlay.meeting_intelligence or {})
            if state.get(STATE_KEY) == successor.event_key:
                return _selection_response(overlay)
            if state.get(STATE_KEY) != expected_key:
                return JsonResponse({"detail": "The next meeting was changed. Refresh the review before selecting it again."}, status=409)
            state[STATE_KEY] = successor.event_key
            overlay.meeting_intelligence = state
            # This is booking context. The review's draft and answer version stay intact.
            overlay.save(update_fields=["meeting_intelligence"])
            return _selection_response(overlay)
    except ReviewIdentityConflict:
        return JsonResponse({"detail": "The selected meeting has a conflicting booking. Refresh the review for details."}, status=409)
