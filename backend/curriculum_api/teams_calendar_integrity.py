"""Teams calendar integrity: what each session's meeting is, whether it is sound, and who did it.

Four separate questions are answered for every session of a module calendar,
and they are never folded into one field:

* **Meeting type** -- ``main`` (an occurrence of the module's recurring series),
  ``additional`` (an Additional Week Meeting, separate by design) or
  ``standalone`` (a session that sits on an event of its own, apart from the
  series learners were invited to).
* **Link integrity** -- ``verified``, ``link_conflict``, ``missing``,
  ``verification_required`` or ``verification_failed``.
* **Calendar membership** -- ``in_plan``, ``not_in_plan`` (still on Teams) or
  ``manually_cancelled``.
* **Lifecycle** -- the session's own status, plus any integrity issue with it
  (completed before it started, completed with no evidence).

Why this exists: a recurring occurrence Microsoft had deleted used to be
"restored" by quietly creating a standalone meeting with a new join link, and
learners ended up in two rooms. That creation is gone from every save path. A
missing occurrence is now reported here as *Missing from Teams -- resolution
required*, and only an explicit, previewed and confirmed resolution changes
anything.

Rules this module keeps:

* Reading health never calls Microsoft. It reads the LMS rows, the last saved
  status-check snapshot and the integrity event log; a stale snapshot is
  labelled stale, never presented as a fresh check.
* Nothing here cancels or deletes a Microsoft event, and nothing sends LMS
  email. The one resolution that writes to Microsoft (create a replacement) is
  explicit, previewed, confirmed, idempotent and says plainly that Microsoft
  may email the people on it.
* Historical attribution is never invented. A meeting with no recorded origin
  is shown as ``System -- original trigger unknown``.

The event log lives in ``curriculum.teams_calendar_integrity_events``
(``backend/sql/2026-10-08_teams_calendar_integrity_events.sql``). Until that
table is applied every write here is skipped with a warning and health says
attribution is unavailable; no save is ever failed for want of it.

This module is now a compatibility facade. The vocabulary, the pure values, run
judgement, session classification, the resolution preview, the event log, the
request attribution, the status-check snapshot, the Graph transport and the
reconcile and lifecycle notes live in ``curriculum_api/calendar_integrity/`` and are
re-exported below. What still reads ``curriculum_api.views`` (loading a calendar,
evidence, the resolutions and the three staff views) stays here, because context
layers may not import their app's ``views``. Callers and tests keep using
``curriculum_api.teams_calendar_integrity`` unchanged; ``forward_attribute_writes``
passes a patch of a re-exported name on to the module that now defines it.
"""
from __future__ import annotations

import functools
import hashlib  # noqa: F401 - teams_calendar_integrity stays the patch point
import json
import logging
import uuid  # noqa: F401 - teams_calendar_integrity stays the patch point
from datetime import datetime, timedelta, timezone
from urllib import parse as urllib_parse

from django.db import DatabaseError, connection, transaction

