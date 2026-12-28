"""One evidence reader shared by the drawer, downloads and keyword checks."""
import logging
from django.db import DatabaseError
from coach_api.recordings.infrastructure.recordings_saved_evidence import saved_evidence as source_evidence
from coach_api.recordings_transcripts import local_transcript, cached_microsoft_transcript, microsoft_transcript
from coach_api.recordings.application.recordings_parts import merge_transcripts
from coach_api.review_meeting_evidence import saved_linked_transcript

log = logging.getLogger("coach_api.recordings_evidence")


def saved_evidence(record, job, *, learner_ids=None, part='all'):
    data = source_evidence(record, job, learner_ids=learner_ids, part=part)
    if part == 'attendance' or data['transcript']:
        return data
    try:
        from coach_api.recordings_bunny import saved_transcript
        transcript = local_transcript(record) or saved_transcript(record, job) or cached_microsoft_transcript(record, job)
    except (DatabaseError, ValueError):
        log.warning('Local coaching transcript could not be read.')
        try:
            transcript = saved_transcript(record, job) or cached_microsoft_transcript(record, job)
        except (DatabaseError, ValueError):
            transcript = cached_microsoft_transcript(record, job)
    if not transcript:
        try:
            transcript = saved_linked_transcript(record)
        except (DatabaseError, ValueError):
            log.warning('Attached Teams transcript could not be read.')
    return {**data, 'state': 'matched', 'analysisState': data['state'], 'transcript': transcript} if transcript else data


def check_microsoft_transcript(record, job, data):
    value = microsoft_transcript(record, job)
    transcript=merge_transcripts(data['transcript'],value['transcript'])
    return {**data, **({'state': 'matched', 'analysisState': data.get('analysisState', data['state']),
        'transcript': transcript} if transcript else {}),
        'transcriptCheck': {key: value[key] for key in ('state', 'code')}}
