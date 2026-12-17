"""Coach meeting artifacts and summary HTTP endpoints."""

from coach_api.auth import authenticated_coach_email
from coach_api.auth import coach_access_required
from coach_api.meetings.application.attendance import apply_teams_attendance_status_transition
from coach_api.meetings.application.summaries import ensure_coach_meeting_summary
from coach_api.meetings.application.summary_payload import normalize_meeting_summary_payload
from coach_api.meetings.domain.artifacts import coach_meeting_snapshot_json
from coach_api.meetings.domain.artifacts import public_coach_meeting_artifact
from coach_api.meetings.domain.summaries import meeting_summary_plain_text
from coach_api.meetings.infrastructure.graph_records import COACH_MEETING_ARTIFACT_ENDPOINTS
from coach_api.meetings.infrastructure.graph_records import COACH_MEETING_SUMMARIES_RELATION
from coach_api.meetings.infrastructure.graph_snapshot import coach_meeting_artifact_record
from coach_api.meetings.infrastructure.graph_snapshot import coach_meeting_graph_target
from coach_api.meetings.infrastructure.graph_snapshot import fetch_coach_meeting_graph_snapshot
from coach_api.meetings.infrastructure.stored_snapshots import coach_meeting_summaries_table_ready
from coach_api.meetings.infrastructure.stored_snapshots import coach_meeting_transcript_selection
from coach_api.meetings.infrastructure.stored_snapshots import persist_coach_meeting_snapshots
from coach_api.meetings.infrastructure.stored_snapshots import stored_coach_meeting_snapshot
from coach_api.meetings.infrastructure.stored_snapshots import stored_coach_meeting_summary
from coach_api.meetings.infrastructure.stored_snapshots import stored_coach_meeting_transcript
from coach_api.meetings.infrastructure.stored_snapshots import stored_coach_meeting_transcript_for_summary
from coach_api.models import CoachCalendarEvent
from coach_api.reviews.api.access import _authorized_review_instance
from coach_api.shared.domain.dates import format_time_value
from coach_api.shared.domain.values import clean_text
from coach_api.shared.infrastructure.graph_client import get_graph_settings
from coach_api.shared.infrastructure.graph_client import has_graph_credentials
from coach_api.shared.infrastructure.graph_client import microsoft_graph_token
from coach_api.shared.infrastructure.log import logger
from coach_api.validation import ValidationError
from coach_api.validation import parse_json_object
from coach_api.validation import validation_error_response
from django.db import connections
from django.db import router
from django.db import transaction
from django.http import HttpResponse
from django.http import HttpResponseRedirect
from django.http import JsonResponse
from django.http import StreamingHttpResponse
from django.utils import timezone
from django.views.decorators.http import require_http_methods
from urllib import error as urllib_error
from urllib import parse as urllib_parse
from urllib import request as urllib_request
import re


def coach_meeting_write_error(request, record):
    """Generic writes must not bypass the owned Review's lifecycle/adapter."""
    legacy = clean_text(record.idempotency_key).split(":")
    imported = record.event_key.startswith("imported-review:")
    psp_meeting = False
    if imported:
        from coach_api.personal_support_booking import can_refresh_meeting
        psp_meeting = can_refresh_meeting(authenticated_coach_email(request), record)
    if ((imported and not psp_meeting)
            or (len(legacy) in {5, 6} and legacy[:1] == ["learner-book"]
                and legacy[1] in {"mcm", "progress-review"})):
        return JsonResponse({"detail": "Use Check Session in the imported Review.",
                             "code": "IMPORTED_REVIEW_ACTION_REQUIRED"}, status=409)
    if record.status not in {"scheduled", "in-progress"}:
        return JsonResponse({"detail": "This meeting is read-only at its current stage."}, status=409)
    if record.review_instance_id:
        instance, error = _authorized_review_instance(request, record.review_instance_id)
        if error is not None:
            return error
        if (instance.get("calendar_event_id") != record.pk
                or instance.get("learner_id") != record.learner_profile_id
                or instance.get("review_template_id") != record.review_template_id
                or instance.get("status") not in {"scheduled", "in-progress"}):
            return JsonResponse({"detail": "The Review is read-only or its meeting association changed."}, status=409)
    elif record.review_template_id:
        return JsonResponse({"detail": "The Review meeting association is incomplete."}, status=409)
    return None