from curriculum_api.calendar_integrity.domain.integrity_vocabulary import (  # noqa: F401 - teams_calendar_integrity stays the patch point
    ACTIONS,
    ACTION_INTENTIONAL,
    ACTION_KEEP,
    ACTION_LABELS,
    ACTION_REASSOCIATE,
    ACTION_RECHECK,
    ACTION_REOPEN,
    ACTION_REPLACE,
    DEFAULT_PAGE_SIZE,
    EVENT_COMPLETED,
    EVENT_INTENTIONAL,
    EVENT_KEPT,
    EVENT_MISSING,
    EVENT_PREMATURE_RUN,
    EVENT_REASSOCIATED,
    EVENT_RECONCILED,
    EVENT_REOPENED,
    EVENT_REPLACEMENT,
    EVENT_REPLACEMENT_FAILED,
    EVENT_REPLACEMENT_UNCERTAIN,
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
    LIFECYCLE_TYPES,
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
    PREMATURE_CONFIRMED_GAP,
    RESOLUTION_EVENTS,
    STALE_AFTER,
)
from curriculum_api.calendar_integrity.domain.meeting_values import (  # noqa: F401 - teams_calendar_integrity stays the patch point
    as_utc,
    clean,
    iso,
    join_ref,
    meeting_reference,
    minute_key,
    parse_json,
    row_meeting_reference,
)
from curriculum_api.calendar_integrity.domain.run_judgement import (  # noqa: F401 - teams_calendar_integrity stays the patch point
    LATE_RUN_TOLERANCE,
    RUN_AFTER_SESSION,
    RUN_BEFORE_SESSION,
    RUN_TEST_OPEN,
    TEST_OPEN_SECONDS,
    completion_to_reopen,
    lifecycle_issues,
    lifecycle_state,
    off_schedule_runs,
    run_not_delivery,
    run_precedes_session,
    run_replaces_stored,
    stored_run_is_delivery,
)
from curriculum_api.calendar_integrity.domain.missing_occurrences import (  # noqa: F401 - teams_calendar_integrity stays the patch point
    missing_numbers,
    without_missing,
)
from curriculum_api.calendar_integrity.domain.session_classification import (  # noqa: F401 - teams_calendar_integrity stays the patch point
    build_health,
    category_warnings,
    classify_session,
    creation_event_for,
    describe_attribution,
    has_confirmed_issue,
    latest_reconcile,
    latest_verification,
    legitimate_links,
    matches_filter,
    meeting_type,
    membership,
    needs_attention,
    page_of,
    resolution_for,
    session_title,
    summarize,
    timeline_entry,
)
from curriculum_api.calendar_integrity.domain.resolution_preview import (  # noqa: F401 - teams_calendar_integrity stays the patch point
    ResolutionRefused,
    build_preview,
    preview_token,
    replacement_transaction_id,
    resolution_options,
)
from curriculum_api.calendar_integrity.infrastructure.request_attribution import (  # noqa: F401 - teams_calendar_integrity stays the patch point
    current_attribution,
    new_correlation_id,
)
from curriculum_api.calendar_integrity.infrastructure.integrity_log import (  # noqa: F401 - teams_calendar_integrity stays the patch point
    EVENTS_TABLE,
    _AVAILABLE,
    build_event,
    events_available,
    read_events,
    record_event,
    reset_availability,
)
from curriculum_api.calendar_integrity.infrastructure.sync_snapshot import (  # noqa: F401 - teams_calendar_integrity stays the patch point
    load_snapshot,
)
from curriculum_api.calendar_integrity.infrastructure.graph_reads import (  # noqa: F401 - teams_calendar_integrity stays the patch point
    graph,
    graph_instant,
)
from curriculum_api.calendar_integrity.application.reconcile_log import (  # noqa: F401 - teams_calendar_integrity stays the patch point
    known_missing_numbers,
    record_reconcile,
)
from curriculum_api.calendar_integrity.application.lifecycle_notes import (  # noqa: F401 - teams_calendar_integrity stays the patch point
    _NOTED_PREMATURE,
    note_completion,
    note_premature_run,
    note_reopened_by_sync,
)

logger = logging.getLogger(__name__)


# ------------------------------------------------------------ loading health


def load_calendar(live_session_id):
    from . import views as v

    series_rows = v.authoring_fetch_all(v.LIVE_SESSIONS_TABLE, 'id = %s', [live_session_id], ensure_tables=False)
    if not series_rows:
        raise LookupError('Calendar not found.')
    series = dict(series_rows[0])
    rows = v.authoring_fetch_all(v.LIVE_SESSION_OCCURRENCES_TABLE, 'live_session_id = %s', [live_session_id],
                                 'session_number asc', ensure_tables=False)
    additional = []
    module_id = clean(series.get('module_catalogue_id'))
    if module_id and clean(series.get('status')) != 'week-meeting':
        for extra in v.authoring_fetch_all(v.LIVE_SESSIONS_TABLE, 'module_catalogue_id = %s and status = %s',
                                           [module_id, 'week-meeting'], ensure_tables=False):
            extra_rows = v.authoring_fetch_all(v.LIVE_SESSION_OCCURRENCES_TABLE, 'live_session_id = %s',
                                               [extra['id']], 'session_number asc', ensure_tables=False)
            additional.append((dict(extra), extra_rows))
    module = {}
    if module_id:
        found = v.authoring_fetch_all(v.AUTHORING_MODULES_TABLE, 'module_catalogue_id = %s', [module_id], ensure_tables=False)
        module = dict(found[0]) if found else {}
    return series, rows, additional, module


