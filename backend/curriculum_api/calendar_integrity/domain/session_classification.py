"""Classify each session of a calendar, summarize its health and warnings, and page the result. Pure: no database, no Microsoft."""
from __future__ import annotations

from datetime import datetime, timezone

from curriculum_api.calendar_integrity.domain.integrity_vocabulary import (
    DEFAULT_PAGE_SIZE,
    EVENT_COMPLETED,
    EVENT_INTENTIONAL,
    EVENT_KEPT,
    EVENT_REASSOCIATED,
    EVENT_RECONCILED,
    EVENT_REPLACEMENT,
    EVENT_VERIFIED,
    EVENT_VERIFY_FAILED,
    FILTERS,
    HEALTH_ATTENTION,
    HEALTH_FAILED,
    HEALTH_HEALTHY,
    HEALTH_PENDING,
    INTEGRITY_CONFLICT,
    INTEGRITY_FAILED,
    INTEGRITY_MISSING,
    INTEGRITY_REQUIRED,
    INTEGRITY_VERIFIED,
    MAX_PAGE_SIZE,
    MEETING_ADDITIONAL,
    MEETING_MAIN,
    MEETING_STANDALONE,
    MEMBERSHIP_CANCELLED,
    MEMBERSHIP_IN_PLAN,
    MEMBERSHIP_NOT_IN_PLAN,
    ORIGIN_MANUAL,
    ORIGIN_SCHEDULED,
    ORIGIN_SYSTEM,
    ORIGIN_UNKNOWN,
    ORIGIN_USER_BACKGROUND,
    RESOLUTION_EVENTS,
    STALE_AFTER,
)
from curriculum_api.calendar_integrity.domain.meeting_values import (
    as_utc,
    clean,
    iso,
    join_ref,
    minute_key,
    parse_json,
)
from curriculum_api.calendar_integrity.domain.run_judgement import (
    lifecycle_issues,
    lifecycle_state,
    off_schedule_runs,
)


def legitimate_links(series):
    links = {clean(series.get('join_url'))}
    events = {clean(series.get('graph_event_id'))}
    for entry in parse_json(series.get('calendar_series'), []) or []:
        if isinstance(entry, dict):
            links.add(clean(entry.get('joinUrl')))
            events.add(clean(entry.get('eventId')))
    links.discard('')
    events.discard('')
    return links, events


def membership(row):
    status = clean(row.get('status')).lower()
    if status in ('cancelled', 'canceled'):
        return MEMBERSHIP_CANCELLED
    if status == 'superseded':
        return MEMBERSHIP_NOT_IN_PLAN
    return MEMBERSHIP_IN_PLAN


def meeting_type(series, row):
    if clean(series.get('status')) == 'week-meeting':
        return MEETING_ADDITIONAL
    links, events = legitimate_links(series)
    join = clean(row.get('join_url'))
    if join and join not in links:
        return MEETING_STANDALONE
    event_id = clean(row.get('graph_event_id'))
    if not join and event_id and event_id not in events and clean(row.get('online_meeting_id')):
        return MEETING_STANDALONE
    return MEETING_MAIN


def latest_reconcile(events):
    for event in reversed(events):
        if event.get('event_type') == EVENT_RECONCILED:
            return event
    return None


def latest_verification(events):
    for event in reversed(events):
        if event.get('event_type') in (EVENT_VERIFIED, EVENT_VERIFY_FAILED):
            return event
    return None


def resolution_for(row, events):
    """The latest decision recorded for this session's *current* meeting, if any."""
    reference = join_ref(row.get('join_url'))
    number = int(row.get('session_number') or 0)
    for event in reversed(events):
        if event.get('event_type') not in RESOLUTION_EVENTS or int(event.get('session_number') or 0) != number:
            continue
        if (event.get('meeting_after') or {}).get('joinRef') == reference:
            return event
        return None
    return None


