"""Imported-review session-check state: which saved evidence belongs to the booking.

Moved from reviews/api/migrated_intelligence_views.py so the background review
job and the coach check share it without importing the HTTP layer. Bodies are
unchanged.
"""
from coach_api.reviews.infrastructure.migrated_session_scope import (
    current_reports, instant, meeting_reports, report_window,
)


def _has_ended_session(record, snapshot, now, *, session=None, meeting_scoped=False):
    """An ended report proves meeting-level completion, without mapping a media call."""
    reports = meeting_reports(snapshot)[0] if meeting_scoped else current_reports(record, snapshot, session=session)
    return any(report_window(report)[1] <= now for report in reports)


def _snapshot_for_booking(record, snapshot):
    """Keep only evidence stamped for this exact local booking revision."""
    from coach_api.migrated_session_scope import booking_fingerprint

    fingerprint = booking_fingerprint(record)
    artifacts = [row for row in snapshot.get('artifacts', [])
                 if isinstance(row, dict)
                 and isinstance(row.get('metadata'), dict)
                 and (row.get('metadata') or {}).get('_lms_graph_event_id') == record.graph_event_id
                 and (row.get('metadata') or {}).get('_lms_booking_fingerprint') == fingerprint]
    reports = [row for row in snapshot.get('attendanceReports', [])
               if isinstance(row, dict)
               and row.get('_lms_graph_event_id') == record.graph_event_id
               and row.get('_lms_booking_fingerprint') == fingerprint]
    return {**snapshot, 'artifacts': artifacts, 'attendanceReports': reports}


def _saved_generation_context(record, snapshot, transcript_reader):
    """Resolve saved text only when its trusted markers match this booking."""
    from coach_api.migrated_session_scope import scope_snapshot

    if not (snapshot.get('storage') or {}).get('stored'):
        return None
    bound = _snapshot_for_booking(record, snapshot)
    meeting_ids = {
        (row.get('metadata') or {}).get('_lms_verified_online_meeting_id')
        for row in bound['artifacts']
        if (row.get('metadata') or {}).get('_lms_verified_online_meeting_id')
    }
    meeting_ids.update(row.get('_lms_verified_online_meeting_id')
                       for row in bound['attendanceReports']
                       if row.get('_lms_verified_online_meeting_id'))
    if len(meeting_ids) != 1:
        return None
    meeting_id = next(iter(meeting_ids))
    selected = scope_snapshot(record, bound, meeting_scoped=True, meeting_id=meeting_id)
    if selected.get('selectionError'):
        return None
    transcript_ids = sorted({row.get('graph_artifact_id') for row in selected['artifacts']
                             if row.get('artifact_type') == 'transcript'
                             and row.get('graph_artifact_id')})
    if not transcript_ids:
        return None
    transcript = transcript_reader(record, artifact_ids=transcript_ids)
    returned_ids = transcript.get('artifactId') if isinstance(transcript, dict) else None
    if (not transcript or not str(transcript.get('text') or '').strip()
            or not isinstance(returned_ids, str) or not returned_ids
            or not set(returned_ids.split(',')) <= set(transcript_ids)):
        return None
    return {'snapshot': bound, 'selected': selected, 'meeting_id': meeting_id,
            'transcript_ids': transcript_ids, 'transcript': transcript}


def _outside_window_count(snapshot, selected):
    """Only timed, excluded candidates; no provider identifiers/content in diagnostics.

    Use the selector's result, including its report window and later same-call
    segments. Undated/ambiguous evidence is not labelled a booking-time mismatch.
    """
    accepted = {(row.get('artifact_type'), row.get('graph_artifact_id')) for row in selected['artifacts']}
    excluded = set()
    for row in snapshot['artifacts']:
        key = row.get('artifact_type'), row.get('graph_artifact_id')
        metadata = row.get('metadata') or {}
        first = instant(row.get('created_datetime') or metadata.get('createdDateTime'))
        last = instant(row.get('end_datetime') or metadata.get('endDateTime'))
        first, last = first or last, last or first
        if key not in accepted and first and last >= first:
            excluded.add(key)
    return len(excluded)


def _resource_state(record, snapshot, selected, reports, transcript, errors, incomplete, now, *, session=None,
                    meeting_scoped=False):
    failures = snapshot.get('resourceErrors') or {}
    attendance_failed = any('attendance' in message.lower() for message in errors)
    fetch_failed = any('transcript' in message.lower() for message in errors)
    gone = not transcript and any(' 410 ' in f" {row.get('transcript_fetch_error', '')} " for row in selected['artifacts'])
    ended = _has_ended_session(record, {'attendanceReports': reports}, now, session=session,
                               meeting_scoped=meeting_scoped)
    # A booked end is only a plan. It cannot establish that the selected call
    # has ended, including when a Review reused its meeting on another day.
    end_status = 'attendance-confirmed' if ended else 'pending'
    outside = _outside_window_count(snapshot, selected)
    codes = ['ATTENDANCE_NOT_AVAILABLE'] if attendance_failed else []
    if incomplete:
        codes.append('TRANSCRIPT_INCOMPLETE')
    if not transcript:
        codes.append('TRANSCRIPT_UNAVAILABLE' if gone else 'TRANSCRIPT_FETCH_FAILED' if fetch_failed else 'TRANSCRIPT_PENDING')
    elif fetch_failed:
        codes.append('TRANSCRIPT_FETCH_FAILED')
    if failures.get('recordings'):
        codes.append('RECORDING_INCOMPLETE' if failures['recordings'] == 'incomplete' else 'RECORDING_FETCH_FAILED')
    if outside:
        codes.append('EVIDENCE_OUTSIDE_BOOKED_WINDOW')
    return dict(lastCheckedAt=now.isoformat(), meetingEndStatus=end_status,
        meetingEndCode='MEETING_END_PENDING' if end_status == 'pending' else None,
        evidenceOutsideBookedWindow=outside, resourceErrors=failures, errorCodes=codes,
        attendanceStatus='available' if reports else 'fetch-failed' if attendance_failed else 'pending',
        recordingStatus='available' if any(row.get('artifact_type') == 'recording' for row in selected['artifacts']) else
            'incomplete' if failures.get('recordings') == 'incomplete' else 'fetch-failed' if failures.get('recordings') else 'pending',
        transcriptStatus='unavailable' if gone and not transcript else 'incomplete' if incomplete else
            'available' if transcript else 'fetch-failed' if fetch_failed else 'pending')


def stamp_review_resources(record, snapshot, meeting_id, artifacts, reports):
    from coach_api.migrated_session_scope import booking_fingerprint

    markers = {'_lms_graph_event_id': record.graph_event_id, '_lms_verified_online_meeting_id': meeting_id,
               '_lms_booking_fingerprint': booking_fingerprint(record)}
    snapshot['artifacts'] = [{**row, 'metadata': {**(row.get('metadata') or {}), **markers}} for row in artifacts]
    snapshot['attendanceReports'] = [{**row, **markers} for row in reports]