def health_for(live_session_id, now=None):
    series, rows, additional, module = load_calendar(live_session_id)
    snapshot, checked_at = load_snapshot(live_session_id)
    ids = [clean(series.get('id')), *[clean(extra.get('id')) for extra, _rows in additional]]
    available = events_available()
    events = read_events(ids, limit=1000)
    return build_health(series, rows, additional, module, events=events, snapshot=snapshot,
                        checked_at=checked_at, now=now, log_available=available), (series, rows, events)


# ---------------------------------------------------------- session detail

def evidence_for(occurrence_id):
    from . import views as v

    if not occurrence_id:
        return {'attendanceRecords': 0, 'recordings': 0, 'transcripts': 0}
    try:
        with connection.cursor() as cursor:
            cursor.execute(f'SELECT count(*) FROM {v.authoring_table_name(v.LIVE_SESSION_ATTENDANCE_TABLE)} WHERE occurrence_id = %s',
                           [occurrence_id])
            attendance = cursor.fetchone()[0]
            cursor.execute(f'''SELECT artifact_type, count(*) FROM {v.authoring_table_name(v.LIVE_SESSION_ARTIFACTS_TABLE)}
                               WHERE occurrence_id = %s GROUP BY artifact_type''', [occurrence_id])
            artifacts = dict(cursor.fetchall())
    except DatabaseError:
        return {'attendanceRecords': None, 'recordings': None, 'transcripts': None}
    return {'attendanceRecords': int(attendance or 0), 'recordings': int(artifacts.get('recording') or 0),
            'transcripts': int(artifacts.get('transcript') or 0)}


def session_detail(health, row, events, series):
    number = int(row.get('session_number') or 0)
    session = next((item for item in health['sessions']
                    if item['occurrenceId'] == clean(row.get('id'))), None)
    if session is None:
        raise LookupError('Session not found.')
    own = [event for event in events if clean(event.get('live_session_id')) == clean(series.get('id'))
           and (event.get('session_number') in (None, number))]
    main = health['mainMeeting']
    separate = session['meeting']['joinRef'] != main['joinRef']
    return {
        **session,
        'module': health['module'],
        'mainMeeting': main,
        'actualStartUtc': iso(row.get('actual_start')),
        'actualEndUtc': iso(row.get('actual_end')),
        'attendanceReportLinked': bool(clean(row.get('attendance_report_id'))),
        'participantCount': int(row.get('participant_count') or 0),
        'createdAt': iso(row.get('created_at')),
        'updatedAt': iso(row.get('updated_at')),
        'evidence': evidence_for(clean(row.get('id'))),
        'separateFromMain': separate,
        'compare': {
            'main': {**main, 'membership': 'Recurring series master'},
            'session': {**session['meeting'],
                        'membership': {MEETING_MAIN: 'Occurrence of the recurring series',
                                       MEETING_STANDALONE: 'A separate event, not in the recurring series',
                                       MEETING_ADDITIONAL: 'Additional Week Meeting (separate by design)'}[session['meetingType']],
                        'startDateTimeUtc': session['startDateTimeUtc'], 'endDateTimeUtc': session['endDateTimeUtc']},
            'implications': ([
                'Learners using a previously saved link, an Outlook invitation or the Teams chat for the main series '
                'may enter a different meeting room from those using this session’s link.',
                'Changing the LMS join link does not update Outlook invitations people already hold.',
            ] if separate and session['meetingType'] != MEETING_ADDITIONAL else []),
        },
        'auditHistory': [timeline_entry(event) for event in own if event.get('event_type') not in LIFECYCLE_TYPES],
        'statusHistory': [timeline_entry(event) for event in own if event.get('event_type') in LIFECYCLE_TYPES],
        'resolutions': resolution_options(session),
    }


# ----------------------------------------------- Microsoft reads for resolutions


def owner_key(series):
    from . import views as v
    organizer = clean(series.get('organizer_email')) or v.teams_meeting_default_organizer()
    return urllib_parse.quote(organizer, safe='')


def series_instance_on(series, row, request=None):
    """The recurring series' instance on this session's start, read-only. None when absent."""
    request = request or graph()
    start = as_utc(row.get('scheduled_start'))
    end = as_utc(row.get('scheduled_end'))
    query = urllib_parse.urlencode({'startDateTime': (start - timedelta(hours=2)).isoformat(),
                                    'endDateTime': (end + timedelta(hours=2)).isoformat(), '$top': 50})
    path = f'users/{owner_key(series)}/events/{urllib_parse.quote(clean(series.get("graph_event_id")), safe="")}/instances?{query}'
    response = request('GET', path) or {}
    for item in response.get('value') or []:
        if minute_key(graph_instant(item, 'start')) == minute_key(start) and item.get('isCancelled') is not True:
            return item
    return None