def creation_event_for(row, events):
    reference = join_ref(row.get('join_url'))
    number = int(row.get('session_number') or 0)
    for event in reversed(events):
        if (event.get('event_type') in (EVENT_REPLACEMENT, EVENT_REASSOCIATED)
                and int(event.get('session_number') or 0) == number
                and (event.get('meeting_after') or {}).get('joinRef') == reference):
            return event
    return None


def describe_attribution(event):
    if not event:
        return {'known': False, 'label': 'System — original trigger unknown', 'origin': ORIGIN_UNKNOWN,
                'initiatedBy': '', 'trigger': '', 'jobId': '', 'at': ''}
    who = clean(event.get('initiated_by_name')) or clean(event.get('initiated_by_email'))
    origin = clean(event.get('origin'))
    labels = {
        ORIGIN_MANUAL: f'{who or "A signed-in person"}',
        ORIGIN_USER_BACKGROUND: f'System, started by {who or "a signed-in person"}',
        ORIGIN_SCHEDULED: 'Scheduled automation' + (f' (job {clean(event.get("job_id"))})' if clean(event.get('job_id')) else ''),
        ORIGIN_SYSTEM: 'System',
    }
    return {'known': origin in (ORIGIN_MANUAL, ORIGIN_USER_BACKGROUND, ORIGIN_SCHEDULED),
            'label': labels.get(origin, 'System — original trigger unknown'),
            'origin': origin or ORIGIN_UNKNOWN, 'initiatedBy': who, 'trigger': clean(event.get('trigger')),
            'jobId': clean(event.get('job_id')), 'at': iso(event.get('created_at'))}


def classify_session(series, row, *, events, snapshot, checked_at, now):
    kind = meeting_type(series, row)
    member = membership(row)
    number = int(row.get('session_number') or 0)
    integrity = None
    integrity_basis = ''
    resolution = None
    if member != MEMBERSHIP_CANCELLED:
        if kind == MEETING_ADDITIONAL:
            # Separate by design. The status check does not read additional
            # meetings, so this is never shown as verified by Microsoft.
            own_link = clean(series.get('join_url'))
            integrity = INTEGRITY_REQUIRED if not own_link or clean(row.get('join_url')) in ('', own_link) else INTEGRITY_CONFLICT
            integrity_basis = 'lms'
        elif kind == MEETING_STANDALONE:
            resolution = resolution_for(row, events)
            if resolution and resolution.get('event_type') == EVENT_INTENTIONAL:
                integrity, integrity_basis = INTEGRITY_VERIFIED, 'microsoft_at_resolution'
            else:
                integrity, integrity_basis = INTEGRITY_CONFLICT, 'lms'
        else:
            reconcile = latest_reconcile(events)
            missing_starts = {
                int(item.get('sessionNumber') or 0): minute_key(item.get('startDateTimeUtc'))
                for item in ((reconcile or {}).get('detail') or {}).get('missing') or []
            }
            saved = (snapshot.get('occurrences') or {}).get(clean(row.get('id'))) or {}
            dates = [iso(row.get('scheduled_start')), iso(row.get('scheduled_end'))]
            saved_dates = [iso(value) for value in (saved.get('dates') or [])]
            snapshot_matches = bool(saved) and saved_dates == dates
            unmatched = clean(row.get('id')) in set(((snapshot.get('integrity') or {}).get('unmatched')) or [])
            reconcile_at = as_utc((reconcile or {}).get('created_at'))
            missing_now = number in missing_starts and missing_starts[number] == minute_key(row.get('scheduled_start'))
            if missing_now and not (snapshot_matches and checked_at and reconcile_at and checked_at > reconcile_at):
                integrity, integrity_basis = INTEGRITY_MISSING, 'lms_save'
                resolution = resolution_for(row, events)
            elif unmatched and member == MEMBERSHIP_IN_PLAN:
                integrity, integrity_basis = INTEGRITY_FAILED, 'microsoft'
            elif snapshot_matches and checked_at:
                integrity, integrity_basis = INTEGRITY_VERIFIED, 'microsoft'
            else:
                integrity, integrity_basis = INTEGRITY_REQUIRED, ''
    issues = lifecycle_issues(row, now)
    creation = creation_event_for(row, events) if kind == MEETING_STANDALONE else None
    completion = next((event for event in reversed(events)
                       if event.get('event_type') == EVENT_COMPLETED
                       and int(event.get('session_number') or 0) == number
                       and clean(event.get('live_session_id')) == clean(series.get('id'))), None)
    audit_issues = []
    if kind == MEETING_STANDALONE and not describe_attribution(creation)['known']:
        audit_issues.append({'code': 'unknown_meeting_origin', 'severity': 'notice',
                             'message': 'The original user or trigger that created this separate meeting could not be identified.'})
    if any(issue['confirmed'] for issue in issues) and not describe_attribution(completion)['known']:
        audit_issues.append({'code': 'unknown_completion_origin', 'severity': 'notice',
                             'message': 'The user or job that marked this session Completed could not be identified.'})
    stale = bool(checked_at and now - checked_at > STALE_AFTER)
    return {
        'occurrenceId': clean(row.get('id')),
        'liveSessionId': clean(series.get('id')),
        'sessionNumber': number,
        'startDateTimeUtc': iso(row.get('scheduled_start')),
        'endDateTimeUtc': iso(row.get('scheduled_end')),
        'meetingType': kind,
        'integrity': integrity,
        'integrityBasis': integrity_basis,
        'verificationStale': stale if integrity == INTEGRITY_VERIFIED and integrity_basis == 'microsoft' else False,
        'membership': member,
        'lifecycle': lifecycle_state(row, now),
        'lifecycleIssues': issues,
        'auditIssues': audit_issues,
        # Calls on this link that were not this session (a test, another day's use).
        'offScheduleRuns': off_schedule_runs(row, events),
        'attribution': describe_attribution(creation) if kind == MEETING_STANDALONE else None,
        'resolution': {'type': resolution.get('event_type'), 'at': iso(resolution.get('created_at')),
                       'by': describe_attribution(resolution)['label']} if resolution else None,
        'meeting': {'eventId': clean(row.get('graph_event_id')), 'onlineMeetingId': clean(row.get('online_meeting_id')),
                    'joinUrl': clean(row.get('join_url')) or clean(series.get('join_url')),
                    'joinRef': join_ref(clean(row.get('join_url')) or clean(series.get('join_url')))},
    }


