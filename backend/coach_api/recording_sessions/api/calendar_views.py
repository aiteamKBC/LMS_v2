"""The coaching recordings calendar: a coach's sessions in a period, refreshed in the
background and compared with Microsoft.
"""

import json
import logging
from coach_api.recordings.domain.recordings_errors import calendar_failure
from coach_api.recordings.infrastructure.coach_directory import coaches as _coaches
from coach_api.recordings.infrastructure.recordings_cache import recent_calendar
from coach_api.recordings.infrastructure.recordings_calendar_media import (
    calendar_context,
    calendar_key,
    calendar_reference,
    event_context,
)
from coach_api.recordings.infrastructure.recordings_categories import category, lecture_occurrences
from coach_api.recordings.infrastructure.recordings_links import occurrence_id
from coach_api.recordings_calendar import (
    _event_instant,
    _instant,
    cancelled_bookings,
    compare_coach_calendar,
    load_coach_calendar,
)
from coach_api.recordings_jobs import calendar_snapshots, evidence_jobs, source_summary
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from hashlib import sha256
from zoneinfo import ZoneInfoNotFoundError

from coach_api.recording_sessions.api.transport import _parameters, _response
from coach_api.recording_sessions.infrastructure.roster_reads import (
    _bookings,
    _bookings_many,
    _email,
    _learners,
    _staff,
)
from django.core import signing
from django.db import DatabaseError
from django.http import HttpResponseNotModified
from django.views.decorators.gzip import gzip_page
from django.views.decorators.http import require_GET
from learner_api.constants import ACCESS_COACH, ACCESS_CURRICULUM, ACCESS_SUPER_ADMIN
from login.identity import accesses_for_staff
from login.permissions import require_access

log = logging.getLogger('coach_api.recordings_api')