@coach_access_required
@require_http_methods(["GET", "POST"])
def coach_timetable_event_artifacts(request, event_key):
    from coach_api.review_attendance_links import attendance_for_display
    owner_email = authenticated_coach_email(request)
    record = coach_meeting_artifact_record(owner_email, event_key)
    if not record:
        return JsonResponse({"detail": "Calendar event not found for this coach."}, status=404)

    # Legacy refresh query parameters are deliberately inert. Only an explicit
    # CSRF-protected POST may contact providers or persist business state.
    if request.method == "POST":
        error = coach_meeting_write_error(request, record)
        if error is not None:
            return error
        # The guard above admits imported keys only for the verified PSP
        # exception. Native and all other generic callers keep their defaults.
        imported_psp = record.event_key.startswith("imported-review:")
        snapshot_options = {}
        if imported_psp:
            from coach_api.migrated_session_scope import (
                attendance_reports_for_refresh, scope_snapshot, snapshot_version, validate_attendance_response,
            )
            snapshot_options['attendance_response_validator'] = validate_attendance_response
            previous = stored_coach_meeting_snapshot(record)
        snapshot, error_payload, status_code = fetch_coach_meeting_graph_snapshot(record, **snapshot_options)
        if error_payload:
            return JsonResponse(error_payload, status=status_code)
        if imported_psp:
            reports = attendance_reports_for_refresh(record, snapshot, previous)
            scoped = scope_snapshot(record, {**snapshot, 'attendanceReports': reports})
            snapshot = {**snapshot, **{key: scoped[key] for key in (
                'attendance', 'attendanceReports', 'attendanceTracker',
            )}}

        # A manual Teams refresh is the explicit place where we reconcile
        # attendance evidence into review status. Plainly opening details only
        # reads the stored snapshot and performs no external Graph work.
        status_changed = apply_teams_attendance_status_transition(
            record, (snapshot.get("attendance") or {}).get("records") or [],
        )
        if status_changed:
            record.refresh_from_db(fields=["status"])

        storage_status = persist_coach_meeting_snapshots(
            record,
            artifacts=snapshot["artifacts"],
            attendance_reports=snapshot["attendanceReports"],
            attendance_tracker=snapshot["attendanceTracker"],
            **({'imported_refresh': {'snapshot': snapshot, 'expected_version': snapshot_version(previous),
                'revalidate': lambda current: coach_meeting_write_error(request, current) is None}}
               if imported_psp else {}),
        )
        if storage_status.get('reason') == 'snapshot_context_changed':
            return JsonResponse({'detail': 'The booking changed while Teams was checked. Retry Check Teams.',
                                 'code': 'BOOKING_CONFLICT'}, status=409)
        if imported_psp and not storage_status.get('stored'):
            reason = storage_status.get('reason')
            stale = reason in {'snapshot_superseded', 'snapshot_context_changed'}
            return JsonResponse({'detail': 'Meeting evidence changed or could not be saved. Retry Check Teams.',
                                 'code': 'BOOKING_CONFLICT' if stale else 'SNAPSHOT_STORAGE_UNAVAILABLE'},
                                status=409 if stale else 503)
        meeting_summary = ensure_coach_meeting_summary(record, retry_failed=True)
    else:
        snapshot = stored_coach_meeting_snapshot(record)
        status_code = 200
        storage_status = snapshot.get("storage") or {"stored": False}
        meeting_summary = stored_coach_meeting_summary(record)

    from coach_api.review_rescheduling import previous_bookings, historical_artifacts
    if previous_bookings(record):
        from coach_api.migrated_session_scope import scope_snapshot
        original = stored_coach_meeting_snapshot(record) if storage_status.get('stored') else snapshot
        snapshot = scope_snapshot(record, original)
        snapshot['artifacts'] += historical_artifacts(record, original)
    return JsonResponse(
        {
            "event": {
                "eventKey": record.event_key,
                "source": clean_text(record.event_type),
                "status": clean_text(record.status),
                "learner": clean_text(record.learner_name),
                "scheduledDate": record.scheduled_date.isoformat() if record.scheduled_date else None,
                "scheduledTime": format_time_value(record.scheduled_time),
            },
            "attendance": attendance_for_display(record, snapshot["attendance"]),
            "artifacts": [{**public_coach_meeting_artifact(artifact),
                           **({'previous_session': True} if artifact.get('previous_session') else {})}
                          for artifact in snapshot["artifacts"]],
            "meetingSummary": meeting_summary,
            "errors": snapshot["errors"],
            "partial": snapshot["partial"],
            "storage": storage_status,
        },
        status=status_code,
    )