def separate_events_at(series, row, request=None, transaction_id=''):
    """Single events on the organiser's calendar at this session's time: possible existing replacements."""
    request = request or graph()
    start = as_utc(row.get('scheduled_start'))
    end = as_utc(row.get('scheduled_end'))
    query = urllib_parse.urlencode({'startDateTime': (start - timedelta(hours=1)).isoformat(),
                                    'endDateTime': (end + timedelta(hours=1)).isoformat(), '$top': 50})
    response = request('GET', f'users/{owner_key(series)}/calendarView?{query}') or {}
    found = []
    for item in response.get('value') or []:
        if item.get('isCancelled') is True or clean(item.get('type')) not in ('singleInstance', ''):
            continue
        same_transaction = transaction_id and clean(item.get('transactionId')) == transaction_id
        same_slot = (minute_key(graph_instant(item, 'start')) == minute_key(start)
                     and clean((item.get('onlineMeeting') or {}).get('joinUrl')))
        if same_transaction or same_slot:
            found.append({'eventId': clean(item.get('id')), 'subject': clean(item.get('subject')),
                          'joinRef': join_ref((item.get('onlineMeeting') or {}).get('joinUrl')),
                          'joinUrl': clean((item.get('onlineMeeting') or {}).get('joinUrl')),
                          'startDateTimeUtc': iso(graph_instant(item, 'start')),
                          'createdByThisLms': bool(same_transaction)})
    return found


# ------------------------------------------------------ executing resolutions


def lock_row(live_session_id, occurrence_id):
    from . import views as v
    if connection.vendor == 'postgresql':
        with connection.cursor() as cursor:
            cursor.execute(f'SELECT id FROM {v.authoring_table_name(v.LIVE_SESSION_OCCURRENCES_TABLE)} WHERE id = %s FOR UPDATE',
                           [occurrence_id])
    rows = v.authoring_fetch_all(v.LIVE_SESSION_OCCURRENCES_TABLE, 'id = %s and live_session_id = %s',
                                 [occurrence_id, live_session_id], ensure_tables=False)
    if not rows:
        raise ResolutionRefused('Session not found.', status=404)
    return dict(rows[0])


def execute_resolution(live_session_id, occurrence_id, action, token, *, request=None):
    """Run one confirmed resolution. Re-checks state under a row lock first."""
    from . import views as v

    correlation = new_correlation_id()
    request = request or graph()
    # Written after the transaction: an uncertain Microsoft outcome must stay on
    # record even though the refusal that reports it rolls the LMS write back.
    deferred = []

    def note(event_type, **kwargs):
        deferred.append((event_type, kwargs))

    try:
        return _execute(live_session_id, occurrence_id, action, token, request, correlation, note)
    finally:
        for event_type, kwargs in deferred:
            record_event(live_session_id, event_type, **kwargs)


