"""Which resolutions apply to a session, the preview token, the replacement transaction id and what an action will and will not do."""
from __future__ import annotations

import hashlib
import json

from curriculum_api.calendar_integrity.domain.integrity_vocabulary import (
    ACTION_INTENTIONAL,
    ACTION_KEEP,
    ACTION_LABELS,
    ACTION_REASSOCIATE,
    ACTION_RECHECK,
    ACTION_REOPEN,
    ACTION_REPLACE,
    INTEGRITY_CONFLICT,
    INTEGRITY_MISSING,
    MEETING_ADDITIONAL,
    MEMBERSHIP_CANCELLED,
)
from curriculum_api.calendar_integrity.domain.meeting_values import clean, iso, join_ref, minute_key


def resolution_options(session, evidence=None):
    """Which actions apply to this session, each with whether it may run now and why not."""
    options = []
    if session['membership'] == MEMBERSHIP_CANCELLED or session['meetingType'] == MEETING_ADDITIONAL:
        return options
    if session['integrity'] == INTEGRITY_CONFLICT:
        options += [ACTION_KEEP, ACTION_INTENTIONAL, ACTION_REASSOCIATE]
    elif session['integrity'] == INTEGRITY_MISSING:
        options += [ACTION_RECHECK, ACTION_KEEP, ACTION_REPLACE]
    if any(issue['code'] in ('completed_before_start', 'future_session_completed') for issue in session['lifecycleIssues']):
        options.append(ACTION_REOPEN)
    return [{'action': action, 'label': ACTION_LABELS[action], 'readOnly': action == ACTION_RECHECK} for action in options]


def preview_token(row, action):
    """Binds a confirmation to the exact state it was previewed against."""
    material = json.dumps([clean(row.get('id')), clean(row.get('status')), clean(row.get('graph_event_id')),
                           join_ref(row.get('join_url')), clean(row.get('online_meeting_id')),
                           iso(row.get('scheduled_start')), iso(row.get('scheduled_end')), action])
    return hashlib.sha256(material.encode('utf-8')).hexdigest()[:32]


def replacement_transaction_id(live_session_id, row):
    """Deterministic, so Microsoft de-duplicates a retried create of the same replacement."""
    seed = f'lms-replacement:{clean(live_session_id)}:{int(row.get("session_number") or 0)}:{minute_key(row.get("scheduled_start"))}'
    return hashlib.sha256(seed.encode('utf-8')).hexdigest()


def build_preview(action, session, row, series, evidence):
    """What an action will and will not do. Pure; every claim here is tested."""
    has_evidence = bool(evidence.get('attendanceRecords') or evidence.get('recordings') or evidence.get('transcripts')
                        or clean(row.get('attendance_report_id')))
    blocked = ''
    changes, unchanged, follow_up = [], [], []
    microsoft = {'creates': False, 'updates': False, 'cancels': False, 'reads': False, 'mayEmail': False}
    lms_email = False
    allowed = {item['action'] for item in resolution_options(session)}
    if action not in allowed:
        blocked = 'This action does not apply to this session in its current state.'
    if action == ACTION_KEEP:
        changes.append('Records that this arrangement was reviewed and kept.')
        unchanged += ['Both meeting links', 'Every Microsoft event and invitation', 'Attendance, recordings and transcripts']
    elif action == ACTION_INTENTIONAL:
        microsoft['reads'] = True
        changes.append('Reads the separate meeting from Microsoft to confirm it exists and is not cancelled, then records '
                       'it as an intentional separate meeting for this session.')
        unchanged += ['Both meeting links', 'Every Microsoft event and invitation', 'Attendance, recordings and transcripts']
    elif action == ACTION_REASSOCIATE:
        microsoft['reads'] = True
        changes.append("Points this LMS session at the module's main recurring meeting, once Microsoft confirms the "
                       'recurring series has an occurrence on this date.')
        unchanged += ['The separate meeting stays on Teams: nothing is cancelled', 'Outlook invitations people hold']
        follow_up += ['People who saved the separate meeting’s link may still use it.',
                      'If the separate meeting should go, cancel it in Teams yourself; Microsoft will email its invitees.']
        if has_evidence:
            blocked = ('Attendance, a recording or a transcript is already linked to this session’s current meeting. '
                       'Reassociating would separate that evidence from future syncs, so it is blocked.')
    elif action == ACTION_REPLACE:
        microsoft.update(reads=True, creates=True, mayEmail=True)
        changes += ['Checks Microsoft that the occurrence is still missing and that no separate meeting already exists.',
                    'Creates ONE separate Teams meeting for this session with its own, different join link, '
                    'with the module’s invited people and meeting options.',
                    'Points this LMS session at the new meeting.']
        unchanged += ['The recurring series and every other session', 'No meeting is cancelled']
        follow_up += ['Microsoft may send an invitation for the new meeting to everyone on it. The LMS cannot '
                      'guarantee it stays silent.',
                      'People who use the main series link on this date will not reach the new meeting. Tell learners '
                      'which link to use.']
        if not clean(series.get('organizer_email')) or not clean(series.get('graph_event_id')):
            blocked = 'This calendar is missing its organiser or event identity.'
    elif action == ACTION_REOPEN:
        changes.append('Sets this session back to Scheduled.')
        unchanged += ['Attendance records, recordings and transcripts stay where they are',
                      'Every Microsoft event and invitation']
        follow_up.append('A later sync will not complete it again from a Teams run that ended before its start.')
    elif action == ACTION_RECHECK:
        microsoft['reads'] = True
        changes.append('Reads the recurring series from Microsoft and reports whether this occurrence is there now.')
        unchanged.append('Everything: this check only reads.')
    return {
        'action': action,
        'label': ACTION_LABELS.get(action, action),
        'sessionNumber': int(row.get('session_number') or 0),
        'changes': changes,
        'unchanged': unchanged,
        'followUp': follow_up,
        'microsoft': microsoft,
        'lmsEmail': lms_email,
        'blocked': blocked,
        'requiresConfirmation': action != ACTION_RECHECK,
        'previewToken': preview_token(row, action),
    }


class ResolutionRefused(Exception):
    def __init__(self, message, status=409, **extra):
        super().__init__(message)
        self.status = status
        self.extra = extra
