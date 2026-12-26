"""Check Session: refresh verified meeting evidence for a review and, when asked, generate
its meeting summary, never changing answers, signatures or the Aptem source.
"""

import hashlib
import json
from coach_api.attendance.infrastructure.bound_actual_session import (
    BoundSessionConflict,
    bound_session,
)
from coach_api.auth import coach_access_required
from coach_api.meetings.api.meeting_summary_context import (
    build_review_context,
    context_fingerprint,
    request_answers,
)
from coach_api.migrated_reviews import SCHEDULED_WORK_STATUSES
from coach_api.migrated_summary_binding import binding_state, populate_answer, preserve_original
from coach_api.migrated_summary_errors import summary_generation_error
from coach_api.migrated_summary_generation import apply_suggestion
from coach_api.reviews.application.review_resources import (
    _resource_state,
    _saved_generation_context,
    _snapshot_for_booking,
    stamp_review_resources,
)
from coach_api.reviews.infrastructure.migrated_session_scope import (
    scope_snapshot,
    session_provenance,
    stored_transcript_selection,
    summary_matches_session,
)
from coach_api.reviews.infrastructure.migrated_summary_attempts import (
    SummaryInProgress,
    claim,
    owns,
    release,
)
from coach_api.reviews.infrastructure.review_graph_resources import fetch_verified_review_resources

from coach_api.review_intelligence.api.intelligence_payload import _meeting_end, _response
from coach_api.review_intelligence.api.review_association import (
    _association,
    _check_basis,
    _check_writable,
    _checked_lock,
)
from coach_api.review_intelligence.application.session_evidence import (
    _single_call_ended,
    _transcript_basis,
)
from django.db import transaction
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.http import require_POST