def coach_meeting_artifact_content_response(request, record, event_key, artifact_type, artifact_id,
                                            *, imported_review=False, session=None,
                                            transcript_ready=True):
    """Stream one Teams artifact for an already-authorised calendar record."""
    artifact_type = clean_text(artifact_type).lower()
    endpoint = COACH_MEETING_ARTIFACT_ENDPOINTS.get(artifact_type)
    if not endpoint:
        return JsonResponse({"detail": "Unsupported meeting artifact."}, status=400)

    safe_event_key = re.sub(r"[^A-Za-z0-9._-]+", "-", clean_text(event_key)).strip("-")[:120] or "coach-meeting"
    filename = f"{safe_event_key}-{artifact_type}.{'vtt' if artifact_type == 'transcript' else 'mp4'}"
    as_attachment = clean_text(request.GET.get("preview")).lower() not in {"1", "true", "yes"}
    disposition = "attachment" if as_attachment else "inline"

    from coach_api.review_rescheduling import historical_content, previous_bookings
    previous_artifact = None
    if previous_bookings(record):
        old_snapshot = stored_coach_meeting_snapshot(record)
        previous_artifact = historical_content(record, artifact_type, artifact_id, old_snapshot)
    if previous_artifact and not old_snapshot.get('partial'):
        if artifact_type == 'transcript':
            transcript = stored_coach_meeting_transcript(record, artifact_id)
            if not transcript:
                return JsonResponse({'detail': 'The saved transcript is unavailable.'}, status=404)
            response = HttpResponse(transcript['transcript_vtt'],
                                    content_type=transcript['transcript_content_type'] or 'text/vtt')
            response['Content-Disposition'] = f'{disposition}; filename="{filename}"'
            return response
        from coach_api.recording_archive import archived_recording_url
        archived = archived_recording_url(record.event_key, artifact_id)
        if archived:
            return HttpResponseRedirect(archived)
        if imported_review:
            from coach_api.imported_recording_playback import stream_imported_recording
            # historical_content already validated this artifact's old session.
            return stream_imported_recording(request, record,
                {**old_snapshot, 'selectionError': None}, previous_artifact)

    if imported_review:
        from coach_api.migrated_session_scope import (has_verified_meeting_evidence, scope_snapshot,
                                             stored_transcript_selection)

        # Imported Review content starts with a stored, source-qualified read.
        # The selected call may be outside the planned booking; only a saved,
        # verified recording can become an on-demand Graph playback request.
        snapshot = stored_coach_meeting_snapshot(record)
        if snapshot.get('partial') or not (snapshot.get('storage') or {}).get('stored'):
            return JsonResponse({'detail': 'Saved meeting resources are temporarily unavailable.'}, status=503)
        meeting_scoped = has_verified_meeting_evidence(snapshot)
        scoped = scope_snapshot(record, snapshot, session=None if meeting_scoped else session,
                                meeting_scoped=meeting_scoped)
        if scoped['selectionError']:
            return JsonResponse({'detail': 'Meeting resources cannot be matched to one Review session.',
                                 'code': scoped['selectionError']}, status=409)
        if artifact_type == 'transcript':
            if session is not None and not transcript_ready:
                return JsonResponse({'detail': 'The complete saved transcript is not available yet.',
                                     'code': 'TRANSCRIPT_INCOMPLETE'}, status=409)
            selection = stored_transcript_selection(record, snapshot,
                session=None if meeting_scoped else session, meeting_scoped=meeting_scoped)
            if selection['code'] in {'TRANSCRIPT_SESSION_AMBIGUOUS', 'MEETING_ARTIFACT_CONFLICT'}:
                return JsonResponse({'detail': 'The saved transcript association is ambiguous.',
                                     'code': selection['code']}, status=409)
            allowed = selection['artifactIds']
            if (not allowed or (clean_text(artifact_id).lower() != 'combined' and artifact_id not in allowed)):
                return JsonResponse({'detail': 'The transcript is not available for this Review.',
                                     'code': 'TRANSCRIPT_UNAVAILABLE'}, status=404)
            if clean_text(artifact_id).lower() == 'combined':
                transcript = stored_coach_meeting_transcript_for_summary(record, artifact_ids=allowed)
                if (not transcript or
                        set(clean_text(transcript.get('artifactId')).split(',')) != set(allowed)):
                    return JsonResponse({'detail': 'The saved transcript is unavailable.'}, status=404)
                response = HttpResponse(transcript['text'], content_type='text/plain; charset=utf-8')
                response['Content-Disposition'] = f'{disposition}; filename="{safe_event_key}-transcript.txt"'
                return response
            stored_transcript = stored_coach_meeting_transcript(record, artifact_id)
            if not stored_transcript:
                return JsonResponse({'detail': 'The saved transcript is unavailable.'}, status=404)
            response = HttpResponse(stored_transcript['transcript_vtt'],
                                    content_type=stored_transcript['transcript_content_type'] or 'text/vtt')
            response['Content-Disposition'] = f'{disposition}; filename="{filename}"'
            return response
        recording = next((row for row in scoped['artifacts']
                          if row.get('artifact_type') == 'recording'
                          and row.get('graph_artifact_id') == artifact_id
                          and (row.get('metadata') or {}).get('_lms_graph_event_id') == record.graph_event_id), None)
        if not recording:
            return JsonResponse({'detail': 'The recording is not available for this Review.'}, status=404)
        from coach_api.recording_archive import archived_recording_url
        archived_url = archived_recording_url(event_key, artifact_id)
        if archived_url:
            return HttpResponseRedirect(archived_url)
        from coach_api.imported_recording_playback import stream_imported_recording
        return stream_imported_recording(request, record, scoped, recording)

    if artifact_type == "transcript":
        selection = coach_meeting_transcript_selection(record)
        if selection['code'] == 'TRANSCRIPT_SESSION_AMBIGUOUS':
            return JsonResponse({'detail': 'The transcript cannot be matched to one booked session.',
                                 'code': selection['code']}, status=409)
        if clean_text(artifact_id).lower() != 'combined' and artifact_id not in selection['artifactIds']:
            return JsonResponse({'detail': 'The transcript is not available for this session.',
                                 'code': 'TRANSCRIPT_UNAVAILABLE'}, status=404)
        if clean_text(artifact_id).lower() == "combined":
            combined_transcript = stored_coach_meeting_transcript_for_summary(record, artifact_ids=selection['artifactIds'])
            if not combined_transcript:
                return JsonResponse({"detail": "The combined meeting transcript is not available."}, status=404)
            response = HttpResponse(
                combined_transcript["text"],
                content_type="text/plain; charset=utf-8",
            )
            combined_filename = f"{safe_event_key}-transcript.txt"
            response["Content-Disposition"] = f'{disposition}; filename="{combined_filename}"'
            return response
        stored_transcript = stored_coach_meeting_transcript(record, artifact_id)
        if stored_transcript:
            response = HttpResponse(
                stored_transcript["transcript_vtt"],
                content_type=stored_transcript["transcript_content_type"] or "text/vtt",
            )
            response["Content-Disposition"] = f'{disposition}; filename="{filename}"'
            return response

    if artifact_type == "recording":
        # Prefer the archived copy: Graph is an availability risk and deletes
        # recordings on its own retention schedule, so once a recording is in
        # the container that is the copy worth serving. Redirecting hands the
        # bytes straight from Azure with range requests intact, instead of
        # streaming hundreds of megabytes back through Django.
        from coach_api.recording_archive import archived_recording_url

        archived_url = archived_recording_url(event_key, artifact_id)
        if archived_url:
            return HttpResponseRedirect(archived_url)

    if not has_graph_credentials():
        return JsonResponse({"detail": "Microsoft Graph credentials are not configured."}, status=503)

    try:
        base, error_payload = coach_meeting_graph_target(record)
    except RuntimeError:
        logger.exception("Unable to resolve coach meeting artifact content target.")
        return JsonResponse(
            {
                "detail": "Microsoft Graph could not resolve this Teams meeting.",
                "code": "coach_artifact_target_unavailable",
            },
            status=409,
        )
    if error_payload:
        return JsonResponse(error_payload, status=409)

    graph_settings = get_graph_settings()
    path = (
        f"{base}/{endpoint}/"
        f"{urllib_parse.quote(clean_text(artifact_id), safe='')}/content"
    )
    url = f'{graph_settings["base_url"].rstrip("/")}/{path}'
    request_headers = {
        "Authorization": f"Bearer {microsoft_graph_token()}",
        "Accept": "text/vtt" if artifact_type == "transcript" else "video/mp4",
    }
    range_header = clean_text(request.META.get("HTTP_RANGE")) if artifact_type == "recording" else ""
    if range_header:
        request_headers["Range"] = range_header

    graph_request = urllib_request.Request(url, headers=request_headers, method="GET")
    try:
        from curriculum_api.transcript_transport import open_transcript
        graph_response = open_transcript(urllib_request.urlopen, graph_request, timeout=45)
    except urllib_error.HTTPError as exc:
        if exc.code == 416 and artifact_type == "recording":
            response = HttpResponse(status=416)
            content_range = exc.headers.get("Content-Range")
            if content_range:
                response["Content-Range"] = content_range
            return response
        detail = exc.read().decode("utf-8", errors="ignore")
        logger.warning("Unable to fetch coach Teams %s content: %s %s", artifact_type, exc.code, detail)
        return JsonResponse(
            {"detail": f"Microsoft Graph could not return the {artifact_type} content."},
            status=exc.code,
        )
    except urllib_error.URLError as exc:
        logger.warning("Unable to fetch coach Teams %s content: %s", artifact_type, exc)
        return JsonResponse(
            {"detail": f"Microsoft Graph could not return the {artifact_type} content."},
            status=502,
        )

    content_type = graph_response.headers.get("Content-Type") or (
        "text/vtt" if artifact_type == "transcript" else "video/mp4"
    )
    if artifact_type == "recording":
        response = StreamingHttpResponse(
            iter(lambda: graph_response.read(65536), b""),
            status=graph_response.status,
            content_type=content_type,
        )
        response["Accept-Ranges"] = "bytes"
        content_length = graph_response.headers.get("Content-Length")
        if content_length:
            response["Content-Length"] = content_length
        content_range = graph_response.headers.get("Content-Range")
        if content_range:
            response["Content-Range"] = content_range
        response["Content-Disposition"] = f'{disposition}; filename="{filename}"'
        return response

    content = graph_response.read()
    graph_response.close()
    response = HttpResponse(content, content_type=content_type)
    response["Content-Disposition"] = f'{disposition}; filename="{filename}"'
    return response


