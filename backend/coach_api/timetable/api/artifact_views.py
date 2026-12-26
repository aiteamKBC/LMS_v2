"""Timetable event HTTP endpoint: read the content of one Teams meeting artifact of an event."""
from coach_api.auth import authenticated_coach_email, coach_access_required, is_coach_view_as
from coach_api.meetings.api.views import coach_meeting_artifact_content_response
from coach_api.meetings.infrastructure.graph_snapshot import coach_meeting_artifact_record
from coach_api.reviews.application.definitions import _imported_review_definition

from django.http import JsonResponse
from django.views.decorators.http import require_GET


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
