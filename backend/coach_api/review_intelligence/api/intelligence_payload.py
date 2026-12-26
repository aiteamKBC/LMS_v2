"""The review intelligence response: meeting end, saved summary, scoped attendance and
artifacts, binding and status, without leaking private fingerprints or signed URLs.
"""

from coach_api.attendance.infrastructure.bound_actual_session import (
    BoundSessionConflict,
    bound_session,
)
from coach_api.migrated_summary_binding import answer_version
from coach_api.migrated_summary_generation import generation_status, summary_binding_response
from coach_api.migrated_template_sync import active_answers
from coach_api.reviews.infrastructure.migrated_session_scope import (
    booking_window,
    has_verified_meeting_evidence,
    scope_snapshot,
    summary_matches_session,
)

from django.http import JsonResponse


def _meeting_end(record):
    return booking_window(record)[1]


def _summary(state):
    if not isinstance(state.get("summary"), dict):
        return None
    return {
        "summary": state["summary"],
        "status": state.get("summaryStatus", "ready"),
        "generatedAt": state.get("generatedAt"),
        "editedAt": state.get("editedAt"),
        "editedBy": state.get("editedBy", ""),
        "model": state.get("model", ""),
        "error": state.get("summaryError", ""),
    }


def _response(overlay, record, snapshot=None, *, errors=None, status=200):
    from coach_api.recording_archive import archived_recording_url
    from coach_api.imported_recording_playback import graph_playback_candidate
    from coach_api.meetings.domain.artifacts import public_coach_meeting_artifact
    from coach_api.meetings.infrastructure.stored_snapshots import stored_coach_meeting_snapshot, stored_coach_meeting_transcript_for_summary

    saved = snapshot if snapshot is not None else stored_coach_meeting_snapshot(record)
    meeting_scoped = has_verified_meeting_evidence(saved)
    legacy_session = None
    if not meeting_scoped and (overlay.meeting_intelligence or {}).get('actualSession'):
        try:
            legacy = bound_session(record, overlay=overlay)
        except BoundSessionConflict:
            return JsonResponse({'detail': 'Historical meeting association changed. Reload the review.',
                                 'code': 'ACTUAL_SESSION_CLAIM_CONFLICT'}, status=409)
        legacy_session = legacy.context if legacy else None
    snapshot = scope_snapshot(record, saved, session=legacy_session, meeting_scoped=meeting_scoped)
    from coach_api.review_attendance_links import attendance_for_display
    snapshot = {**snapshot, 'attendance': attendance_for_display(record, snapshot['attendance'])}
    state = overlay.meeting_intelligence or {}
    binding = summary_binding_response(overlay)
    latest_status = generation_status(state)
    codes = [code for code in state.get("errorCodes", []) if code != "AI_SUMMARY_FAILED"]
    summary = _summary(state)
    transcript_ids = sorted({row.get('graph_artifact_id') for row in snapshot['artifacts']
                             if row.get('artifact_type') == 'transcript' and row.get('graph_artifact_id')})
    if summary and state.get('source') != 'uploaded_transcript' and (
            state.get('eventKey') != record.event_key or state.get('graphEventId') != record.graph_event_id
            or not state.get('transcriptArtifactId') or not state.get('transcriptHash')
            or not summary_matches_session(state, record, stored_coach_meeting_transcript_for_summary(
                record, artifact_ids=transcript_ids) if meeting_scoped else stored_coach_meeting_transcript_for_summary(record))):
        summary = None
        codes.append('SUMMARY_SESSION_MISMATCH')
    if latest_status == "failed":
        codes.append("AI_SUMMARY_FAILED")
    from coach_api.review_rescheduling import historical_artifacts
    artifacts = []
    for item in [*snapshot['artifacts'], *historical_artifacts(record, saved)]:
        artifact = public_coach_meeting_artifact(item)
        if item.get('previous_session'):
            artifact['previous_session'] = True
        if isinstance(artifact.get('metadata'), dict):
            artifact['metadata'].pop('_lms_booking_fingerprint', None)
        if item.get('artifact_type') == 'recording':
            # Match the existing imported-party availability contract: metadata
            # is not a playable archive. The local signed URL never enters JSON.
            artifact['content_available'] = bool(archived_recording_url(
                record.event_key, item.get('graph_artifact_id') or item.get('id')))
            playback_snapshot = {**saved, 'selectionError': None} if item.get('previous_session') else snapshot
            if not artifact['content_available'] and graph_playback_candidate(record, playback_snapshot, item):
                artifact['graph_playback_candidate'] = True
        artifacts.append(artifact)
    return JsonResponse({
        "event": {
            "eventKey": record.event_key,
            "source": record.event_type,
            "status": overlay.status,
            "learner": record.learner_name,
            "scheduledDate": record.scheduled_date.isoformat() if record.scheduled_date else None,
            "scheduledTime": record.scheduled_time.isoformat() if record.scheduled_time else None,
        },
        "attendance": {**snapshot["attendance"], "reports": [
            {key: value for key, value in report.items() if key != '_lms_booking_fingerprint'}
            for report in snapshot["attendance"]["reports"]]},
        "artifacts": artifacts,
        "meetingSummary": summary,
        "summaryBinding": binding,
        "progressVersion": answer_version(overlay),
        "answerVersion": answer_version(overlay),
        "reviewAnswers": active_answers(overlay.template_snapshot, overlay.answers),
        "intelligence": {
            "lastCheckedAt": state.get("lastCheckedAt"),
            "attendanceStatus": state.get("attendanceStatus", "not-checked"),
            "recordingStatus": state.get("recordingStatus", "unknown"),
            "transcriptStatus": state.get("transcriptStatus", "not-checked"),
            "summaryStatus": latest_status,
            "summaryProvisional": bool(summary and state.get('source') == 'teams' and state.get('summaryProvisional')),
            "generationError": (state.get("summaryGeneration") or {}).get("error") if latest_status == "failed" else None,
            "transcriptArtifactId": state.get("transcriptArtifactId"),
            "errorCodes": codes,
            "meetingEndStatus": state.get('meetingEndStatus'),
            "meetingEndCode": state.get('meetingEndCode'),
            "evidenceOutsideBookedWindow": state.get('evidenceOutsideBookedWindow', 0),
            "resourceErrors": state.get('resourceErrors', {}),
        },
        "errors": errors if errors is not None else snapshot.get("errors", []),
        "partial": bool(errors if errors is not None else snapshot.get("partial")) or latest_status == "failed",
        "storage": snapshot.get("storage", {"stored": False}),
    }, status=status)
