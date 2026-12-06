"""Read-only bridge from the learner attendance register to Weekly Learning."""
from collections import defaultdict
from datetime import timezone
from zoneinfo import ZoneInfo

from learner_api.attendance_rules import attendance_outcome, INVALID
from learner_api.subject_content import safe_url

LONDON = ZoneInfo('Europe/London')


def read_weekly_live_evidence(source, owner, schedule_ids, content_ids):
    from learner_api.attendance_lectures import lecture_register
    from learner_api.live_session_progress import read_live_credits
    from learner_api.attendance_learning import with_learning_requirements
    register = lecture_register(source, module_ids=schedule_ids, learner_profile_id=owner['id'], credit_projection=True)
    register = [row for row in register if row.get('source') == 'microsoft-teams'
                and row.get('module_catalogue_id') in schedule_ids]
    credits = read_live_credits(source, module_ids=content_ids, register=register)
    credits = with_learning_requirements(source, credits)
    dates = {(row['module_catalogue_id'], str(row.get('attendance_source_occurrence_id')
              or row.get('occurrence_id') or row.get('session_id'))): str(row.get('session_date'))
             for row in register}
    return register, [{**credit, 'sessionDate': dates.get((credit['moduleId'], credit.get('occurrenceId'))) or credit.get('sessionDate')}
                      for credit in credits]


def credit_in_week(credit, week):
    return (week['kind'] != 'reading-week' and credit['moduleId'] == week['moduleId']
            and bool(credit.get('sessionDate'))
            and week['startDate'] <= credit['sessionDate'] <= week['endDate'])


def _week_session_candidates(register, week, now):
    if week['kind'] == 'reading-week':
        return []
    candidates = []
    for row in register:
        if row.get('module_catalogue_id') != week['moduleId'] or not row.get('scheduled_start'):
            continue
        if any(str(row.get(key) or '').strip().lower() in INVALID
               for key in ('status', 'session_status', 'occurrence_status', 'attendance_status')):
            continue
        start = row['scheduled_start']
        start = start.replace(tzinfo=timezone.utc) if start.tzinfo is None else start
        day = start.astimezone(LONDON).date().isoformat()
        if week['startDate'] <= day <= week['endDate']:
            candidates.append((start, str(row.get('session_id') or ''), row))
    return sorted(candidates, key=lambda item: item[:2])


def aggregate_week_session_states(states):
    """Collapse session markers without discarding any occurrence evidence.

    A week is missed when any concluded session is missed, and unmarked when
    any concluded session still lacks evidence.  Verified attendance remains
    visible while later sessions are upcoming; an active session leads the
    marker.  Individual occurrence rows and their attendance are not changed.
    """
    states = list(states)
    if not states:
        return {'state': 'unscheduled', 'attended': None}
    if any(item.get('state') == 'live' for item in states):
        return {'state': 'live', 'attended': None}
    concluded = [item for item in states if item.get('state') != 'upcoming']
    if not concluded:
        return {'state': 'upcoming', 'attended': None}
    if any(item.get('state') == 'missed' for item in concluded):
        return {'state': 'missed', 'attended': False}
    if any(item.get('state') in {'unmarked', 'unscheduled'} for item in concluded):
        return {'state': 'unmarked', 'attended': None}
    if all(item.get('state') == 'attended' for item in concluded):
        return {'state': 'attended', 'attended': True}
    if any(item.get('state') == 'cancelled' for item in concluded):
        return {'state': 'cancelled', 'attended': None}
    return {'state': concluded[0].get('state') or 'unmarked', 'attended': concluded[0].get('attended')}


def week_attendance(register, week, now):
    states = []
    for start, _identity, row in _week_session_candidates(register, week, now):
        outcome, _ = attendance_outcome(row, now)
        state = {'present': 'attended', 'absent': 'missed', 'in_progress': 'live'}.get(outcome, outcome)
        states.append({'state': state,
                       'attended': True if outcome == 'present' else False if outcome == 'absent' else None})
    return aggregate_week_session_states(states)