def has_confirmed_issue(session):
    return any(issue.get('confirmed') for issue in session['lifecycleIssues'])


def needs_attention(session):
    if session['membership'] == MEMBERSHIP_CANCELLED:
        return False
    open_link = session['integrity'] in (INTEGRITY_CONFLICT, INTEGRITY_MISSING) and not (
        session['resolution'] and session['resolution']['type'] == EVENT_KEPT)
    return open_link or any(issue['confirmed'] for issue in session['lifecycleIssues'])


def matches_filter(session, name):
    name = clean(name) or 'all'
    if name == 'all':
        return True
    if name in (MEETING_MAIN, MEETING_ADDITIONAL, MEETING_STANDALONE):
        return session['meetingType'] == name
    if name in (INTEGRITY_CONFLICT, INTEGRITY_MISSING):
        return session['integrity'] == name
    if name == 'lifecycle':
        return has_confirmed_issue(session)
    if name == 'audit':
        return bool(session['auditIssues'])
    if name == 'not_in_plan':
        return session['membership'] == MEMBERSHIP_NOT_IN_PLAN
    return True


def summarize(sessions, *, checked_at, last_verification, now, log_available):
    main_rows = [item for item in sessions if item['meetingType'] != MEETING_ADDITIONAL]
    in_plan = [item for item in main_rows if item['membership'] == MEMBERSHIP_IN_PLAN]
    counts = {
        'plannedSessions': len(in_plan),
        'mainSeries': sum(item['meetingType'] == MEETING_MAIN for item in in_plan),
        'additionalMeetings': sum(item['meetingType'] == MEETING_ADDITIONAL and item['membership'] != MEMBERSHIP_CANCELLED
                                  for item in sessions),
        'standaloneReplacements': sum(item['meetingType'] == MEETING_STANDALONE and item['membership'] != MEMBERSHIP_CANCELLED
                                      for item in main_rows),
        'missingOccurrences': sum(item['integrity'] == INTEGRITY_MISSING for item in in_plan),
        'linkConflicts': sum(item['integrity'] == INTEGRITY_CONFLICT for item in sessions
                             if item['membership'] != MEMBERSHIP_CANCELLED),
        'lifecycleIssues': sum(has_confirmed_issue(item) for item in sessions),
        'auditIssues': sum(bool(item['auditIssues']) for item in sessions),
        'notInPlan': sum(item['membership'] == MEMBERSHIP_NOT_IN_PLAN for item in main_rows),
    }
    failed_since = (last_verification and last_verification.get('event_type') == EVENT_VERIFY_FAILED
                    and (not checked_at or as_utc(last_verification.get('created_at')) > checked_at))
    stale = not checked_at or now - checked_at > STALE_AFTER
    unverified = any(item['integrity'] in (INTEGRITY_REQUIRED, INTEGRITY_FAILED) for item in in_plan)
    if any(needs_attention(item) for item in sessions):
        status = HEALTH_ATTENTION
    elif failed_since or any(item['integrity'] == INTEGRITY_FAILED for item in in_plan):
        status = HEALTH_FAILED
    elif stale or unverified:
        status = HEALTH_PENDING
    else:
        status = HEALTH_HEALTHY
    return {
        'status': status,
        'counts': counts,
        'lastVerifiedAt': iso(checked_at),
        'verificationStale': bool(checked_at) and stale,
        'neverVerified': not checked_at,
        'lastVerificationFailure': {
            'at': iso(last_verification.get('created_at')),
            'message': clean((last_verification.get('detail') or {}).get('message')),
        } if failed_since else None,
        'auditLogAvailable': log_available,
    }