def _execute(live_session_id, occurrence_id, action, token, request, correlation, note):
    from . import views as v

    health, (series, _rows, events) = health_for(live_session_id)
    session = next((item for item in health['sessions'] if item['occurrenceId'] == occurrence_id
                    and item['liveSessionId'] == clean(series.get('id'))), None)
    if session is None:
        raise ResolutionRefused('Session not found.', status=404)
    with transaction.atomic():
        row = lock_row(live_session_id, occurrence_id)
        if preview_token(row, action) != token:
            raise ResolutionRefused('This session changed since the review was opened. Review it again before confirming.',
                                    code='resolution_stale')
        preview = build_preview(action, session, row, series, evidence_for(occurrence_id))
        if preview['blocked']:
            raise ResolutionRefused(preview['blocked'], code='resolution_blocked')
        before = row_meeting_reference(row)
        common = {'session_number': row.get('session_number'), 'module_catalogue_id': clean(series.get('module_catalogue_id')),
                  'correlation_id': correlation, 'trigger': 'Calendar health resolution'}
        if action == ACTION_KEEP:
            note(EVENT_KEPT, before=before, after=before, detail={'integrity': session['integrity']}, **common)
            return {'resolved': True, 'action': action}
        if action == ACTION_INTENTIONAL:
            event_id = clean(row.get('graph_event_id'))
            event = request('GET', f'users/{owner_key(series)}/events/{urllib_parse.quote(event_id, safe="")}')
            link = clean(((event or {}).get('onlineMeeting') or {}).get('joinUrl'))
            if not event or event.get('isCancelled') or link != clean(row.get('join_url')):
                raise ResolutionRefused('Microsoft did not confirm this separate meeting with the saved link, so it was '
                                        'not marked intentional. Nothing was changed.', code='resolution_unverified')
            note(EVENT_INTENTIONAL, before=before, after=before,
                         detail={'verifiedAt': iso(datetime.now(timezone.utc))}, **common)
            return {'resolved': True, 'action': action}
        if action == ACTION_REASSOCIATE:
            instance = series_instance_on(series, row, request)
            if instance is None:
                raise ResolutionRefused('Microsoft has no occurrence of the recurring series on this date, so there is '
                                        'nothing to reassociate with. Nothing was changed.', code='resolution_no_occurrence')
            link = clean((instance.get('onlineMeeting') or {}).get('joinUrl'))
            if link and link != clean(series.get('join_url')):
                raise ResolutionRefused('The series occurrence has a different join link from the saved series.',
                                        code='resolution_unverified')
            update = {'graph_event_id': clean(series.get('graph_event_id')), 'join_url': clean(series.get('join_url')),
                      'online_meeting_id': '', 'updated_at': datetime.utcnow()}
            v.update_authoring_rows(v.LIVE_SESSION_OCCURRENCES_TABLE, 'id = %s', [occurrence_id], update)
            after = meeting_reference(update['graph_event_id'], update['join_url'], '')
            note(EVENT_REASSOCIATED, before=before, after=after,
                         detail={'instanceId': clean(instance.get('id')), 'separateMeetingLeftOnTeams': before['eventId']},
                         **common)
            return {'resolved': True, 'action': action}
        if action == ACTION_REOPEN:
            v.update_authoring_rows(v.LIVE_SESSION_OCCURRENCES_TABLE, 'id = %s', [occurrence_id],
                                    {'status': 'scheduled', 'updated_at': datetime.utcnow()})
            note(EVENT_REOPENED, before=before, after=before,
                         detail={'statusBefore': clean(row.get('status')), 'statusAfter': 'scheduled',
                                 'actualStart': iso(row.get('actual_start')), 'actualEnd': iso(row.get('actual_end')),
                                 'issues': [issue['code'] for issue in session['lifecycleIssues']]}, **common)
            return {'resolved': True, 'action': action}
        if action == ACTION_REPLACE:
            return create_replacement(series, row, before, common, request, note)
    raise ResolutionRefused('Unknown action.', status=400)