@require_GET
@require_access(ACCESS_CURRICULUM, ACCESS_COACH)
@gzip_page
def coaching_recordings_calendar(request):
    background = request.GET.get('background') == '1'
    try:
        start, end, zone_name, offset, limit, learner_id = _parameters(request.GET)
    except (TypeError, ValueError, ZoneInfoNotFoundError, OverflowError):
        return _response({'error': 'Choose a valid date range of at most 31 days, time zone and page.',
                          'code': 'invalid_calendar_range'}, 400)

    try:
        # Re-read the authoritative staff row. Browser mailbox/role parameters
        # never install an identity or expand the account's access.
        staff = _staff(request.login_account)
        grants = accesses_for_staff(staff) if staff else frozenset()
        all_access = bool(grants & {ACCESS_CURRICULUM, ACCESS_SUPER_ADMIN})
        if not all_access and ACCESS_COACH not in grants:
            return _response({'error': 'Access denied.', 'code': 'forbidden'}, 403)
        owner = _email(staff.email)
        if not all_access and not owner:
            return _response({'error': 'Access denied.', 'code': 'forbidden'}, 403)
        coaches = _coaches() if all_access else [{'email': owner, 'name': staff.username or owner}]
        chosen = _email(request.GET.get('coachEmail'))
        if chosen and chosen not in {row['email'] for row in coaches}:
            return _response({'error': 'Coach not found.', 'code': 'not_found'}, 404)
        directory_only = request.GET.get('directoryOnly') == '1'
        learners = [] if directory_only else _learners((chosen or None) if background and all_access else None if all_access else owner)
        if learner_id and learner_id not in {str(row['id']) for row in learners}:
            return _response({'error': 'Learner not found.', 'code': 'not_found'}, 404)
        selected = [row for row in coaches if not chosen or row['email'] == chosen]
        page = [] if directory_only else selected if background else selected[offset:offset + limit]
        # Resolve all database reads before external requests. A database failure
        # must not be misreported as missing LMS appointments.
        bookings = _bookings_many([row['email'] for row in page], start, end) if background else {row['email']: _bookings(row['email'], start, end) for row in page}
    except DatabaseError:
        log.warning('Coaching recording calendar database lookup failed.')
        return _response({'error': 'Coaching calendar data could not be loaded.',
                          'code': 'coaching_calendar_unavailable'}, 503)

    meetings, lms_only, cancellations, errors, checked = [], [], [], [], []
    now = datetime.now(timezone.utc)
    # Only provider reads run in threads; ORM work and permission checks stay
    # on the request thread. Three mailboxes maximum, with no orphaned jobs.
    def calendar_read(coach):
        try:
            return recent_calendar(coach['email'], start, end, load_coach_calendar,
                                   refresh=request.GET.get('refresh') == '1'), None
        except Exception as failure:
            return None, calendar_failure(failure)

    uncertain_calendars = set()
    pending_calendars = pending_evidence = 0
    initial_calendars = initial_evidence = 0
    stamps = []
    discoveries = {}
    if background:
        try:
            snapshots = calendar_snapshots(page, start, end, refresh=request.GET.get('refresh') == '1')
            calendar_pages = []
            contexts = []
            for coach, snapshot in zip(page, snapshots):
                pending_calendars += int(snapshot['pending'])
                initial_calendars += int(snapshot['pending'] and not snapshot['syncedAt'])
                if snapshot['syncedAt']:
                    stamps.append(snapshot['syncedAt'])
                if snapshot['error']:
                    errors.append({'coachEmail': coach['email'], **snapshot['error']})
                    uncertain_calendars.add(coach['email'])
                calendar_pages.append((snapshot['events'], None))
                contexts.extend(event_context(coach['email'], event) for event in snapshot['events'] or [])
            discoveries = evidence_jobs(contexts)
            for job in discoveries.values():
                waiting = job.state in ('queued', 'running') or bool(
                    getattr(job, 'next_run_at', None) and job.next_run_at <= now)
                pending_evidence += int(waiting)
                initial_evidence += int(waiting and not getattr(job, 'last_success_at', None))
        except DatabaseError:
            return _response({'error': 'Background coaching storage is unavailable. Apply the reviewed coaching migration.',
                              'code': 'coaching_background_unavailable'}, 503)
    elif len(page) > 1:
        with ThreadPoolExecutor(max_workers=3) as pool:
            calendar_pages = list(pool.map(calendar_read, page))
    else:
        calendar_pages = [calendar_read(coach) for coach in page]
    try:
        lectures = lecture_occurrences(start, end) if any(events for events, _ in calendar_pages) else []
    except DatabaseError:
        return _response({'error': 'Lecture identities could not be checked. Retry the calendar.',
                          'code': 'coaching_categories_unavailable'}, 503)
    version = None
    if background:
        # Revalidate current grants, roster, bookings and job versions, then
        # acknowledge unchanged data before matching/signing thousands of rows.
        boundary = max((stamp.timestamp() for events, _ in calendar_pages for event in events or [] if isinstance(event, dict)
                        for key in ('start', 'end') if isinstance(event.get(key), dict)
                        if (stamp := _event_instant(event[key])) and stamp <= now), default=0)
        fingerprint = ['ready-started-evidence-v3', start, end, zone_name, chosen, learner_id, sorted(grants), coaches, learners, lectures,
            {owner: sorted(rows, key=lambda row: row['event_key']) for owner, rows in bookings.items()},
            stamps, errors, pending_calendars, pending_evidence, initial_calendars, initial_evidence,
            boundary, int(now.timestamp()) // 1800,
            [(key, getattr(job, 'last_success_at', None), job.error_code) for key, job in sorted(discoveries.items())]]
        version = sha256(json.dumps(fingerprint, sort_keys=True, default=str).encode()).hexdigest()
        if request.headers.get('If-None-Match') == f'"{version}"' and request.GET.get('refresh') != '1':
            response = HttpResponseNotModified()
            response['ETag'] = f'"{version}"'
            response['Cache-Control'] = 'private, no-store'
            return response
    for coach, (events, failure) in zip(page, calendar_pages):
        email = coach['email']
        calendar_bookings = [{**row, 'learner_id': row['learner_profile_id']} for row in bookings[email]]
        saved_cancellations = cancelled_bookings(calendar_bookings, learners,
            coach_email=email, start=start, end=end)
        cancellations.extend(row for row in saved_cancellations
                             if not learner_id or learner_id == row['learnerId'])
        if failure:
            log.warning('Coaching calendar read failed (%s).', failure['code'])
            errors.append({'coachEmail': email, **failure})
            continue
        if events is None:
            continue
        try:
            result = compare_coach_calendar(events, calendar_bookings, learners,
                                            coach_email=email, start=start, end=end, now=now)
        except Exception as failure:
            # Never return provider bodies, tokens, invite contents or private URLs.
            log.warning('Coaching calendar read failed (%s).', type(failure).__name__)
            errors.append({'coachEmail': email, 'code': 'calendar_read_failed'})
            continue
        checked.append(email)
        if not result['complete']:
            errors.append({'coachEmail': email, 'code': 'calendar_incomplete',
                           'invalidEvents': result['invalidEvents']})
        visible = [row for row in result['meetings'] if not learner_id or learner_id in row['learnerIds']]
        external = {}
        occurrences = {}
        for event in events:
            if isinstance(event, dict) and event.get('id'):
                occurrences.setdefault((event['id'], _event_instant(event.get('start'))), event)
        for row in visible:
            event = occurrences[row['calendarEventId'], _instant(row['startsAt'])]
            row['category'], row['categorySource'] = category(row, event, lectures)
            context = calendar_context(email, row['calendarEventId'], row['startsAt'], row['endsAt'])
            row['meetingId'] = occurrence_id(context)
            row['recordingsReference'] = calendar_reference(context)
            external[(row['calendarEventId'], row['startsAt'], row['endsAt'])] = calendar_key(context)
        native_ids = {row['event_key']: row.get('graph_event_id') or '' for row in bookings[email]}
        if not background:
            try:
                discoveries.update(evidence_jobs([calendar_context(email, row['calendarEventId'], row['startsAt'], row['endsAt']) for row in visible]))
            except DatabaseError:
                errors.append({'coachEmail': email, 'code': 'recordings_incomplete'})
        for row in visible:
            if row['eventKey'] and row['match'] == 'matched' and row['phase'] != 'cancelled':
                row['analysisContext'] = signing.dumps(
                    {**{key: row[key] for key in ('eventKey', 'startsAt', 'endsAt', 'title')},
                     'graphEventId': native_ids[row['eventKey']]},
                    salt='coaching-quality-title', compress=True)
            key = external[(row['calendarEventId'], row['startsAt'], row['endsAt'])]
            discovery = discoveries.get(key)
            row['media'] = source_summary(discovery)
            if discovery and discovery.error_code and not any(item.get('coachEmail') == email and item['code'] == 'recordings_incomplete' for item in errors):
                errors.append({'coachEmail': email, 'code': 'recordings_incomplete'})
            # Past-schedule appointments remain reviewable without evidence.
            # Published recordings are also reviewable during the scheduled window.
            row['readyToAction'] = row['phase'] == 'ended' or (row['phase'] == 'in-progress' and row['media']['readyCount'] > 0)
        if any(row['media']['state'] in {'unavailable', 'missing', 'failed'}
               or any(file['state'] in {'unavailable', 'missing', 'failed'} for file in row['media']['recordings']) for row in visible):
            errors.append({'coachEmail': email, 'code': 'recordings_incomplete'})
        meetings.extend(visible)
        # A partial or stale calendar cannot prove an LMS booking is missing.
        if email not in uncertain_calendars:
            lms_only.extend({**row, 'coachEmail': email} for row in result['lmsOnly']
                            if not learner_id or learner_id == row['learnerId'])
    next_offset = offset + len(page) if not background and offset + len(page) < len(selected) else None
    if directory_only:
        next_offset = 0 if selected else None
    payload = {
        'start': request.GET['start'], 'end': request.GET['end'], 'timeZone': zone_name,
        'scope': 'all' if all_access else 'own',
        'coaches': coaches,
        'learners': [{'id': str(row['id']), 'name': row['full_name'],
                      'coachEmail': _email(row['coach_email']), 'learnerType': row['learner_type']} for row in learners],
        'meetings': sorted(meetings, key=lambda row: (row['startsAt'], row['coachEmail'], row['calendarEventId'])),
        'lmsOnly': sorted(lms_only, key=lambda row: (row['startsAt'], row['coachEmail'], row['eventKey'])),
        'cancelledBookings': cancellations,
        'errors': errors, 'partial': bool(errors),
        'coverage': {'checkedCoachEmails': checked, 'totalCoaches': len(selected), 'nextOffset': next_offset},
    }
    if background:
        directory = {'coaches': payload['coaches'], 'learners': payload['learners']}
        digest = sha256(json.dumps(directory, sort_keys=True).encode()).hexdigest()
        unchanged = request.GET.get('directoryHash') == digest
        payload['sync'] = {'pending': bool(pending_calendars or pending_evidence), 'pendingCalendars': pending_calendars,
            'pendingEvidence': pending_evidence, 'lastSuccessfulAt': min(stamps) if stamps else None,
            'initialPendingCalendars': initial_calendars, 'initialPendingEvidence': initial_evidence,
            'directoryHash': digest, 'directoryUnchanged': unchanged}
        payload['sync']['version'] = version
        if unchanged:
            payload['coaches'] = payload['learners'] = []
    status = 503 if page and not checked and not (background and pending_calendars) else 207 if errors else 200
    if background:
        from coach_api.recordings_response_cache import delta_payload
        wire_payload = delta_payload(request, payload,
            [request.login_account.subject_id, sorted(grants), start, end, zone_name, chosen, learner_id], int(now.timestamp()) // 1800)
    else:
        wire_payload = payload
    response = _response(wire_payload, status)
    if background:
        response['ETag'] = f'"{payload["sync"]["version"]}"'
    return response
