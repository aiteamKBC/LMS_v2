"""Whether a Teams run is a session's delivery, which saved run stands, and the lifecycle state and issues of a session."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from curriculum_api.calendar_integrity.domain.integrity_vocabulary import (
    EVENT_PREMATURE_RUN,
    PREMATURE_CONFIRMED_GAP,
)
from curriculum_api.calendar_integrity.domain.meeting_values import as_utc, clean, iso


def run_precedes_session(occurrence, run_start, run_end=None):
    """Whether a Teams run finished before this session was due to start.

    Such a run -- somebody opening a freshly created link, a test call, a
    rehearsal -- is not this session's delivery, so it must not complete it or
    give it attendance. A run with no end yet is not judged here.
    """
    scheduled = as_utc((occurrence or {}).get('scheduled_start'))
    finished = as_utc(run_end) or None
    if scheduled is None or finished is None:
        return False
    started = as_utc(run_start)
    return finished <= scheduled and (started is None or started < scheduled)


# A run starting this long after the session's scheduled end is another day's
# use of the same link, not this session's delivery.
LATE_RUN_TOLERANCE = timedelta(hours=12)
# Somebody alone in the room for a few minutes is checking the link, not teaching.
TEST_OPEN_SECONDS = 5 * 60
RUN_BEFORE_SESSION = 'before_session'
RUN_AFTER_SESSION = 'after_session'
RUN_TEST_OPEN = 'test_open'


def run_not_delivery(occurrence, run_start, run_end, participants=None):
    """Why a finished Teams run is not this session's delivery, or '' when it is.

    Three shapes of the same link being opened for something else: the run
    finished before the session started (a fresh link being tried), it started
    long after the session ended (another day's use), or one person was in the
    room for a few minutes (a test open). None of them may complete the
    session, give it attendance or replace the run that delivered it.
    """
    if as_utc(run_end) is None:
        return ''  # an ongoing run is not judged
    if run_precedes_session(occurrence, run_start, run_end):
        return RUN_BEFORE_SESSION
    started, finished = as_utc(run_start), as_utc(run_end)
    scheduled_start = as_utc((occurrence or {}).get('scheduled_start'))
    scheduled_end = as_utc((occurrence or {}).get('scheduled_end')) or (
        scheduled_start + timedelta(hours=2) if scheduled_start else None)
    if started and scheduled_end and started >= scheduled_end + LATE_RUN_TOLERANCE:
        return RUN_AFTER_SESSION
    count = None if participants is None else int(participants or 0)
    if count is not None and count <= 1 and started and (finished - started).total_seconds() < TEST_OPEN_SECONDS:
        return RUN_TEST_OPEN
    return ''


def off_schedule_runs(row, events):
    """Teams calls on this session's link that were not this session, for the screens to say so.

    The attendance sync ignores a call that finished before the session, began
    long after it, or was one person checking the room, and logs it
    (``note_premature_run``). Teams still shows that call as the meeting having
    happened on its own day, so a person reading the LMS needs to see it too:
    when it was, against when the session is, and that it counts for nothing.

    Judged again against the session's CURRENT time -- a session moved onto
    the day of an earlier call would no longer have it ignored -- and one entry
    per call, however many workers logged it. A short test open is kept as it
    was judged, since the participant count is not in the log. Returns a list
    of ``{runStartUtc, runEndUtc, scheduledStartUtc, reason}``, oldest first.
    """
    number = int((row or {}).get('session_number') or 0)
    found, seen = [], set()
    for event in events or ():
        if event.get('event_type') != EVENT_PREMATURE_RUN or int(event.get('session_number') or 0) != number:
            continue
        if clean(event.get('live_session_id')) and clean(row.get('live_session_id')) and \
                clean(event.get('live_session_id')) != clean(row.get('live_session_id')):
            continue
        detail = event.get('detail') or {}
        start, end = as_utc(detail.get('runStart')), as_utc(detail.get('runEnd'))
        if end is None:
            continue
        logged = clean(detail.get('reason')) or RUN_BEFORE_SESSION
        reason = run_not_delivery(row, start, end) or (RUN_TEST_OPEN if logged == RUN_TEST_OPEN else '')
        key = (iso(start), iso(end))
        if not reason or key in seen:
            continue
        seen.add(key)
        found.append({'runStartUtc': iso(start), 'runEndUtc': iso(end),
                      'scheduledStartUtc': iso(row.get('scheduled_start')), 'reason': reason})
    return sorted(found, key=lambda item: item['runStartUtc'])


def stored_run_is_delivery(occurrence):
    """Whether the run already saved on a completed session stands as its delivery."""
    if clean((occurrence or {}).get('status')).lower() != 'completed':
        return False
    return not run_not_delivery(occurrence, occurrence.get('actual_start'), occurrence.get('actual_end'),
                                occurrence.get('participant_count'))


def run_replaces_stored(occurrence, report_id, run_start, run_end, participants):
    """Whether a delivery run should become the session's saved run.

    A session can have several qualifying runs (a reconnect, a second room).
    The saved run is the one that best evidences delivery -- most people, then
    longest -- so the order Microsoft lists reports in can never let a smaller
    run overwrite the real lesson. The same report always refreshes itself.
    """
    if clean((occurrence or {}).get('attendance_report_id')) == clean(report_id):
        return True
    if not stored_run_is_delivery(occurrence):
        return True
    stored_start, stored_end = as_utc(occurrence.get('actual_start')), as_utc(occurrence.get('actual_end'))
    stored_length = (stored_end - stored_start).total_seconds() if stored_start and stored_end else 0
    length = (as_utc(run_end) - as_utc(run_start)).total_seconds() if as_utc(run_start) and as_utc(run_end) else 0
    return (int(participants or 0), length) > (int(occurrence.get('participant_count') or 0), stored_length)


def completion_to_reopen(occurrence, now=None):
    """Whether a session saved as completed is in fact still to come.

    Only a session whose scheduled start is in the future and whose saved run
    is not its delivery qualifies. A past session is never reopened here: its
    real run replaces the test open on the next sync, and anything else is for
    Calendar health to show and a person to resolve.
    """
    now = now or datetime.now(timezone.utc)
    scheduled_start = as_utc((occurrence or {}).get('scheduled_start'))
    return (clean((occurrence or {}).get('status')).lower() == 'completed' and scheduled_start is not None
            and scheduled_start > now and not stored_run_is_delivery(occurrence))


def lifecycle_state(row, now=None):
    status = clean(row.get('status')).lower() or 'scheduled'
    now = now or datetime.now(timezone.utc)
    if status in ('cancelled', 'canceled'):
        return 'cancelled'
    if status == 'superseded':
        return 'not_in_plan'
    if status == 'completed':
        return 'completed'
    end = as_utc(row.get('scheduled_end'))
    if end and end < now:
        return 'scheduled_date_passed'
    return 'scheduled'


def lifecycle_issues(row, now=None):
    """Confirmed errors and insufficient-data notices about a session's status."""
    now = now or datetime.now(timezone.utc)
    issues = []
    if clean(row.get('status')).lower() != 'completed':
        return issues
    start = as_utc(row.get('scheduled_start'))
    actual_start = as_utc(row.get('actual_start'))
    actual_end = as_utc(row.get('actual_end'))
    if start and start > now:
        issues.append({'code': 'future_session_completed', 'severity': 'error', 'confirmed': True,
                       'message': 'This session is marked Completed but its scheduled start is still in the future.'})
    if start and actual_end and actual_end <= start:
        # A run hours or days before the session (a link being tried out) is
        # a confirmed error. A short run the same morning is common on sessions
        # that were then delivered -- the tutor testing the room -- so it is a
        # note to check, not a claim that the session never ran.
        early = start - actual_end > PREMATURE_CONFIRMED_GAP
        issues.append({'code': 'completed_before_start', 'severity': 'error' if early else 'warning', 'confirmed': early,
                       'message': 'This session was marked Completed from a Teams run that ended before its scheduled start.'
                       if early else 'The Teams run linked to this session ended shortly before its scheduled start. '
                                     'Check its attendance to confirm it was delivered.'})
    elif start and actual_start and not actual_end and actual_start < start - timedelta(hours=12):
        issues.append({'code': 'completion_timestamp_inconsistent', 'severity': 'warning', 'confirmed': False,
                       'message': 'The recorded run started well before this session was scheduled.'})
    if not clean(row.get('attendance_report_id')) and not actual_start:
        issues.append({'code': 'completion_evidence_missing', 'severity': 'warning', 'confirmed': False,
                       'message': 'This session is marked Completed but no Teams attendance run is linked to it.'})
    return issues