def week_live_session(register, week, now):
    """Earliest valid occurrence detail in this delivery week."""
    candidates = _week_session_candidates(register, week, now)
    if not candidates:
        return None
    start, identity, row = candidates[0]
    end = row.get('scheduled_end')
    end = end.replace(tzinfo=timezone.utc) if end and end.tzinfo is None else end
    outcome, _ = attendance_outcome(row, now)
    state = {'present': 'attended', 'absent': 'missed', 'in_progress': 'live'}.get(outcome, outcome)
    local = start.astimezone(LONDON)
    return {'id': identity, 'title': row.get('session_title') or row.get('module_title') or 'Live session',
            'date': local.date().isoformat(), 'startTime': local.strftime('%H:%M'),
            'endTime': end.astimezone(LONDON).strftime('%H:%M') if end else None,
            'start': start.isoformat(), 'durationMinutes': (end-start).total_seconds()/60 if end else None,
            'status': 'scheduled' if start > now else 'completed' if end and end <= now else 'in_progress',
            'sessionState': state, 'attended': True if outcome == 'present' else False if outcome == 'absent' else None,
            'joinUrl': safe_url(row.get('join_url')) or None}


def add_live_activity_hours(activity_hours, records, credits):
    from learner_api.live_session_progress import supplement_module_hours
    result = {mid: {bucket: dict(values) for bucket, values in hours.items()}
              for mid, hours in activity_hours.items()}
    seen = set()
    for credit in credits:
        mid, cid = credit['moduleId'], credit['componentId']
        if cid in seen or mid not in result:
            continue
        seen.add(cid)
        extra = supplement_module_hours({mid: {'hours': {'actual': 0}}}, records, [credit])
        result[mid]['components'][cid] = round(result[mid]['components'].get(cid, 0)
                                               + extra[mid]['hours']['actual'], 4)
    return result


def attribute_live_activity_records(records, credits):
    """Attribute an existing allocation to its uniquely resolved live activity.

    The ledger may retain an older or recording-card reference for the same
    occurrence. Reuse its hours without altering saved evidence or dates.
    Signed attendance supplements have an occurrence reference but no activity
    identity. Attribute their captured amount too; never recalculate it.
    """
    from learner_api.monthly_log_attendance import SOURCE

    components = defaultdict(set)
    captured_components = defaultdict(set)
    for credit in credits:
        if credit.get('occurrenceId') and credit.get('componentId') and credit.get('hours', 0) > 0:
            mid, occurrence, cid = str(credit['moduleId']), str(credit['occurrenceId']), str(credit['componentId'])
            captured_components[f'attendance:{occurrence}'].add((mid, occurrence, cid))
            if not credit.get('otjhFrozen'):
                components[(mid, occurrence)].add(cid)
    result = []
    for record in records:
        candidates = components.get((str(record.get('module_ref')), str(record.get('attendance_occurrence_id'))), set())
        capture = record.get('attendance_row') or {}
        captured = captured_components.get(capture.get('source_ref'), set())
        if record.get('actual_basis') == 'live_attendance_credit' and record.get('accepted') is True and len(candidates) == 1:
            result.append({**record, 'component_ref': next(iter(candidates))})
        elif (record.get('source_system') == SOURCE and capture.get('source_system') == SOURCE
              and str(record.get('id')) == capture.get('source_ref')
              and record.get('accepted') is True and capture.get('accepted') is True
              and len(captured) == 1):
            mid, occurrence, cid = next(iter(captured))
            if record.get('module_ref') and str(record['module_ref']) != mid:
                result.append(record)
            else:
                result.append({**record, 'module_ref': mid, 'component_ref': cid,
                               'attendance_occurrence_id': occurrence})
        else:
            result.append(record)
    return result