def create_replacement(series, row, before, common, request, note):
    """The only path that creates a separate meeting for a missing occurrence -- explicit and confirmed.

    Idempotent three ways: the row lock above serialises concurrent confirms;
    the deterministic ``transactionId`` lets Microsoft de-duplicate a retried
    POST; and before every POST the organiser's calendar is read for a meeting
    already at this slot (including one an earlier, timed-out attempt created),
    which is reported instead of creating another.
    """
    from . import views as v
    from .teams_update_guard import graph_failure_outcome

    live_session_id = clean(series.get('id'))
    if series_instance_on(series, row, request) is not None:
        raise ResolutionRefused('Microsoft now shows this occurrence in the recurring series, so it is no longer '
                                'missing. Re-check instead; nothing was created.', code='resolution_not_missing')
    transaction_id = replacement_transaction_id(live_session_id, row)
    existing = separate_events_at(series, row, request, transaction_id)
    if existing:
        raise ResolutionRefused('A separate Teams meeting already exists at this time, so another was not created. '
                                'Review it before deciding.', code='resolution_existing_meeting', existing=existing)
    invited = list(dict.fromkeys([
        *v.teams_series_email_list(series.get('co_organizers')),
        *v.teams_series_email_list(series.get('presenters')),
        *v.teams_series_email_list(series.get('attendees')),
    ]))
    target = {'session_number': int(row.get('session_number') or 0),
              'start': as_utc(row.get('scheduled_start')), 'end': as_utc(row.get('scheduled_end'))}
    title = clean(series.get('module_title')) or 'Live session'
    try:
        created = request('POST', f'users/{owner_key(series)}/events',
                          payload=v.teams_single_occurrence_payload(title, target, invited, transaction_id),
                          extra_headers=v.GRAPH_SILENT_INVITE_HEADERS)
    except RuntimeError as exc:
        outcome = graph_failure_outcome(exc)
        note(EVENT_REPLACEMENT_UNCERTAIN if outcome == 'unknown' else EVENT_REPLACEMENT_FAILED,
             before=before, outcome='unknown' if outcome == 'unknown' else 'failed',
                     detail={'transactionId': transaction_id, 'error': clean(exc)[:500]}, **common)
        raise ResolutionRefused(
            ('Microsoft did not confirm whether the meeting was created. Nothing more was sent. Review the session '
             'again: the review reads Microsoft first and will show the meeting if it exists.')
            if outcome == 'unknown' else 'Microsoft refused to create the meeting. Nothing was changed.',
            status=502, code='resolution_uncertain' if outcome == 'unknown' else 'resolution_failed')
    options = {
        'organizer': clean(series.get('organizer_email')),
        'recording': clean(series.get('recording')).lower() or 'none',
        'lobby_bypass': clean(series.get('lobby_bypass')).lower() or 'invited',
        'spoken_language': clean(series.get('spoken_language')) or 'en-GB',
        'presenters': v.teams_series_email_list(series.get('presenters')),
        'co_organizers': v.teams_series_email_list(series.get('co_organizers')),
    }
    detail = v.teams_standalone_occurrence_meeting(owner_key(series), created, target, invited, options)
    option_warnings = detail.pop('warnings', [])
    v.persist_recreated_occurrence_details(live_session_id, [detail])
    after = meeting_reference(detail.get('graph_event_id'), detail.get('join_url'), detail.get('online_meeting_id'))
    note(EVENT_REPLACEMENT, before=before, after=after,
                 detail={'transactionId': transaction_id, 'optionWarnings': len(option_warnings)}, **common)
    return {'resolved': True, 'action': ACTION_REPLACE, 'meeting': after,
            'warnings': [clean(item.get('message')) for item in option_warnings if isinstance(item, dict)]}


def recheck_occurrence(live_session_id, occurrence_id, request=None):
    """Read-only: is the missing occurrence in the series now? Records the answer; changes nothing in Microsoft."""
    from . import views as v

    series_rows = v.authoring_fetch_all(v.LIVE_SESSIONS_TABLE, 'id = %s', [live_session_id], ensure_tables=False)
    rows = v.authoring_fetch_all(v.LIVE_SESSION_OCCURRENCES_TABLE, 'id = %s and live_session_id = %s',
                                 [occurrence_id, live_session_id], ensure_tables=False)
    if not series_rows or not rows:
        raise ResolutionRefused('Session not found.', status=404)
    series, row = dict(series_rows[0]), dict(rows[0])
    instance = series_instance_on(series, row, request)
    number = int(row.get('session_number') or 0)
    reconcile = latest_reconcile(read_events([live_session_id], limit=200))
    missing = [item for item in ((reconcile or {}).get('detail') or {}).get('missing') or []]
    if instance is not None:
        missing = [item for item in missing if int(item.get('sessionNumber') or 0) != number]
    record_event(live_session_id, EVENT_RECONCILED, session_number=number,
                 module_catalogue_id=clean(series.get('module_catalogue_id')), trigger='Calendar health re-check',
                 detail={'missing': missing, 'source': 'recheck'}, outcome='attention' if missing else 'success')
    return {'present': instance is not None, 'sessionNumber': number}


# --------------------------------------------------------------------- views

def _json(result, status=200):
    from django.http import JsonResponse
    return JsonResponse(result, status=status)


def staff_view(method):
    """Admin/staff only, one HTTP method. Imported lazily so the save paths that
    import this module never pull the login stack in with them."""
    def decorator(view):
        @functools.wraps(view)
        def wrapped(request, *args, **kwargs):
            from django.views.decorators.http import require_http_methods
            from login.permissions import require_role
            return require_role('admin', 'staff')(require_http_methods([method])(view))(request, *args, **kwargs)
        return wrapped
    return decorator


