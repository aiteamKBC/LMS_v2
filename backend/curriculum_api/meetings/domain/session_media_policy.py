"""Pure association/visibility rules for archived session media."""
import json
import re
import uuid

from ...session_results_policy import instant


def artifact_metadata(row):
    value = row.get('metadata')
    if isinstance(value, dict):
        return value
    try:
        value = json.loads(value or '{}')
        return value if isinstance(value, dict) else {}
    except (ValueError, TypeError):
        return {}


def retained_occurrence_copy(row):
    """A worker-retired wrong-week copy keeps its archive and historical URL."""
    value = artifact_metadata(row).get('lmsRetainedDuplicate')
    return (isinstance(value, dict) and type(value.get('version')) is int and value['version'] == 1
            and isinstance(value.get('targetOccurrenceId'), str) and bool(value['targetOccurrenceId'])
            and value['targetOccurrenceId'] != row.get('occurrence_id'))


def active_artifacts(rows):
    return [row for row in rows if not retained_occurrence_copy(row)]


def recordings_for_transcript(transcript, recordings):
    """Prefer Graph's explicit correlation; never pair by list order or title."""
    correlation = transcript.get('content_correlation_id')
    if correlation:
        matches = [row for row in recordings if row.get('content_correlation_id') == correlation]
        if matches:
            return matches
        recordings = [row for row in recordings if not row.get('content_correlation_id')]
    call = transcript.get('call_id')
    if not call:
        return []
    matches = [row for row in recordings if row.get('call_id') == call]
    start, end = instant(transcript.get('created_datetime')), instant(transcript.get('end_datetime'))
    if start and end:
        return [row for row in matches
                if instant(row.get('created_datetime')) and instant(row.get('end_datetime'))
                and instant(row['created_datetime']) < end and instant(row['end_datetime']) > start]
    return matches if len(matches) == 1 else []


def hidden_artifact_ids(artifacts):
    recordings = [row for row in artifacts if row['artifact_type'] == 'recording']
    hidden = {row['id'] for row in recordings if artifact_metadata(row).get('lmsHiddenFromLearners') is True}
    excluded = {row['id'] for row in recordings if teaching_exclusion(row)}
    if not hidden:
        return excluded
    for row in artifacts:
        if row['artifact_type'] != 'transcript':
            continue
        matches = recordings_for_transcript(row, recordings)
        # An unassociated transcript might disclose the hidden recording's speech.
        if not matches or any(recording['id'] in hidden for recording in matches):
            hidden.add(row['id'])
    return hidden | excluded


def prelecture_artifact(row):
    """Only the worker's explicit reviewed projection excludes an opening.

    This does not hide a shared transcript, alter its association or mistake
    every short/failed recording for an excluded lecture part.
    """
    return teaching_exclusion(row) == 'before_verified_teaching'


def teaching_exclusion(row):
    """Expose only recognised worker projections, without trusting a failed status."""
    value = artifact_metadata(row).get('lmsBunnyRecording')
    if (not isinstance(value, dict) or value.get('state') != 'excluded' or value.get('videoId')
            or value.get('teachingExclusion') not in ('before_verified_teaching', 'cancellation_notice')
            or not re.fullmatch('[a-f0-9]{64}', str(value.get('sourceSha256', '')))):
        return None
    try:
        uuid.UUID(str(value.get('importId', '')))
    except (ValueError, TypeError, AttributeError):
        return None
    return value['teachingExclusion']


def transcript_timing_ready(artifact):
    timeline = artifact_metadata(artifact).get('lmsTranscriptTimeline')
    return isinstance(timeline, dict) and timeline.get('version') == 1 and isinstance(timeline.get('cues'), list)


def recording_transcript_links(recording, artifacts):
    artifacts = active_artifacts(artifacts)
    recordings = [row for row in artifacts if row['artifact_type'] == 'recording']
    links = []
    recording_start = instant(recording.get('created_datetime'))
    for transcript in artifacts:
        if transcript['artifact_type'] != 'transcript':
            continue
        if not any(row['id'] == recording['id'] for row in recordings_for_transcript(transcript, recordings)):
            continue
        transcript_start = instant(transcript.get('created_datetime'))
        links.append({'id': transcript['id'], 'timingReady': transcript_timing_ready(transcript),
                      'offsetSeconds': (transcript_start - recording_start).total_seconds()
                      if transcript_start and recording_start else None})
    return links
