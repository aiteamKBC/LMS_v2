"""Read a review's local intelligence state, and edit its generated meeting summary while
the review is still scheduled or in progress.
"""

import json
from coach_api.auth import coach_access_required
from coach_api.migrated_reviews import SCHEDULED_WORK_STATUSES, meeting_summary_field
from coach_api.migrated_summary_binding import answer_version, preserve_original
from coach_api.migrated_summary_generation import summary_binding_response
from coach_api.migrated_template_sync import active_answers, snapshot_fingerprint
from coach_api.models import ImportedReviewInstance

from coach_api.review_intelligence.api.intelligence_payload import _response, _summary
from coach_api.review_intelligence.api.review_association import _association
from django.db import transaction
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.http import require_GET


@coach_access_required
@require_GET
def migrated_review_intelligence(request, review_id):
    overlay, record, _definition = _association(request, review_id)
    if not overlay:
        return JsonResponse({"detail": "Migrated review not found for this coach."}, status=404)
    if not record:
        return JsonResponse({"detail": "Migrated Teams meeting association is missing or inconsistent.", "code": "MEETING_NOT_FOUND"}, status=409)
    return _response(overlay, record)


@coach_access_required
def migrated_review_summary(request, review_id):
    if request.method != "PATCH":
        return JsonResponse({"detail": "Method not allowed."}, status=405)
    from coach_api.meetings.application.summary_payload import normalize_meeting_summary_payload

    overlay, record, _definition = _association(request, review_id)
    if not overlay:
        return JsonResponse({"detail": "Migrated review not found for this coach."}, status=404)
    if not record:
        return JsonResponse({"detail": "Migrated Teams meeting association is missing or inconsistent."}, status=409)
    try:
        payload = json.loads(request.body or b"{}")
    except (UnicodeDecodeError, ValueError):
        return JsonResponse({"detail": "Invalid JSON."}, status=400)
    if not isinstance(payload, dict) or not isinstance(payload.get("summary"), dict):
        return JsonResponse({"detail": "summary must be an object."}, status=400)
    summary = normalize_meeting_summary_payload(payload["summary"], record.event_type)
    with transaction.atomic():
        locked = ImportedReviewInstance.objects.select_for_update().get(pk=overlay.pk)
        if locked.status not in SCHEDULED_WORK_STATUSES:
            return JsonResponse({"detail": "Only scheduled or in-progress migrated summaries can be edited."}, status=409)
        if snapshot_fingerprint(locked.template_snapshot) != snapshot_fingerprint(overlay.template_snapshot):
            return JsonResponse({"detail": "The review template changed. Reopen the review before editing its summary.", "code": "template_sync_changed"}, status=409)
        try:
            if meeting_summary_field(getattr(locked, "template_snapshot", {}) or {}):
                return JsonResponse({"detail": "Edit the Meeting Summary answer in the review form."}, status=409)
        except ValueError as exc:
            return JsonResponse({"detail": str(exc)}, status=409)
        state = dict(locked.meeting_intelligence or {})
        if not isinstance(state.get("summary"), dict):
            return JsonResponse({"detail": "Generate the meeting summary before editing it."}, status=409)
        preserve_original(state)
        state.update({
            "summary": summary,
            "summaryStatus": "edited",
            "editedAt": timezone.now().isoformat(),
            "editedBy": request.login_account.email,
        })
        locked.meeting_intelligence = state
        locked.save(update_fields=["meeting_intelligence", "updated_at"])
    return JsonResponse({"meetingSummary": _summary(state), "answerVersion": answer_version(locked),
                         "progressVersion": answer_version(locked), "summaryBinding": summary_binding_response(locked),
                         "reviewAnswers": active_answers(locked.template_snapshot, locked.answers)})