@staff_view('GET')
def calendar_health(request, live_session_id):
    """Read-only. Reads LMS rows, the saved status check and the integrity log; never Microsoft."""
    try:
        health, _context = health_for(live_session_id)
    except LookupError:
        return _json({'error': 'Calendar not found.'}, 404)
    listing = page_of(health['sessions'], request.GET.get('filter') or 'all',
                      request.GET.get('page') or 1, request.GET.get('pageSize') or DEFAULT_PAGE_SIZE)
    return _json({**{key: value for key, value in health.items() if key != 'sessions'}, 'sessions': listing,
                  'readOnly': True})


@staff_view('GET')
def calendar_health_session(request, live_session_id, occurrence_id):
    """Read-only drawer data for one session: meeting identity, evidence, comparison, history."""
    try:
        health, (series, rows, events) = health_for(live_session_id)
    except LookupError:
        return _json({'error': 'Calendar not found.'}, 404)
    row = next((row for row in rows if clean(row.get('id')) == clean(occurrence_id)), None)
    if row is None:
        # An additional meeting's session is read under its own calendar id.
        from . import views as v
        found = v.authoring_fetch_all(v.LIVE_SESSION_OCCURRENCES_TABLE, 'id = %s', [occurrence_id], ensure_tables=False)
        row = dict(found[0]) if found else None
        if row is not None:
            owners = v.authoring_fetch_all(v.LIVE_SESSIONS_TABLE, 'id = %s', [row.get('live_session_id')], ensure_tables=False)
            if not owners or clean(owners[0].get('module_catalogue_id')) != health['module']['moduleCatalogueId']:
                row = None
            else:
                series = dict(owners[0])
    if row is None:
        return _json({'error': 'Session not found.'}, 404)
    try:
        detail = session_detail(health, row, events, series)
    except LookupError:
        return _json({'error': 'Session not found.'}, 404)
    detail['resolutions'] = resolution_options(detail)
    return _json({'session': detail, 'readOnly': True})


@staff_view('POST')
def calendar_health_resolution(request, live_session_id):
    """Preview (default) or confirm one resolution.

    ``{"occurrenceId", "action"}`` previews: it reads nothing from Microsoft and
    changes nothing. ``{"confirm": true, "previewToken": ...}`` runs it, and only
    against the exact state the preview was made from.
    """
    try:
        body = json.loads(request.body or b'{}')
    except ValueError:
        return _json({'error': 'A valid JSON body is required.'}, 400)
    if not isinstance(body, dict):
        return _json({'error': 'A valid JSON body is required.'}, 400)
    occurrence_id = clean(body.get('occurrenceId'))
    action = clean(body.get('action'))
    if action not in ACTIONS or not occurrence_id:
        return _json({'error': 'Choose a session and a supported action.'}, 400)
    try:
        if action == ACTION_RECHECK:
            return _json(recheck_occurrence(live_session_id, occurrence_id))
        health, (series, rows, _events) = health_for(live_session_id)
        row = next((row for row in rows if clean(row.get('id')) == occurrence_id), None)
        session = next((item for item in health['sessions'] if item['occurrenceId'] == occurrence_id
                        and item['liveSessionId'] == clean(series.get('id'))), None)
        if row is None or session is None:
            return _json({'error': 'Session not found.'}, 404)
        if not body.get('confirm'):
            return _json({'preview': build_preview(action, session, row, series, evidence_for(occurrence_id))})
        from coach_api.shared.infrastructure.graph_client import has_graph_credentials
        if action in (ACTION_INTENTIONAL, ACTION_REASSOCIATE, ACTION_REPLACE) and not has_graph_credentials():
            return _json({'error': 'Microsoft Graph credentials are not configured.'}, 503)
        result = execute_resolution(live_session_id, occurrence_id, action, clean(body.get('previewToken')))
        from . import views as v
        try:
            v.invalidate_curriculum_cache()
        except Exception:
            pass
        return _json(result)
    except LookupError:
        return _json({'error': 'Calendar not found.'}, 404)
    except ResolutionRefused as refusal:
        return _json({'error': str(refusal), **refusal.extra}, refusal.status)
    except RuntimeError as exc:
        logger.warning('Calendar health resolution could not read Microsoft: %s', exc)
        return _json({'error': 'Microsoft could not be read, so nothing was changed.', 'detail': clean(exc)[:300]}, 502)


from .calendar_integrity.facade_forwarding import forward_attribute_writes  # noqa: E402 - must run after every re-export

forward_attribute_writes(__name__, contexts=("calendar_integrity",))