def session_title(session):
    return f"Week {session['sessionNumber']}" if session['sessionNumber'] > 0 else 'A former session'


def category_warnings(sessions, *, module_title, checked_at):
    """Three independent warning categories. Clearing one never clears another."""
    warnings = []
    link = [item for item in sessions if item['membership'] != MEMBERSHIP_CANCELLED
            and item['integrity'] in (INTEGRITY_CONFLICT, INTEGRITY_MISSING)]
    if link:
        unresolved = [item for item in link if not item['resolution']]
        warnings.append({
            'category': 'link', 'severity': 'error' if unresolved else 'warning',
            'title': 'Meeting Link Conflict — Review Required',
            'module': module_title,
            'sessions': [item['sessionNumber'] for item in link],
            'explanation': ' '.join(
                f"{session_title(item)} uses a separate Teams meeting from the module's main recurring series."
                if item['integrity'] == INTEGRITY_CONFLICT else
                f"{session_title(item)} is in the plan, but its occurrence is missing from the Teams recurring series."
                for item in link),
            'evidence': [{'sessionNumber': item['sessionNumber'], 'eventId': item['meeting']['eventId'],
                          'joinRef': item['meeting']['joinRef']} for item in link],
            'nextAction': 'Open each session, compare the meetings and choose a resolution. Nothing changes until you confirm.',
            'lastVerifiedAt': iso(checked_at),
        })
    lifecycle = [item for item in sessions if has_confirmed_issue(item)]
    if lifecycle:
        warnings.append({
            'category': 'lifecycle',
            'severity': 'error',
            'title': 'Session Lifecycle Issue — Review Required',
            'module': module_title,
            'sessions': [item['sessionNumber'] for item in lifecycle],
            'explanation': ' '.join(f"{session_title(item)}: {next(i for i in item['lifecycleIssues'] if i['confirmed'])['message']}"
                                    for item in lifecycle),
            'evidence': [{'sessionNumber': item['sessionNumber'], 'codes': [issue['code'] for issue in item['lifecycleIssues']]}
                         for item in lifecycle],
            'nextAction': 'Open the session and review its status history before correcting it.',
            'lastVerifiedAt': '',
        })
    audit = [item for item in sessions if item['auditIssues']]
    if audit:
        warnings.append({
            'category': 'audit', 'severity': 'notice',
            'title': 'Audit Attribution Incomplete',
            'module': module_title,
            'sessions': [item['sessionNumber'] for item in audit],
            'explanation': 'The original user or trigger for an action on '
                           + ', '.join(session_title(item) for item in audit)
                           + ' could not be identified. It is shown as unknown and is not inferred.',
            'evidence': [{'sessionNumber': item['sessionNumber'], 'codes': [issue['code'] for issue in item['auditIssues']]}
                         for item in audit],
            'nextAction': 'No action can recover historical attribution. Changes from now on record who started them.',
            'lastVerifiedAt': '',
        })
    return warnings


