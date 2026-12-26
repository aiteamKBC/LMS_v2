"""Log entries the attendance sync writes: ignored runs, reopened sessions and completions."""
from __future__ import annotations

from curriculum_api.calendar_integrity.domain.integrity_vocabulary import (
    EVENT_COMPLETED,
    EVENT_PREMATURE_RUN,
    EVENT_REOPENED,
)
from curriculum_api.calendar_integrity.domain.meeting_values import clean, iso
from curriculum_api.calendar_integrity.domain.run_judgement import RUN_BEFORE_SESSION
from curriculum_api.calendar_integrity.infrastructure.integrity_log import record_event


_NOTED_PREMATURE = set()


def note_premature_run(series, occurrence, report_id, run_start, run_end, job_id='', reason=RUN_BEFORE_SESSION):
    """Log, once per process, that a Teams run was not used to complete a session."""
    key = (clean(occurrence.get('id')), clean(report_id))
    if key in _NOTED_PREMATURE:
        return
    _NOTED_PREMATURE.add(key)
    record_event(clean(series.get('id')), EVENT_PREMATURE_RUN, session_number=occurrence.get('session_number'),
                 module_catalogue_id=clean(series.get('module_catalogue_id')), job_id=job_id,
                 trigger='Teams attendance sync', outcome='ignored',
                 detail={'scheduledStart': iso(occurrence.get('scheduled_start')), 'runStart': iso(run_start),
                         'runEnd': iso(run_end), 'statusKept': clean(occurrence.get('status')), 'reason': reason})


def note_reopened_by_sync(series, occurrence, job_id=''):
    """Log the sync putting a not-yet-delivered session back to Scheduled, with what it held before."""
    record_event(clean(series.get('id')), EVENT_REOPENED, session_number=occurrence.get('session_number'),
                 module_catalogue_id=clean(series.get('module_catalogue_id')), job_id=job_id,
                 trigger='Teams attendance sync',
                 detail={'statusBefore': clean(occurrence.get('status')), 'statusAfter': 'scheduled',
                         'scheduledStart': iso(occurrence.get('scheduled_start')),
                         'actualStart': iso(occurrence.get('actual_start')), 'actualEnd': iso(occurrence.get('actual_end')),
                         'attendanceReportId': clean(occurrence.get('attendance_report_id')),
                         'participantCount': occurrence.get('participant_count'),
                         'reason': 'The saved run was a test open before this session; its attendance rows are kept.'})


def note_completion(series, occurrence, report_id, run_start, run_end, job_id=''):
    """Log the transition to Completed with the run that proved it and who started the sync."""
    record_event(clean(series.get('id')), EVENT_COMPLETED, session_number=occurrence.get('session_number'),
                 module_catalogue_id=clean(series.get('module_catalogue_id')), job_id=job_id,
                 trigger='Teams attendance sync',
                 detail={'statusBefore': clean(occurrence.get('status')) or 'scheduled', 'statusAfter': 'completed',
                         'scheduledStart': iso(occurrence.get('scheduled_start')), 'runStart': iso(run_start),
                         'runEnd': iso(run_end), 'evidence': 'teams_attendance_report'})