@coach_access_required
def coach_timetable_event_summary(request, event_key):
    if request.method not in {"GET", "PATCH"}:
        return JsonResponse({"detail": "Method not allowed."}, status=405)
    owner_email = authenticated_coach_email(request)
    record = coach_meeting_artifact_record(owner_email, event_key)
    if not record:
        return JsonResponse({"detail": "Calendar event not found for this coach."}, status=404)
    if request.method == "GET":
        return JsonResponse({"meetingSummary": stored_coach_meeting_summary(record)})

    error = coach_meeting_write_error(request, record)
    if error is not None:
        return error

    database = router.db_for_write(CoachCalendarEvent) or "default"
    if not coach_meeting_summaries_table_ready(database):
        return JsonResponse({"detail": "Meeting summary storage is not configured."}, status=503)
    try:
        payload = parse_json_object(request)
    except ValidationError as exc:
        return validation_error_response(exc)
    # Never retag a historical edited cache as the current session.
    if not stored_coach_meeting_summary(record):
        return JsonResponse({'detail': 'No verified summary is available for this session.',
                             'code': 'SUMMARY_SESSION_MISMATCH'}, status=409)
    from coach_api.migrated_session_scope import session_provenance
    summary = {**normalize_meeting_summary_payload(payload.get("summary"), record.event_type),
               '_lmsSession': session_provenance(record)}
    now = timezone.now()
    editor = clean_text(getattr(request, "coach_email", "")) or clean_text(owner_email)
    try:
        with transaction.atomic(using=database), connections[database].cursor() as cursor:
            cursor.execute(
                f"""
                UPDATE {COACH_MEETING_SUMMARIES_RELATION}
                SET current_summary = %s::jsonb,
                    summary_text = %s,
                    status = 'edited',
                    edited_at = %s,
                    edited_by = %s,
                    updated_at = %s
                WHERE event_key = %s
                  AND coach_id = %s
                  AND calendar_event_id IS NOT DISTINCT FROM %s
                """,
                [
                    coach_meeting_snapshot_json(summary, {}),
                    meeting_summary_plain_text(summary),
                    now,
                    editor,
                    now,
                    record.event_key,
                    record.owner_coach_id,
                    record.pk,
                ],
            )
            updated = cursor.rowcount
        if not updated:
            ensure_coach_meeting_summary(record)
            with transaction.atomic(using=database), connections[database].cursor() as cursor:
                cursor.execute(
                    f"""
                    UPDATE {COACH_MEETING_SUMMARIES_RELATION}
                    SET current_summary = %s::jsonb,
                        summary_text = %s,
                        status = 'edited',
                        edited_at = %s,
                        edited_by = %s,
                        updated_at = %s
                    WHERE event_key = %s
                      AND coach_id = %s
                      AND calendar_event_id IS NOT DISTINCT FROM %s
                    """,
                    [
                        coach_meeting_snapshot_json(summary, {}),
                        meeting_summary_plain_text(summary),
                        now,
                        editor,
                        now,
                        record.event_key,
                        record.owner_coach_id,
                        record.pk,
                    ],
                )
                updated = cursor.rowcount
        if not updated:
            return JsonResponse({"detail": "Meeting summary has not been generated yet."}, status=409)
    except Exception:
        logger.exception("Unable to update coach meeting summary for event_key=%s", record.event_key)
        return JsonResponse({"detail": "Unable to save meeting summary."}, status=502)
    return JsonResponse({"meetingSummary": stored_coach_meeting_summary(record)})