@coach_access_required
@require_POST
def migrated_review_check_session(request, review_id):
    from coach_api.meetings.application.summaries import openai_meeting_summary
    from coach_api.meetings.application.summary_payload import meeting_summary_transcript_excerpt
    from coach_api.meetings.infrastructure.stored_snapshots import persist_coach_meeting_snapshots, stored_coach_meeting_snapshot, stored_coach_meeting_transcript_for_summary

    overlay, record, definition = _association(request, review_id)
    if not overlay:
        return JsonResponse({'detail': 'Migrated review not found for this coach.'}, status=404)
    if request.content_type == 'application/json':
        try:
            options = json.loads(request.body or b'{}')
        except (UnicodeDecodeError, ValueError):
            return JsonResponse({'detail': 'Invalid JSON.'}, status=400)
    else:
        # Existing empty-body Check Session callers use Django's multipart
        # default. Its encoded boundary is not a JSON options document.
        if request.POST or request.FILES:
            return JsonResponse({'detail': 'Invalid Check Session options.'}, status=400)
        options = {}
    if not isinstance(options, dict) or not isinstance(options.get('generateSummary', False), bool):
        return JsonResponse({'detail': 'generateSummary must be a boolean.'}, status=400)
    generate_summary = options.get('generateSummary', False)
    allow_submitted_evidence = not generate_summary
    error = _check_writable(overlay, record, definition or {},
                            allow_submitted_evidence=allow_submitted_evidence)
    if error is not None:
        return error
    try:
        review_context = build_review_context(definition, request_answers(request, options))
    except ValueError as exc:
        return JsonResponse({'detail': str(exc)}, status=400)
    review_context_hash = context_fingerprint(review_context)
    if (overlay.meeting_intelligence or {}).get('actualSession'):
        from coach_api.review_rescheduling import archived_claim
        try:
            archived = (bound_session(record, overlay=overlay) is None
                        and archived_claim(record, overlay.meeting_intelligence['actualSession']))
        except BoundSessionConflict:
            archived = None
        if not archived:
            return JsonResponse({'detail': 'This historical Review has an immutable Actual Session claim. '
                             'Its schema and evidence need a controlled retirement before a meeting-wide refresh.',
                             'code': 'LEGACY_SESSION_CLAIM_REQUIRES_REVIEW'}, status=409)
    basis = _check_basis(overlay, record)
    meeting_end = _meeting_end(record)
    if not meeting_end:
        return JsonResponse({'detail': 'The meeting needs a scheduled date and time before checking the session.'}, status=409)
    from coach_api.migrated_session_scope import attendance_reports_for_refresh, snapshot_version, validate_attendance_response
    previous = stored_coach_meeting_snapshot(record)
    expected_version = snapshot_version(previous)
    saved_generation = None
    if generate_summary:
        saved_generation = _saved_generation_context(
            record, previous, stored_coach_meeting_transcript_for_summary)
    from coach_api.actual_session_resolution import review_meeting_target
    from coach_api.migrated_session_scope import (meeting_artifacts, meeting_reports,
                                         reconcile_meeting_reports)
    target = None
    if saved_generation:
        # A verified saved transcript is sufficient for generation. Avoid all
        # Graph target resolution and resource refresh on this path.
        previous = saved_generation['snapshot']
        snapshot = dict(previous)
        snapshot['errors'] = []
        snapshot['resourceErrors'] = {}
        snapshot['partial'] = False
        error, status_code = None, 200
    else:
        snapshot, error, status_code, target = fetch_verified_review_resources(record)
    if error:
        code = error.get('code')
        if code == 'coach_online_meeting_unresolved':
            error = {**error, 'detail': 'Microsoft did not return a matching online meeting. Check the organizer, meeting association and access configuration.'}
            code = 'GRAPH_MEETING_UNRESOLVED'
        elif error.get('stage') != 'meeting-target':
            code = 'GRAPH_PERMISSION_ERROR' if status_code == 403 else 'MEETING_NOT_FOUND' if status_code == 409 else 'GRAPH_FETCH_FAILED'
        response = JsonResponse({**error, 'code': code}, status=status_code)
        if error.get('retryAfterSeconds') is not None:
            response['Retry-After'] = str(error['retryAfterSeconds'])
        return response
    from coach_api.imported_review_start import has_start_evidence, start_locked
    errors = list(snapshot.get('errors') or [])
    if target is None and not saved_generation:
        return JsonResponse({'detail': 'The linked Teams meeting identity is unavailable.',
                             'code': 'MEETING_TARGET_UNVERIFIED'}, status=409)
    meeting_id = saved_generation['meeting_id'] if saved_generation else target.online_meeting_id
    if saved_generation:
        selected_fresh = saved_generation['selected']['artifacts']
        selected_reports = saved_generation['selected']['attendanceReports']
        media_error = report_error = None
    else:
        selected_fresh, media_error = meeting_artifacts(record, snapshot, meeting_id,
            trusted_fetch=True)
        selected_reports, report_error = meeting_reports(snapshot,
            meeting_id=meeting_id, graph_event_id=record.graph_event_id)
    if media_error:
        errors.append('Some Teams resources had conflicting meeting identity and were skipped.')
    if report_error:
        errors.append('Some Teams attendance reports were incomplete and were skipped.')
    from coach_api.migrated_session_scope import booking_fingerprint
    stamp_review_resources(record, snapshot, meeting_id, selected_fresh, selected_reports)
    snapshot['partial'] = bool(snapshot.get('partial') or media_error or report_error)
    session = None  # Historical booked AI checks retain their existing contract.

    # Cached rows belong to this verified meeting only when a previous scoped
    # Graph fetch stamped the same provider meeting and calendar event.
    fresh = set() if saved_generation else {
        (row.get('artifact_type'), row.get('graph_artifact_id')) for row in snapshot['artifacts']}
    if saved_generation:
        cache_source = previous
    else:
        cache_source = {**previous, 'artifacts': [row for row in previous.get('artifacts', [])
            if row.get('artifact_type') != 'transcript'
            or (not generate_summary
                or (row.get('metadata') or {}).get('_lms_booking_fingerprint') == booking_fingerprint(record))]}
    cached = [row for row in cache_source.get('artifacts', [])
              if (row.get('metadata') or {}).get('_lms_graph_event_id') == record.graph_event_id
              and (row.get('metadata') or {}).get('_lms_verified_online_meeting_id') == meeting_id
              and (row.get('artifact_type'), row.get('graph_artifact_id')) not in fresh]
    if saved_generation:
        old_reports, old_report_error = [], None
    else:
        # Check Session keeps its established verified-report reconciliation;
        # booking fingerprints gate saved-text reuse, not attendance refresh.
        old_reports, old_report_error = meeting_reports(previous,
            meeting_id=meeting_id, graph_event_id=record.graph_event_id,
            require_verified=True)
    if old_report_error:
        return JsonResponse({'detail': 'Saved attendance evidence is inconsistent. Retry or ask support to inspect it.',
                             'code': 'ATTENDANCE_REPORT_AMBIGUOUS'}, status=409)
    reports, reduced_reports = reconcile_meeting_reports(old_reports, snapshot['attendanceReports'])
    if not saved_generation:
        refreshed_report_ids = {row.get('id') for row in snapshot['attendanceReports'] if row.get('id')}
        reports = [{**row, '_lms_booking_fingerprint': booking_fingerprint(record)}
                   if row.get('id') in refreshed_report_ids else row for row in reports]
    if reduced_reports:
        errors.append('A Teams attendance report had less evidence than its saved copy; the saved copy was kept.')
        snapshot['partial'] = True
    selected = (saved_generation['selected'] if saved_generation else
        scope_snapshot(record, {**snapshot, 'artifacts': [*cached, *snapshot['artifacts']],
                                'attendanceReports': reports},
                       meeting_scoped=True, meeting_id=meeting_id))
    if reports and not snapshot['attendanceReports'] and reports == previous.get('attendanceReports'):
        selected['attendanceTracker'] = previous.get('attendanceTracker') or selected['attendanceTracker']
    if selected['selectionError']:
        errors.append('Some saved Teams evidence had conflicting identity and was skipped.')
    transcript_rows = [row for row in selected['artifacts'] if row.get('artifact_type') == 'transcript']
    transcript_ids = sorted({row['graph_artifact_id'] for row in transcript_rows})
    prior_transcripts = {row.get('graph_artifact_id') for row in previous.get('artifacts', [])
                         if row.get('artifact_type') == 'transcript'}
    # The stored snapshot reader returns artifact metadata, not transcript
    # bodies. Re-upserting a cached row would replace its saved text with an
    # empty value. The same applies to fresh metadata whose body is missing.
    # Existing rows stay in SQL; only a complete fresh body can replace one.
    persistable = [{**row, 'metadata': {**(row.get('metadata') or {}), '_lms_graph_event_id': record.graph_event_id}}
                   for row in selected['artifacts']
                   if (row.get('artifact_type'), row.get('graph_artifact_id')) in fresh
                   and not row.get('transcript_fetch_error')
                   and not (row.get('artifact_type') == 'transcript'
                            and row.get('graph_artifact_id') in prior_transcripts
                            and (not row.get('transcript_text') or not row.get('transcript_vtt')))]
    token = None
    outdated_summary = False
    try:
        # All writers use learner -> calendar -> overlay. No provider I/O here.
        with transaction.atomic():
            locked, current_record, error = _checked_lock(
                request, review_id, basis, allow_submitted_evidence=allow_submitted_evidence)
            if error is not None:
                return error
            if saved_generation:
                current_saved = _saved_generation_context(
                    current_record, stored_coach_meeting_snapshot(current_record),
                    stored_coach_meeting_transcript_for_summary)
                if (not current_saved
                        or current_saved['transcript_ids'] != saved_generation['transcript_ids']
                        or current_saved['transcript'].get('artifactId') != saved_generation['transcript'].get('artifactId')
                        or current_saved['transcript'].get('text') != saved_generation['transcript'].get('text')):
                    return JsonResponse({'detail': 'The saved transcript changed during generation. Retry Check Session.',
                                         'code': 'SUMMARY_SUPERSEDED'}, status=409)
                saved_generation = current_saved
                snapshot = dict(current_saved['snapshot'])
                selected = current_saved['selected']
                reports = selected['attendanceReports']
                transcript = current_saved['transcript']
                saved_snapshot = current_saved['snapshot']
                saved_selection = current_saved['selected']
                storage = saved_snapshot.get('storage') or {}
            else:
                storage = persist_coach_meeting_snapshots(current_record, artifacts=persistable,
                    attendance_reports=selected['attendanceReports'], attendance_tracker=selected['attendanceTracker'],
                    imported_refresh={'snapshot': {**snapshot, 'artifacts': persistable,
                                                   'attendanceReports': selected['attendanceReports']},
                        'expected_version': expected_version,
                        'preserve_existing': True, 'start_review': False,
                        'context': {'overlayId': locked.pk}, 'meeting_id': meeting_id})
            if not storage.get('stored'):
                if storage.get('reason') in {'snapshot_superseded', 'snapshot_context_changed'}:
                    return JsonResponse({'detail': 'Meeting evidence changed during Check Session. Retry the check.',
                                         'code': 'BOOKING_CONFLICT'}, status=409)
                return JsonResponse({'detail': 'Teams snapshot storage is unavailable.', 'code': 'SNAPSHOT_STORAGE_UNAVAILABLE'}, status=503)
            if not saved_generation and locked.status in SCHEDULED_WORK_STATUSES and has_start_evidence(current_record, snapshot, meeting_id=meeting_id) and start_locked(
                    locked, current_record, 'MCM' if current_record.event_type == 'mcr' else 'PR'):
                # Our own status-only transition is now the basis. All other
                # booking/template changes still invalidate the provider wait.
                basis = _check_basis(locked, current_record)
                record.status = current_record.status
            if not saved_generation:
                transcript = stored_coach_meeting_transcript_for_summary(current_record, artifact_ids=transcript_ids)
            # A successful segment does not establish that the whole selected
            # call is available. A complete, same-event stored copy may recover
            # an individual content failure; a failed collection cannot prove
            # that all current segments were even listed.
            stored_ids = set((transcript or {}).get('artifactId', '').split(',')) - {''}
            incomplete = bool((snapshot.get('resourceErrors') or {}).get('transcripts')) or (
                bool(transcript_ids) and stored_ids != set(transcript_ids))
            if transcript_ids and not saved_generation:
                # A metadata-only provider result cannot silently substitute
                # old text for the current selected segment and trigger AI.
                incomplete = incomplete or any(
                    row.get('artifact_type') == 'transcript'
                    and row.get('graph_artifact_id') in transcript_ids
                    and (not row.get('transcript_text') or not row.get('transcript_vtt'))
                    for row in snapshot.get('artifacts', []))
                # Text is read by artifact ID. Recheck its saved meeting/event
                # metadata before treating it as this Review's content.
                saved_snapshot = _snapshot_for_booking(current_record,
                    stored_coach_meeting_snapshot(current_record))
                saved_selection = stored_transcript_selection(current_record,
                    saved_snapshot, meeting_scoped=True,
                    meeting_id=meeting_id)
                if (saved_selection['code'] is not None or not stored_ids
                        or not stored_ids <= set(saved_selection['artifactIds'])
                        or not stored_ids <= set(transcript_ids)
                        or not (transcript or {}).get('text', '').strip()):
                    transcript = None
                incomplete = incomplete or set(saved_selection['artifactIds']) != set(transcript_ids)
            if incomplete and not transcript:
                errors.append('The Teams transcript has no readable, verified saved text yet. Retry Check Session or upload a transcript. Your saved answer is unchanged.')
            elif incomplete:
                errors.append('Some Teams transcript segments were unavailable. The summary uses verified saved text and is provisional.')
            resource_state = _resource_state(current_record, snapshot, selected, reports, transcript, errors, incomplete,
                                             timezone.now(), meeting_scoped=True)
            provisional = (incomplete or bool(selected['selectionError'])
                           or not _single_call_ended(transcript_rows, reports, timezone.now()))
            if not generate_summary:
                state = dict(locked.meeting_intelligence or {})
                preserve_original(state)
                state.update(resource_state)
                if not transcript and not state.get('summary') and (
                        (state.get('summaryGeneration') or {}).get('status') == 'failed'
                        or state.get('summaryStatus') == 'failed'):
                    state['summaryGeneration'] = {'status': 'unavailable', 'source': 'teams'}
                locked.meeting_intelligence = state
                locked.save(update_fields=['meeting_intelligence', 'updated_at'])
                return _response(locked, current_record, errors=errors, status=207 if errors else 200)
            if not transcript:
                # Resource refresh remains useful without readable content, but
                # never claims a generation lease or changes formal answers.
                state = dict(locked.meeting_intelligence or {})
                preserve_original(state)
                if not state.get('summary'):
                    resource_state['summaryStatus'] = 'unavailable'
                state.update(resource_state)
                if not state.get('summary'):
                    state['summaryGeneration'] = {'status': 'unavailable', 'source': 'teams'}
                populate_answer(locked, state, '')
                locked.meeting_intelligence = state
                locked.save(update_fields=['meeting_intelligence', 'updated_at'])
                return _response(locked, current_record, errors=errors, status=207 if errors else 200)
            saved_scope = (saved_selection if saved_generation else
                scope_snapshot(current_record, saved_snapshot, meeting_scoped=True,
                               meeting_id=meeting_id))
            if saved_scope['selectionError'] or not stored_ids <= {
                    row.get('graph_artifact_id') for row in saved_scope['artifacts']
                    if row.get('artifact_type') == 'transcript'}:
                transcript = None
                return JsonResponse({'detail': 'The saved transcript scope changed. Retry Check Session.',
                                     'code': 'SUMMARY_SUPERSEDED'}, status=409)
            prior_state = locked.meeting_intelligence or {}
            prior_summary_matches = bool(prior_state.get('summary')
                and (prior_state.get('summaryStatus') == 'edited'
                     or prior_state.get('reviewContextHash') == review_context_hash)
                and prior_state.get('source') != 'upload'
                and summary_matches_session(prior_state, current_record, transcript))
            outdated_summary = bool(prior_state.get('summary')
                and prior_state.get('source') != 'upload' and not prior_summary_matches)
            # An unchanged, verified Teams suggestion is the cache. A changed
            # source (IDs, text hash, or booking provenance) needs a new lease,
            # even though an older suggestion is still stored for history.
            if not prior_summary_matches:
                try:
                    token = claim(locked)
                except SummaryInProgress as exc:
                    return JsonResponse({'detail': str(exc), 'code': 'SUMMARY_IN_PROGRESS'}, status=409)

        generated, generation_error = None, None
        if token:
            try:
                generated = openai_meeting_summary(record, transcript['text'], review_context=review_context)
            except Exception as exc:
                generation_error = summary_generation_error(request, exc)

        with transaction.atomic():
            locked, current_record, error = _checked_lock(
                request, review_id, basis, allow_submitted_evidence=allow_submitted_evidence)
            if error is not None:
                return error
            if token and not owns(locked, token):
                return JsonResponse({'detail': 'A newer summary request replaced this attempt. Refresh the review.', 'code': 'SUMMARY_SUPERSEDED'}, status=409)
            if transcript:
                # The booking/lease can stay unchanged while a background writer
                # adds or corrects transcript segments. Compare current scoped
                # content, not the whole resource fingerprint (recordings can change).
                current_snapshot = stored_coach_meeting_snapshot(current_record)
                if saved_generation:
                    current_snapshot = _snapshot_for_booking(current_record, current_snapshot)
                elif generate_summary:
                    current_bound = _snapshot_for_booking(current_record, current_snapshot)
                    current_snapshot = {**current_snapshot, 'artifacts': [row for row in current_snapshot.get('artifacts', [])
                        if row.get('artifact_type') != 'transcript'] + [row for row in current_bound['artifacts']
                        if row.get('artifact_type') == 'transcript']}
                if saved_generation:
                    current_context = _saved_generation_context(current_record, current_snapshot,
                        stored_coach_meeting_transcript_for_summary)
                    current_selection = current_context['selected'] if current_context else {'selectionError': 'TRANSCRIPT_UNAVAILABLE', 'artifacts': []}
                    current_ids = set(current_context['transcript_ids']) if current_context else set()
                    current_transcript = current_context['transcript'] if current_context else None
                else:
                    current_selection = scope_snapshot(current_record, current_snapshot,
                        meeting_scoped=True, meeting_id=meeting_id)
                    current_ids = {row['graph_artifact_id'] for row in current_selection['artifacts']
                                   if row.get('artifact_type') == 'transcript' and row.get('graph_artifact_id')}
                    current_transcript = stored_coach_meeting_transcript_for_summary(current_record,
                        artifact_ids=sorted(current_ids))
                if (not current_transcript or not transcript
                        or current_selection['selectionError']
                        or current_ids != (set(saved_selection['artifactIds']) if not saved_generation else set(transcript_ids))
                        or _transcript_basis(current_selection['artifacts']) != _transcript_basis(saved_scope['artifacts'])
                        or current_transcript['artifactId'] != transcript['artifactId']
                        or current_transcript['text'] != transcript['text']):
                    return JsonResponse({'detail': 'The saved transcript changed during generation. Your answer is unchanged. Retry Check Session.',
                                         'code': 'SUMMARY_SUPERSEDED'}, status=409)
                if any(row.get('artifact_type') == 'recording' for row in current_selection['artifacts']):
                    resource_state['recordingStatus'] = 'available'
            state = dict(locked.meeting_intelligence or {})
            if token:
                state.pop('_summaryAttempt', None)
            preserve_original(state)
            codes = resource_state['errorCodes']
            if (state.get('summary') and state.get('source') != 'upload'
                    and not summary_matches_session(state, current_record, transcript)):
                codes.append('SUMMARY_SESSION_MISMATCH')
            state.update(resource_state)
            if generated:
                summary, model = generated
                state.update(summary=summary, summaryStatus='ready', generatedAt=timezone.now().isoformat(),
                    reviewContextHash=review_context_hash,
                    summaryProvisional=provisional,
                    generatedFromTranscript=True, transcriptArtifactId=transcript['artifactId'],
                    transcriptHash=hashlib.sha256(transcript['text'].encode('utf-8')).hexdigest(), model=model,
                    summaryError='', source='teams', eventKey=record.event_key, graphEventId=record.graph_event_id,
                    sessionProvenance=session_provenance(record),
                    generatedBy=locked.owner_email, transcriptTruncated=meeting_summary_transcript_excerpt(transcript['text'])[1])
                state.pop('summaryGeneration', None)
                preserve_original(state)
            elif generation_error:
                state.update(summaryStatus='failed', summaryError='AI summary generation failed. Check Session can retry.')
                codes.append('AI_SUMMARY_FAILED')
                if outdated_summary:
                    errors.append('The previous suggestion is out of date. Your saved answer is unchanged.')
            if (transcript and isinstance(state.get('summary'), dict) and state.get('summaryStatus') == 'ready'
                    and summary_matches_session(state, current_record, transcript)):
                if binding_state(locked, state).get('fieldKey'):
                    provenance = {key: state.get(key) for key in ('generatedAt', 'generatedBy', 'model', 'transcriptArtifactId', 'transcriptHash')}
                    provenance.update(source='teams', eventKey=state.get('eventKey') or record.event_key, graphEventId=state.get('graphEventId'),
                                      transcriptTruncated=bool(state.get('transcriptTruncated')),
                                      provisional=bool(state.get('summaryProvisional')))
                    result = apply_suggestion(locked, state, state['summary'], provenance)
                else:
                    result = populate_answer(locked, state, '')
            else:
                result = populate_answer(locked, state, '')
                if result.get('fieldKey') or generation_error or state.get('summaryGeneration'):
                    state['summaryGeneration'] = {'status': 'failed' if generation_error else 'unavailable', 'source': 'teams',
                        'attemptedAt': timezone.now().isoformat(), 'attemptedBy': locked.owner_email, 'bindingResult': result.get('status')}
                    if generation_error:
                        state['summaryGeneration']['error'] = generation_error
            locked.meeting_intelligence = state
            locked.save(update_fields=['meeting_intelligence', 'updated_at'] + (['answers'] if result.get('status') == 'populated' else []))
            return _response(locked, current_record, errors=errors, status=207 if errors else 200)
    finally:
        if token:
            release(overlay.pk, overlay.owner_email, token)