def build_health(series, rows, additional, module, *, events, snapshot, checked_at, now=None, log_available=True):
    """The whole health picture for one calendar. Pure: no database and no Microsoft."""
    now = now or datetime.now(timezone.utc)
    sessions = [classify_session(series, row, events=events, snapshot=snapshot, checked_at=checked_at, now=now)
                for row in rows if int(row.get('session_number') or 0) > 0 or membership(row) != MEMBERSHIP_IN_PLAN]
    for extra, extra_rows in additional:
        extra_events = [event for event in events if clean(event.get('live_session_id')) == clean(extra.get('id'))]
        for row in extra_rows:
            item = classify_session(extra, row, events=extra_events, snapshot={}, checked_at=None, now=now)
            item['title'] = clean(extra.get('module_title'))
            sessions.append(item)
    sessions.sort(key=lambda item: (item['startDateTimeUtc'] or '9999', item['meetingType'] == MEETING_ADDITIONAL))
    series_events = [event for event in events if clean(event.get('live_session_id')) == clean(series.get('id'))]
    summary = summarize(sessions, checked_at=checked_at, last_verification=latest_verification(series_events),
                        now=now, log_available=log_available)
    title = clean(module.get('title')) or clean(series.get('module_title'))
    return {
        'liveSessionId': clean(series.get('id')),
        'module': {
            'moduleCatalogueId': clean(series.get('module_catalogue_id')),
            'title': title,
            'programme': clean(module.get('programme_name')),
            'cohort': clean(module.get('cohort_name')),
            'group': clean(module.get('group_name')),
        },
        'mainMeeting': {
            'eventId': clean(series.get('graph_event_id')),
            'onlineMeetingId': clean(series.get('online_meeting_id')),
            'organizer': clean(series.get('organizer_email')),
            'joinUrl': clean(series.get('join_url')),
            'joinRef': join_ref(series.get('join_url')),
        },
        'summary': summary,
        'warnings': category_warnings(sessions, module_title=title, checked_at=checked_at),
        'sessions': sessions,
    }


def page_of(sessions, filter_name='all', page=1, page_size=DEFAULT_PAGE_SIZE):
    chosen = [item for item in sessions if matches_filter(item, filter_name)]
    size = max(1, min(MAX_PAGE_SIZE, int(page_size or DEFAULT_PAGE_SIZE)))
    pages = max(1, -(-len(chosen) // size))
    page = max(1, min(pages, int(page or 1)))
    return {'items': chosen[(page - 1) * size: page * size], 'page': page, 'pageSize': size,
            'pages': pages, 'total': len(chosen), 'filter': filter_name if filter_name in FILTERS else 'all'}


def timeline_entry(event):
    who = describe_attribution(event)
    return {
        'id': clean(event.get('id')),
        'type': clean(event.get('event_type')),
        'at': iso(event.get('created_at')),
        'sessionNumber': event.get('session_number'),
        'origin': who['origin'],
        'by': who['label'],
        'executedBy': clean(event.get('executed_by')),
        'trigger': clean(event.get('trigger')),
        'jobId': clean(event.get('job_id')),
        'correlationId': clean(event.get('correlation_id')),
        'before': event.get('meeting_before') or {},
        'after': event.get('meeting_after') or {},
        'outcome': clean(event.get('outcome')),
        'detail': event.get('detail') or {},
    }
