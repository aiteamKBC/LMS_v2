"""Read-only PR/MCM scope for Team IQA and current video evidence."""
from datetime import datetime

from .hub_detail import assessment, current_analyses
from .hub_sources import MISSED, UK, inventory
from .video.moments import PR_MCM_START_DAY as START_DAY
from .video.core import digest


def transcript_clock(session_id, ref, revision, correlation):
    """Bind passage times to one transcript revision and its recording timeline."""
    if not (ref and revision and revision.tzinfo and correlation):
        return None
    return digest(session_id, ref, revision.timestamp(), correlation)


def eligible(row):
    start = row.get('actual_start_at')
    return bool(row.get('lms') and row.get('uniqueMeeting') and row.get('ended')
                and row.get('block') != MISSED and start and start.tzinfo
                and START_DAY <= start.astimezone(UK).date() <= datetime.now(UK).date())


def current_reports(rows, *, session_id=None):
    """Match the current rubric and source revision, never a legacy overall score."""
    wanted = {str(r['sid']): r for r in rows}
    if not wanted:
        return {}
    jobs = current_analyses(session_id)
    verified = {}
    for session in inventory(session_id):
        key = session.get('id')
        source = wanted.get(key)
        if not source or not eligible(session):
            continue
        if (str(source['meeting_id']) != session['meeting_id']
                or source['learner_key'] != session['lms']['learner_key']
                or source['component_type'] != session['component_type']
                or source['actual'] != session['date']):
            continue
        answers = assessment(session, jobs)['answers']
        if answers:
            verified[key] = answers
    return verified
