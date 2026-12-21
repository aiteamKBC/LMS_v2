"""Project saved Coach identity links onto a meeting's attendance (pure, no I/O)."""
import hashlib
import json
import math
from copy import deepcopy
from datetime import datetime


class LinkConflict(ValueError):
    pass


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), default=str).encode()).hexdigest()


def session_key(record, attendance):
    # Reused Teams URLs and a replacement booking must never inherit a correction.
    return digest({
        'booking': [str(getattr(record, key, '') or '') for key in (
            'pk', 'event_key', 'learner_id', 'graph_event_id', 'graph_organizer_email',
            'scheduled_date', 'scheduled_time', 'duration_minutes')],
        'reports': sorted((str(r.get('id', '')), str(r.get('meetingStartDateTime', '')),
                           str(r.get('meetingEndDateTime', '')),
                           str(r.get('_lms_verified_online_meeting_id', '')))
                          for r in attendance.get('reports', [])),
    })


def participant_evidence(attendance, row):
    ids, reports = set(row.get('actualRecordIds') or []), set(row.get('reportIds') or [])
    if not ids or len(reports) != 1:
        raise LinkConflict('This participant has no unambiguous saved Teams evidence.')
    found = {}
    for report in attendance.get('reports', []):
        if report.get('id') not in reports:
            continue
        for person in report.get('records', []):
            if person.get('id') not in ids:
                continue
            key = (str(report['id']), str(person['id']))
            if key in found and found[key] != person:
                raise LinkConflict('Teams participant evidence is inconsistent. Refresh the report.')
            found[key] = person
    if {key[1] for key in found} != ids or {key[0] for key in found} != reports:
        raise LinkConflict('Teams participant evidence changed. Reload attendance.')
    people = [{'reportId': key[0], **deepcopy(person)} for key, person in sorted(found.items())]
    seconds = attendance_seconds(people)
    if seconds <= 0:
        raise LinkConflict('A positive recorded attendance duration is required.')
    return {'records': people, 'seconds': seconds}


def attendance_seconds(people):
    """Merge reconnect/device intervals instead of summing overlapping attendance."""
    intervals = []
    for person in people:
        if not person.get('attended'):
            raise LinkConflict('This is not a confirmed Teams attendee.')
        for interval in person.get('intervals') or []:
            try:
                start = datetime.fromisoformat(interval['joinDateTime'].replace('Z', '+00:00'))
                end = datetime.fromisoformat(interval['leaveDateTime'].replace('Z', '+00:00'))
                if start.utcoffset() is None or end.utcoffset() is None or end <= start:
                    raise ValueError()
            except (KeyError, TypeError, ValueError, AttributeError):
                raise LinkConflict('Attendance intervals are incomplete. Refresh the report.') from None
            intervals.append((start.timestamp(), end.timestamp()))
        if not person.get('intervals'):
            # A single provider duration is usable. Several unbounded records
            # cannot be added safely because their time might overlap.
            if len(people) != 1:
                raise LinkConflict('Multiple attendance records need complete join/leave times.')
            seconds = person.get('totalAttendanceSeconds')
            if isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or not math.isfinite(seconds):
                raise LinkConflict('The saved attendance duration is invalid.')
            return max(0, int(seconds))
    total, last = 0, None
    for start, end in sorted(intervals):
        total += max(0, end - max(start, last if last is not None else start))
        last = max(last or end, end)
    return int(total)


def public_link(link):
    return {'id': link.pk, 'confirmedBy': link.confirmed_by,
            'targetRole': getattr(link, 'target_role', 'learner'),
            'targetName': getattr(link, 'target_name', ''),
            'confirmedAt': link.confirmed_at.isoformat(), 'reason': link.reason,
            'revokedBy': link.revoked_by or None,
            'undoReason': link.revoke_reason or None,
            'revokedAt': link.revoked_at.isoformat() if link.revoked_at else None}


def expected_targets(attendance):
    """Only unambiguous expected identities from this booking's trusted roster."""
    targets = []
    for row in attendance.get('tracker') or []:
        if not row.get('expected') or row.get('role') not in {'learner', 'employer'}:
            continue
        role = row['role']
        email = str(row.get('email') or '').strip().casefold()
        if role == 'employer' and not email:
            continue
        key = 'learner' if role == 'learner' else digest(['employer', email])
        targets.append((key, row))
    return {key: row for key, row in targets if sum(k == key for k, _ in targets) == 1}


def project_attendance(record, attendance, links):
    """Pure overlay. Raw reports, records, and other expected people are retained."""
    result = deepcopy(attendance)
    rows = result.get('tracker') or []
    current_key = session_key(record, attendance)
    targets = expected_targets(result)
    active = [link for link in links if not link.revoked_at and link.session_key == current_key]
    for link in active:
        target = targets.get(getattr(link, 'target_key', 'learner'))
        if link.learner_id != record.learner_id:
            continue
        if target is None or target['role'] != getattr(link, 'target_role', 'learner'):
            result['linkWarning'] = 'The expected participant changed. Review or undo the previous attendance link.'
            continue
        if target.get('attended'):
            # Provider evidence now matches directly; do not count a second row
            # as this person without reviewing both sets of intervals.
            result['linkWarning'] = 'Teams evidence changed. Review or undo the previous attendance link.'
            continue
        candidates = []
        for row in rows:
            if row.get('expected') or not row.get('attended'):
                continue
            try:
                evidence = participant_evidence(attendance, row)
            except LinkConflict:
                continue
            if digest(evidence) == link.participant_key and evidence == link.evidence:
                candidates.append((row, evidence))
        if len(candidates) != 1:
            result['linkWarning'] = 'Linked Teams evidence changed. Review or undo the previous attendance link.'
            continue
        actual, evidence = candidates[0]
        from coach_api.reviews.domain.review_attendance_policy import qualifies
        combined = evidence['records']
        direct_ids = list(target.get('actualRecordIds') or [])
        direct_reports = list(target.get('reportIds') or [])
        if direct_ids:
            try:
                direct = participant_evidence(attendance, target)
                combined = direct['records'] + evidence['records']
                seconds = attendance_seconds(combined)
            except LinkConflict:
                result['linkWarning'] = 'Learner attendance intervals could not be combined. Review the Teams evidence.'
                continue
        else:
            seconds = evidence['seconds']
        target.update(attended=qualifies(seconds),
                      status='attended' if qualifies(seconds) else 'absent',
                      totalAttendanceSeconds=seconds,
                      actualDisplayName=actual.get('displayName'),
                      actualRecordIds=list(dict.fromkeys(direct_ids + list(actual.get('actualRecordIds') or []))),
                      reportIds=list(dict.fromkeys(direct_reports + list(actual.get('reportIds') or []))),
                      coachVerification=public_link(link),
                      linkedEmail=actual.get('email'))
        rows.remove(actual)
    expected = [r for r in rows if r.get('expected')]
    result.update(tracker=rows, extraAttendees=[r for r in rows if not r.get('expected')],
                  expectedCount=len(expected), expectedAttendedCount=sum(bool(r.get('attended')) for r in expected),
                  expectedAbsentCount=sum(r.get('status') == 'absent' for r in expected),
                  expectedPendingCount=sum(r.get('status') == 'pending' for r in expected),
                  extraCount=sum(not r.get('expected') for r in rows))
    return result
