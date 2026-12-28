"""Every saved live-session recording, filed by module delivery and week.

One page for whoever looks after recordings: narrow by programme, cohort,
group, module and week, and play or download what Teams recorded there. Each
entry is one delivery (a module record is one group's delivery) carrying its
programme, cohort and group, so the page can show everything under any level.
Read only. Nothing here calls Graph, lists Azure, starts a sync or touches a
meeting; playback and download go through the existing staff file route
(``session_results.admin_content``). Every status below comes from rows a sync
already persisted, so loading the page never costs a Microsoft or storage call.

A recording belongs to the week whose live-session component owns its
occurrence. That pairing is the one ``attach_teams_meeting_to_module_weeks``
writes onto the component (``teamsOccurrenceId``, else series + session
number), and an additional week meeting is found by its own
``extraTeamsLiveSessionId``. Session numbers are never counted against weeks:
a gap or a cancellation would slide every later recording onto the wrong week.
A recording no component claims is still listed, under "Not matched to a week",
rather than dropped.

A deleted (archived) module keeps its recordings. They are listed, flagged
``archived``, under the weeks that were deleted together with the module; the
page shows them only when asked and never counts them with running modules.

Graph can list one recording under two ids (same call, same content
correlation id, same start and end; the saved files are byte-identical). Such
copies are shown once, with ``duplicateCount`` saying how many more are stored.
"""
import json
import threading
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.db import DatabaseError, InterfaceError, OperationalError
from django.http import JsonResponse
from django.views.decorators.http import require_GET
from login.permissions import require_role

from ...meetings.domain.session_media_policy import artifact_metadata, teaching_exclusion
from ...meetings.infrastructure.session_component_identity import TIMEZONE_ALIASES
from ...session_results import read, unavailable
from ...catalogue.infrastructure.week_visibility import visible_child_sql
from ...session_results_policy import instant

# A module keeps its programme / cohort / group by id; the names are theirs.
MODULES_SQL = '''SELECT m.module_catalogue_id, m.title, p.name AS programme_name, mc.cohort_name,
        mg.group_name, m.status, p.status AS programme_status
    FROM curriculum.modules m
    LEFT JOIN curriculum.programmes p ON p.programme_id=m.programme_id
    LEFT JOIN curriculum.cohorts mc ON mc.cohort_id=m.cohort_id
    LEFT JOIN curriculum.groups mg ON mg.group_id=m.group_id
    ORDER BY p.name, mc.cohort_name, mg.group_name, m.title, m.module_catalogue_id'''

# Same series filter as the module Sessions tab, so both list the same recordings.
# The library only needs provider state and visibility. The remaining artifact
# metadata contains Graph/import payloads that are never returned by this page.
# Preserve legacy non-object JSON for artifact_metadata's existing decoder.
RECORDINGS_SQL = '''SELECT a.id AS artifact_id, a.created_datetime, a.end_datetime,
        CASE WHEN jsonb_typeof(a.metadata)='object' THEN jsonb_build_object(
            'lmsBunnyRecording', a.metadata -> 'lmsBunnyRecording',
            'lmsHiddenFromLearners', a.metadata -> 'lmsHiddenFromLearners'
        ) ELSE a.metadata END AS metadata,
        a.call_id, a.content_correlation_id,
        o.id AS occurrence_id, o.live_session_id AS series_id, o.session_number, o.scheduled_start,
        s.timezone AS series_timezone,
        m.module_catalogue_id, r.status AS archive_status
    FROM curriculum.live_session_artifacts a
    JOIN curriculum.live_session_occurrences o ON o.id=a.occurrence_id
    JOIN curriculum.live_sessions s ON s.id=o.live_session_id
    JOIN curriculum.modules m ON m.module_catalogue_id=s.module_catalogue_id
    LEFT JOIN curriculum.session_result_archive r ON r.artifact_id=a.id
    WHERE a.artifact_type='recording' AND s.status NOT IN ('deleted','superseded','failed')
      AND NOT (coalesce(a.metadata->'lmsRetainedDuplicate'->'version'='1'::jsonb,false)
          AND jsonb_typeof(a.metadata->'lmsRetainedDuplicate'->'targetOccurrenceId')='string'
          AND coalesce(a.metadata->'lmsRetainedDuplicate'->>'targetOccurrenceId','') NOT IN ('',a.occurrence_id))
    ORDER BY o.scheduled_start, a.created_datetime, a.id'''

# Every query here reaches its weeks/components through their module
# (module_catalogue_id): content outside a module -- a free course's weeks --
# is never part of a module's recordings.
#
# A running module's live weeks; an archived module's weeks as they stood when
# it was deleted (deleting a module soft-deletes its weeks in the same moment).
# The learner-facing rule (week_visibility): live rows, plus the rows history
# says were archived with the module, in the same moment.
_KEPT_WITH_MODULE = visible_child_sql('x')

WEEKS_SQL = '''SELECT x.id, x.module_catalogue_id, x.week_number, x.title, x.display_order
    FROM curriculum.weeks x JOIN curriculum.modules m ON m.module_catalogue_id=x.module_catalogue_id
    WHERE x.module_catalogue_id=ANY(%s) AND ''' + _KEPT_WITH_MODULE + '''
    ORDER BY x.display_order, x.week_number, x.id'''

# Only transfer settings consumed by this read-only library. Full component settings
# contain meeting payloads that are large and never used here. Omit null scalar
# settings: every consumer uses .get(), so absent and null are equivalent. Keep
# non-object legacy JSON unchanged for _settings's existing decoding semantics.
LIVE_COMPONENTS_SQL = '''SELECT x.id AS component_id, x.week_id, x.module_catalogue_id, CASE WHEN jsonb_typeof(x.settings_json)='object' THEN jsonb_strip_nulls(jsonb_build_object(
            'teamsOccurrenceId', x.settings_json -> 'teamsOccurrenceId',
            'teamsLiveSessionId', x.settings_json -> 'teamsLiveSessionId',
            'teamsSessionNumber', x.settings_json -> 'teamsSessionNumber',
            'extraTeamsLiveSessionId', x.settings_json -> 'extraTeamsLiveSessionId',
            'recordingSeriesId', x.settings_json -> 'recordingSeriesId',
            'recordingDate', x.settings_json -> 'recordingDate'
        )) ELSE x.settings_json END AS settings_json
    FROM curriculum.components x JOIN curriculum.modules m ON m.module_catalogue_id=x.module_catalogue_id
    WHERE x.module_catalogue_id=ANY(%s)
    AND (x.type IN ('live-session','live_session') OR x.settings_json->>'recordingSeriesId' IS NOT NULL)
    AND ''' + _KEPT_WITH_MODULE + '''
    ORDER BY x.display_order, x.id'''

# Read component identities once for ownership, attention and the calendar.
# These views have different archive/week rules and ordering: retain explicit
# eligibility flags and database sort ranks rather than broadening any view.
# Positional values avoid repeating these long JSON keys for every component
# over the remote DB connection. Legacy non-object JSON stays on its own path.
COMPONENT_SETTING_KEYS = (
    'teamsOccurrenceId', 'teamsLiveSessionId', 'teamsSessionNumber',
    'extraTeamsLiveSessionId', 'recordingSeriesId', 'recordingDate',
    'sessionDateTimeUtc', 'teamsStartDateTimeUtc', 'sessionDate', 'sessionTime',
    'sessionTimeZone', 'durationMinutes', 'teamsDurationMinutes',
)

LIBRARY_COMPONENTS_SQL = '''WITH candidates AS (
    SELECT c.id AS component_id, c.title AS component_title, c.week_id,
        c.module_catalogue_id,
        CASE WHEN jsonb_typeof(c.settings_json)='object' THEN jsonb_strip_nulls(jsonb_build_array(
            ''' + ', '.join("c.settings_json -> '" + key + "'" for key in COMPONENT_SETTING_KEYS) + '''
        )) END AS settings_values,
        CASE WHEN jsonb_typeof(c.settings_json)<>'object' THEN c.settings_json END AS settings_json,
        w.week_number, w.title AS week_title, w.module_catalogue_id AS week_module_catalogue_id,
        (c.module_catalogue_id=ANY(%s) AND ''' + _KEPT_WITH_MODULE.replace('x.', 'c.') + ''') AS recording_owner,
        (c.type IN ('live-session','live_session') AND c.status NOT IN ('inactive','archived')
          AND w.id IS NOT NULL AND w.status NOT IN ('inactive','archived')
          AND m.status NOT IN ('inactive','archived')) AS attention_component,
        (c.type IN ('live-session','live_session') AND w.module_catalogue_id=c.module_catalogue_id
          AND ''' + _KEPT_WITH_MODULE.replace('x.', 'c.') + '''
          AND ''' + _KEPT_WITH_MODULE.replace('x.', 'w.') + ''') AS calendar_component,
        row_number() OVER (ORDER BY c.display_order, c.id) AS owner_order,
        row_number() OVER (ORDER BY w.display_order, w.week_number, c.display_order, c.id) AS attention_order
    FROM curriculum.components c
    JOIN curriculum.modules m ON m.module_catalogue_id=c.module_catalogue_id
    LEFT JOIN curriculum.weeks w ON w.id=c.week_id
    WHERE (c.type IN ('live-session','live_session') OR c.settings_json->>'recordingSeriesId' IS NOT NULL)
)
SELECT * FROM candidates
WHERE recording_owner OR attention_component OR calendar_component
ORDER BY component_id'''

# Scheduled sessions, with what the last results sync of their meeting reported.
# Send the recurring series link once, plus any occurrence-specific override.
# expand_occurrence_links restores the existing per-occurrence projection.
OCCURRENCES_SQL = '''SELECT o.id, o.live_session_id, o.session_number, o.scheduled_start, o.scheduled_end,
        o.status, o.actual_start, s.status AS series_status, j.state AS job_state, j.finished_at AS job_finished_at,
        s.module_catalogue_id, s.module_title AS series_module_title, s.timezone AS series_timezone,
        CASE WHEN NULLIF(o.join_url, '') IS DISTINCT FROM s.join_url
            THEN NULLIF(o.join_url, '') END AS join_url,
        CASE WHEN row_number() OVER (PARTITION BY s.id ORDER BY o.id)=1
            THEN s.join_url END AS series_join_url
    FROM curriculum.live_session_occurrences o
    JOIN curriculum.live_sessions s ON s.id=o.live_session_id
    LEFT JOIN curriculum.session_result_jobs j ON j.live_session_id=s.id
    WHERE o.scheduled_start IS NOT NULL AND s.status NOT IN ('deleted','superseded','failed')'''

# Pack database rows positionally for one consistent read of the library. This
# avoids five remote round trips and repeated JSON field names; the HTTP
# payload is still assembled by the same projection functions below.
LIBRARY_DATASETS = {
    'modules': (MODULES_SQL, ('module_catalogue_id', 'title', 'programme_name', 'cohort_name',
                            'group_name', 'status', 'programme_status')),
    'recordings': ('SELECT * FROM recording_rows', ('artifact_id', 'created_datetime', 'end_datetime',
        'metadata', 'call_id', 'content_correlation_id', 'occurrence_id', 'series_id', 'session_number',
        'scheduled_start', 'series_timezone', 'module_catalogue_id', 'archive_status')),
    'weeks': (WEEKS_SQL, ('id', 'module_catalogue_id', 'week_number', 'title', 'display_order')),
    'components': (LIBRARY_COMPONENTS_SQL, ('component_id', 'component_title', 'week_id', 'module_catalogue_id',
        'settings_values', 'settings_json', 'week_number', 'week_title', 'week_module_catalogue_id',
        'recording_owner', 'attention_component', 'calendar_component', 'owner_order', 'attention_order')),
    'occurrences': (OCCURRENCES_SQL, ('id', 'live_session_id', 'session_number', 'scheduled_start', 'scheduled_end',
        'status', 'actual_start', 'series_status', 'job_state', 'job_finished_at', 'module_catalogue_id',
        'series_module_title', 'series_timezone', 'join_url', 'series_join_url')),
}
LIBRARY_DATASET_ORDER = {
    'modules': 'x.programme_name, x.cohort_name, x.group_name, x.title, x.module_catalogue_id',
    'recordings': 'x.scheduled_start, x.created_datetime, x.artifact_id',
    'weeks': 'x.display_order, x.week_number, x.id',
    'components': 'x.component_id',
    'occurrences': 'x.live_session_id, x.id',
}


def library_snapshot_sql():
    queries = []
    for name, (sql, columns) in LIBRARY_DATASETS.items():
        sql = sql.replace('%s', 'ARRAY(SELECT DISTINCT module_catalogue_id FROM recording_rows)')
        fields = ', '.join('r.' + column for column in columns)
        queries.append("SELECT '" + name + "' AS source, COALESCE(jsonb_agg(jsonb_build_array(" + fields
            + ") ORDER BY r._position), '[]'::jsonb) AS rows FROM "
            + '(SELECT row_number() OVER (ORDER BY ' + LIBRARY_DATASET_ORDER[name]
            + ') AS _position, x.* FROM (' + sql + ') x) r')
    return 'WITH recording_rows AS MATERIALIZED (' + RECORDINGS_SQL + ') ' + ' UNION ALL '.join(queries)


LIBRARY_SNAPSHOT_SQL = library_snapshot_sql()

# Verify every dataset against a fresh database snapshot on every request, but
# only transfer its rows when their content changed. Hashing happens beside the
# data, where the full query takes much less time than transferring its result.
LIBRARY_VALIDATED_SNAPSHOT_SQL = '''WITH snapshot AS MATERIALIZED (''' + LIBRARY_SNAPSHOT_SQL + '''),
    fingerprinted AS MATERIALIZED (
        SELECT source, rows, encode(sha256(convert_to(rows::text, 'UTF8')), 'hex') AS version
        FROM snapshot
    )
    SELECT source, version,
        CASE WHEN version = (%s::jsonb ->> source) THEN NULL ELSE rows END AS rows
    FROM fingerprinted'''

_library_snapshot_cache = {}
_library_snapshot_lock = threading.Lock()
# At most five immutable JSON strings per process; oversized datasets simply
# continue to transfer normally. This cache never replaces the database check.
SNAPSHOT_CACHE_DATASET_BYTES = 2 * 1024 * 1024


def read_library_snapshot():
    with _library_snapshot_lock:
        known = dict(_library_snapshot_cache)
    versions = {name: entry[0] for name, entry in known.items()}
    rows = read(LIBRARY_VALIDATED_SNAPSHOT_SQL, [json.dumps(versions)])
    resolved, updates = [], {}
    for row in rows:
        name, version, values = row['source'], row['version'], row['rows']
        if name not in LIBRARY_DATASETS or name in updates:
            raise DatabaseError('Invalid library snapshot datasets.')
        if values is None:
            previous = known.get(name)
            if previous is None or previous[0] != version:
                raise DatabaseError('The library snapshot could not be validated.')
            text = previous[1]
        else:
            text = values if isinstance(values, str) else json.dumps(values)
        resolved.append({'source': name, 'rows': text})
        updates[name] = (version, text) if len(text.encode('utf-8')) <= SNAPSHOT_CACHE_DATASET_BYTES else None
    snapshot = library_snapshot(resolved)
    if snapshot.keys() != LIBRARY_DATASETS.keys():
        raise DatabaseError('Incomplete library snapshot datasets.')
    # Decode before publishing cache entries. Each response owns its decoded
    # rows, including nested metadata; projection functions can modify them.
    with _library_snapshot_lock:
        for name, entry in updates.items():
            if entry is None:
                _library_snapshot_cache.pop(name, None)
            else:
                _library_snapshot_cache[name] = entry
    return snapshot


def library_snapshot(rows):
    datasets = {}
    for row in rows:
        name = row['source']
        columns = LIBRARY_DATASETS[name][1]
        # Django's Postgres adapter returns raw JSON text; direct psycopg
        # readers can supply an already decoded list.
        values = json.loads(row['rows']) if isinstance(row['rows'], str) else row['rows']
        datasets[name] = [dict(zip(columns, value)) for value in values]
    return datasets

# Teams can take a while to publish a recording after a meeting ends. A session
# is judged only after this, and only by a sync that finished after it.
RECORDING_PROCESSING = timedelta(hours=2)
DEFAULT_SESSION_LENGTH = timedelta(hours=2)
# A run this far from the scheduled start was not this session's delivery.
RUN_DATE_TOLERANCE = timedelta(hours=12)


def _settings(value):
    if isinstance(value, dict):
        return value
    try:
        decoded = json.loads(value or '')
    except (TypeError, ValueError):
        return {}
    return decoded if isinstance(decoded, dict) else {}


def _text(value):
    return str(value or '').strip()


def week_owners(components):
    """Which week owns each occurrence, series session, and dated recording."""
    by_occurrence, by_session, by_extra_series, by_recording_day = {}, {}, {}, {}
    for row in components:
        settings, week_id = _settings(row.get('settings_json')), row.get('week_id')
        occurrence = _text(settings.get('teamsOccurrenceId'))
        series, number = _text(settings.get('teamsLiveSessionId')), _text(settings.get('teamsSessionNumber'))
        extra = _text(settings.get('extraTeamsLiveSessionId'))
        if occurrence:
            by_occurrence.setdefault(occurrence, week_id)
        if series and number:
            by_session.setdefault((series, number), week_id)
        if extra:
            by_extra_series.setdefault(extra, week_id)
        recording_series = _text(settings.get('recordingSeriesId'))
        recording_day = _text(settings.get('recordingDate'))
        if recording_series and recording_day:
            by_recording_day.setdefault((recording_series, recording_day), week_id)
        elif series and recording_day:
            by_recording_day.setdefault((series, recording_day), week_id)
    return by_occurrence, by_session, by_extra_series, by_recording_day


def recording_week(row, owners):
    by_occurrence, by_session, by_extra_series, by_recording_day = owners
    recorded = instant(row.get('created_datetime')) if row.get('created_datetime') else None
    day = recorded.astimezone(ZoneInfo('Europe/London')).date().isoformat() if recorded else ''
    return (by_recording_day.get((_text(row.get('series_id')), day))
            or by_occurrence.get(_text(row.get('occurrence_id')))
            or by_session.get((_text(row.get('series_id')), _text(row.get('session_number'))))
            or by_extra_series.get(_text(row.get('series_id'))))


def _iso(value):
    moment = instant(value) if value else None
    return moment.isoformat().replace('+00:00', 'Z') if moment else None


def _component_start(settings):
    """The authored instant; never invent a time from a date alone."""
    explicit = settings.get('sessionDateTimeUtc') or settings.get('teamsStartDateTimeUtc')
    if explicit:
        try:
            return instant(explicit)
        except (TypeError, ValueError):
            return None
    date, clock = _text(settings.get('sessionDate')), _text(settings.get('sessionTime'))
    if not date or not clock:
        return None
    try:
        zone = ZoneInfo(_text(settings.get('sessionTimeZone')) or 'Europe/London')
        return datetime.fromisoformat(f'{date}T{clock}').replace(tzinfo=zone).astimezone(timezone.utc)
    except (TypeError, ValueError, ZoneInfoNotFoundError):
        return None


def module_index(rows):
    """Every saved module delivery, including one without a booked lecture."""
    return [{
        'moduleId': row['module_catalogue_id'], 'title': _text(row.get('title')) or 'Untitled module',
        'programme': _text(row.get('programme_name')),
        'cohort': _text(row.get('cohort_name')), 'group': _text(row.get('group_name')),
        'archived': _text(row.get('status')).lower() in ('inactive', 'archived'),
        'programmeActive': programme_active(row.get('programme_status')),
    } for row in rows]


def module_details(rows, modules):
    """Reuse the module directory instead of transferring labels in every row."""
    result = []
    for row in rows:
        module = modules.get(row.get('module_catalogue_id')) or {}
        result.append({**row, 'module_title': module.get('title'),
                       'programme_name': module.get('programme_name'),
                       'cohort_name': module.get('cohort_name'), 'group_name': module.get('group_name'),
                       'programme_status': module.get('programme_status'),
                       'module_archived': _text(module.get('status')).lower() in ('inactive', 'archived')})
    return result


def component_views(rows):
    """Keep each original view's eligibility and database ordering."""
    owners = sorted((row for row in rows if row.get('recording_owner')), key=lambda row: row['owner_order'])
    attention = sorted((row for row in rows if row.get('attention_component')), key=lambda row: row['attention_order'])
    calendar = [row for row in rows if row.get('calendar_component')]
    return owners, attention, calendar


def expand_component_settings(rows):
    result = []
    for row in rows:
        expanded = dict(row)
        values = expanded.pop('settings_values', None)
        if isinstance(values, str):
            values = json.loads(values)
        if values is not None:
            expanded['settings_json'] = {key: value for key, value in zip(COMPONENT_SETTING_KEYS, values)
                                         if value is not None}
        result.append(expanded)
    return result


def expand_occurrence_links(rows):
    series_links = {row['live_session_id']: row['series_join_url'] for row in rows
                    if row.get('series_join_url') is not None}
    result = []
    for row in rows:
        expanded = dict(row)
        expanded.pop('series_join_url', None)
        if expanded.get('join_url') is None:
            expanded['join_url'] = series_links.get(row['live_session_id'])
        result.append(expanded)
    return result


def programme_active(status):
    # Draft and archived programmes are not running; a module with no programme row counts as active.
    return _text(status).lower() not in ('draft', 'archived')


def recording_status(archive_status):
    """Where the saved copy stands, from the archive row alone."""
    state = _text(archive_status).lower()
    if state == 'ready':
        return 'available'
    if state == 'failed':
        return 'missingAzureFile'
    # Pending, or Teams listed it but no copy was ever started.
    return 'verificationRequired'


def same_recording_key(row):
    """Graph's two ids for one recording share call, correlation id and timing; anything else is its own."""
    correlation = _text(row.get('content_correlation_id'))
    if not correlation:
        return ('id', row['artifact_id'])
    return (_text(row.get('occurrence_id')), _text(row.get('call_id')), correlation,
            _text(row.get('created_datetime')), _text(row.get('end_datetime')))


def placement_review_ids(recordings, occurrences):
    """Flag historical media whose recorded day cannot confirm its saved week.

    Teams exposes one recording list for a recurring meeting. Older imports
    assigned rehearsals to the nearest planned occurrence. Keep those files and
    their database links intact, but do not present them as confirmed lectures.
    """
    local_days = {}
    for occurrence in occurrences:
        start = instant(occurrence.get('scheduled_start')) if occurrence.get('scheduled_start') else None
        if not start:
            continue
        zone_name = _text(occurrence.get('series_timezone')) or 'Europe/London'
        zone_name = TIMEZONE_ALIASES.get(zone_name, zone_name)
        try:
            day = start.astimezone(ZoneInfo(zone_name)).date().isoformat()
        except ZoneInfoNotFoundError:
            continue
        key = (_text(occurrence.get('live_session_id')), _text(occurrence.get('module_catalogue_id')), day)
        local_days.setdefault(key, set()).add(_text(occurrence.get('id')))

    review = set()
    for recording in recordings:
        recorded = instant(recording.get('created_datetime')) if recording.get('created_datetime') else None
        scheduled = instant(recording.get('scheduled_start')) if recording.get('scheduled_start') else None
        if not recorded or not scheduled:
            continue
        zone_name = _text(recording.get('series_timezone')) or 'Europe/London'
        zone_name = TIMEZONE_ALIASES.get(zone_name, zone_name)
        try:
            day = recorded.astimezone(ZoneInfo(zone_name)).date().isoformat()
        except ZoneInfoNotFoundError:
            continue
        key = (_text(recording.get('series_id')), _text(recording.get('module_catalogue_id')), day)
        matches = local_days.get(key, set())
        if ((len(matches) == 1 and _text(recording.get('occurrence_id')) not in matches)
                or (len(matches) != 1 and abs(recorded - scheduled) > RUN_DATE_TOLERANCE)):
            review.add(recording['artifact_id'])
    return review


def session_attention(occurrence, now):
    """(status, reason) for a past session with no recording, or None when nothing needs checking.

    A session marked completed is never enough on its own: a recording is
    called missing only after a complete sync that finished once Teams had
    time to publish it. Anything less is a sync problem, not a missing file.
    """
    if occurrence.get('has_recording'):
        return None
    if _text(occurrence.get('status')).lower() == 'cancelled' or _text(occurrence.get('series_status')).lower() == 'cancelled':
        return None
    start = instant(occurrence.get('scheduled_start')) if occurrence.get('scheduled_start') else None
    end = instant(occurrence.get('scheduled_end')) if occurrence.get('scheduled_end') else None
    end = end or (start + DEFAULT_SESSION_LENGTH if start else None)
    if not end or end + RECORDING_PROCESSING > now:
        return None  # not over, or Teams may still be preparing the recording
    ran = _text(occurrence.get('status')).lower() == 'completed'
    actual = instant(occurrence.get('actual_start')) if occurrence.get('actual_start') else None
    misdated = ''
    if ran and actual and start and abs(actual - start) > RUN_DATE_TOLERANCE:
        misdated = (f' Teams activity was stored for {actual:%d %b %Y}, not the scheduled date, '
                    'so check which meeting this session took place in.')
    job_state = _text(occurrence.get('job_state')).lower()
    finished = instant(occurrence.get('job_finished_at')) if occurrence.get('job_finished_at') else None
    if job_state == 'failed':
        return 'missingSync', 'The last results synchronization for this meeting did not complete, so a recording may not have been collected.' + misdated
    if job_state != 'complete' or not finished or finished < end + RECORDING_PROCESSING:
        return 'missingSync', 'Results have not been synchronized since this session ended.' + misdated
    if not ran:
        return None  # a complete sync found no run in Teams: nothing was there to record
    if misdated:
        return 'verificationRequired', misdated.strip()
    return 'notRecorded', 'A complete synchronization after this session found no recording in Teams.'


def occurrence_week_links(components, occurrences):
    """Read-only labels from explicit, unique module/component/occurrence links."""
    links = {}
    for component in components:
        settings = _settings(component.get('settings_json'))
        module = _text(component.get('module_catalogue_id'))
        if 'week_module_catalogue_id' in component and _text(component['week_module_catalogue_id']) != module:
            continue
        occurrence = _text(settings.get('teamsOccurrenceId'))
        series = _text(settings.get('teamsLiveSessionId'))
        number = _text(settings.get('teamsSessionNumber'))
        key = (('occurrence', module, occurrence) if occurrence else
               ('session', module, series, number) if series and number else None)
        if module and key:
            links.setdefault(key, set()).add((
                _text(component.get('component_id') or component.get('id')),
                _text(component.get('week_id')), _text(component.get('week_title'))))
    titles = {}
    for occurrence in occurrences:
        module = _text(occurrence.get('module_catalogue_id'))
        identity = (module, _text(occurrence.get('id')))
        names = links.get(('occurrence', *identity), set()) | links.get(
            ('session', module, _text(occurrence.get('live_session_id')),
             _text(occurrence.get('session_number'))), set())
        week = next(iter(names)) if len(names) == 1 else None
        titles[identity] = (week[1], week[2]) if week and week[0] and week[1] else None
    return titles


def occurrence_week_titles(components, occurrences):
    return {key: value[1] if value else '' for key, value in occurrence_week_links(components, occurrences).items()}


def attention_by_module(components, occurrences, now):
    """Sessions that need checking, per running module, from persisted sync results only."""
    display_titles = occurrence_week_titles(components, occurrences)
    by_id = {row['id']: row for row in occurrences}
    by_session = {(_text(row.get('live_session_id')), _text(row.get('session_number'))): row for row in occurrences}
    recorded_series = {_text(row.get('live_session_id')) for row in occurrences if row.get('has_recording')}
    modules = {}
    for row in components:
        settings = _settings(row.get('settings_json'))
        occurrence = by_id.get(_text(settings.get('teamsOccurrenceId'))) or by_session.get(
            (_text(settings.get('teamsLiveSessionId')), _text(settings.get('teamsSessionNumber'))))
        if not occurrence or _text(settings.get('extraTeamsLiveSessionId')) in recorded_series - {''}:
            continue
        verdict = session_attention(occurrence, now)
        if not verdict:
            continue
        module = modules.setdefault(row['module_catalogue_id'], {'row': row, 'sessions': [], 'seen': set()})
        if occurrence['id'] in module['seen']:
            continue
        module['seen'].add(occurrence['id'])
        module['sessions'].append({
            'occurrenceId': occurrence['id'], 'weekId': row.get('week_id'), 'weekNumber': row.get('week_number'),
            'displayWeekTitle': display_titles.get((row['module_catalogue_id'], _text(occurrence['id'])), ''),
            'weekTitle': _text(row.get('week_title')), 'sessionNumber': occurrence.get('session_number'),
            'startsAt': _iso(occurrence.get('scheduled_start')), 'status': verdict[0], 'reason': verdict[1]})
    return modules


def calendar_sessions(components, occurrences, now=None):
    """List every persisted LMS Teams occurrence, enriching it with its week when linked.

    The occurrence ID is authoritative. A missing curriculum component must
    never hide the meeting or turn its week number into a lecture title.
    """
    by_occurrence, by_session, by_extra_series, by_start = {}, {}, {}, {}
    display_titles = occurrence_week_titles(components, occurrences)
    for component in components:
        settings = _settings(component.get('settings_json'))
        module_id = _text(component.get('module_catalogue_id'))
        occurrence_id = _text(settings.get('teamsOccurrenceId'))
        series_id = _text(settings.get('teamsLiveSessionId'))
        session_number = _text(settings.get('teamsSessionNumber'))
        extra_series = _text(settings.get('extraTeamsLiveSessionId'))
        if occurrence_id:
            by_occurrence.setdefault((module_id, occurrence_id), component)
        if series_id and session_number:
            by_session.setdefault((module_id, series_id, session_number), component)
        if extra_series:
            by_extra_series.setdefault((module_id, extra_series), component)
        start = _component_start(settings)
        if start:
            by_start.setdefault((module_id, _iso(start)), []).append(component)

    sessions, matched = [], set()
    for occurrence in occurrences:
        module_id = _text(occurrence.get('module_catalogue_id'))
        series_id = _text(occurrence.get('live_session_id'))
        component = (by_occurrence.get((module_id, _text(occurrence.get('id'))))
                     or by_session.get((module_id, series_id, _text(occurrence.get('session_number'))))
                     or by_extra_series.get((module_id, series_id)) or {})
        if not component:
            candidates = by_start.get((module_id, _iso(occurrence.get('scheduled_start'))), [])
            if len(candidates) == 1:
                component = candidates[0]
        if component:
            matched.add(id(component))
        cancelled = (_text(occurrence.get('status')).lower() == 'cancelled'
                     or _text(occurrence.get('series_status')).lower() == 'cancelled')
        verdict = session_attention(occurrence, now) if now and not cancelled else None
        module_title = (_text(occurrence.get('module_title'))
                        or _text(occurrence.get('series_module_title'))
                        or _text(component.get('module_title')) or 'Untitled module')
        sessions.append({
            'source': 'occurrence',
            'displayWeekTitle': display_titles.get((module_id, _text(occurrence.get('id'))), ''),
            'occurrenceId': occurrence['id'], 'seriesId': series_id,
            'moduleId': module_id or f'live-session:{series_id}',
            'title': _text(component.get('component_title')) or _text(occurrence.get('series_module_title'))
                     or module_title,
            'moduleTitle': module_title,
            'programme': _text(occurrence.get('programme_name')),
            'programmeActive': programme_active(occurrence.get('programme_status')),
            'archived': bool(occurrence.get('module_archived')),
            'cohort': _text(occurrence.get('cohort_name')),
            'group': _text(occurrence.get('group_name')),
            'weekId': component.get('week_id'), 'weekNumber': component.get('week_number'),
            'weekTitle': _text(component.get('week_title')),
            'startsAt': _iso(occurrence.get('scheduled_start')),
            'endsAt': _iso(occurrence.get('scheduled_end')),
            'sessionNumber': occurrence.get('session_number'),
            'status': 'cancelled' if cancelled else _text(occurrence.get('status')),
            'joinUrl': '' if cancelled else _text(occurrence.get('join_url')),
            'attentionStatus': verdict[0] if verdict else None,
            'attentionReason': verdict[1] if verdict else '',
        })
    for component in components:
        if id(component) in matched:
            continue
        settings = _settings(component.get('settings_json'))
        start = _component_start(settings)
        if not start:
            continue
        try:
            duration = int(settings.get('durationMinutes') or settings.get('teamsDurationMinutes') or 60)
        except (TypeError, ValueError):
            duration = 60
        duration = duration if 0 < duration <= 24 * 60 else 60
        module_title = _text(component.get('module_title')) or 'Untitled module'
        sessions.append({
            'source': 'authored',
            'displayWeekTitle': (_text(component.get('week_title'))
                                 if component.get('component_id') and component.get('week_id')
                                 and component.get('module_catalogue_id')
                                 and _text(component.get('week_module_catalogue_id', component['module_catalogue_id']))
                                 == _text(component['module_catalogue_id']) else ''),
            'occurrenceId': f"authored:{component['component_id']}", 'seriesId': '',
            'moduleId': component['module_catalogue_id'],
            'title': _text(component.get('component_title')) or module_title,
            'moduleTitle': module_title,
            'programme': _text(component.get('programme_name')),
            'programmeActive': programme_active(component.get('programme_status')),
            'archived': bool(component.get('module_archived')),
            'cohort': _text(component.get('cohort_name')),
            'group': _text(component.get('group_name')),
            'weekId': component.get('week_id'), 'weekNumber': component.get('week_number'),
            'weekTitle': _text(component.get('week_title')),
            'startsAt': _iso(start), 'endsAt': _iso(start + timedelta(minutes=duration)),
            'sessionNumber': None, 'status': 'planned', 'joinUrl': '',
            'attentionStatus': None, 'attentionReason': '',
        })
    return sorted(sessions, key=lambda item: (item['startsAt'] or '', str(item['occurrenceId'])))


def _delivery(row, archived=False):
    return {'moduleId': row['module_catalogue_id'], 'title': _text(row.get('module_title')) or 'Untitled module',
            'programme': _text(row.get('programme_name')), 'programmeActive': programme_active(row.get('programme_status')),
            'archived': archived, 'cohort': _text(row.get('cohort_name')), 'group': _text(row.get('group_name')),
            'weeks': {}, 'attention': []}


def build_library(recordings, weeks, components, attention=None, placement_reviews=None):
    from curriculum_api.meetings.infrastructure.session_bunny_policy import recording_uses_bunny
    owners = week_owners(components)
    placement_reviews = placement_reviews or set()
    week_rows = {row['id']: row for row in weeks}
    title_components = []
    for component in components:
        week = week_rows.get(component.get('week_id')) or {}
        if _text(week.get('module_catalogue_id')) == _text(component.get('module_catalogue_id')):
            title_components.append({**component, 'week_title': _text(week.get('title'))})
    display_links = occurrence_week_links(title_components, [
        {'id': row['occurrence_id'], 'module_catalogue_id': row['module_catalogue_id'],
         'live_session_id': row.get('series_id'), 'session_number': row.get('session_number')}
        for row in recordings if row.get('occurrence_id')])
    week_order = {row['id']: index for index, row in enumerate(weeks)}
    deliveries, kept = {}, {}
    for row in recordings:
        bunny_value = artifact_metadata(row).get('lmsBunnyRecording')
        bunny = bunny_value if isinstance(bunny_value, dict) else {}
        exclusion = teaching_exclusion(row)
        uses_bunny = bool(bunny) or recording_uses_bunny(row, {'artifact_type': 'recording'})
        state = (bunny.get('state') or 'pending') if uses_bunny else (_text(row.get('archive_status')) or 'pending')
        key = same_recording_key(row)
        if key in kept:
            first = kept[key]
            first['duplicateCount'] += 1
            # Prefer the selected Bunny provider across aliases; a historical
            # Azure copy must not make an unfinished Bunny import look playable.
            first_bunny = first.get('playbackProvider') == 'bunny'
            if ((uses_bunny and not first_bunny) or
                    (uses_bunny == first_bunny and first['status'] != 'available'
                     and recording_status(state) == 'available')):
                first.update(id=row['artifact_id'], seriesId=row['series_id'],
                             status=recording_status(state), state=state)
                if uses_bunny:
                    first['playbackProvider'] = 'bunny'
            continue
        delivery = deliveries.setdefault(row['module_catalogue_id'], _delivery(row, bool(row.get('module_archived'))))
        week_id = recording_week(row, owners)
        week = week_rows.get(week_id) if week_id else None
        week_key = week['id'] if week else ''
        display_link = display_links.get((_text(row['module_catalogue_id']), _text(row.get('occurrence_id'))))
        bucket = delivery['weeks'].setdefault(week_key, {
            'weekId': week_key or None,
            'weekNumber': week.get('week_number') if week else None,
            'title': _text(week.get('title')) if week else '',
            'order': week_order.get(week_key, len(week_order)),
            'recordings': []})
        recorded = instant(row.get('created_datetime')) if row.get('created_datetime') else None
        recorded_day = recorded.astimezone(ZoneInfo('Europe/London')).date().isoformat() if recorded else ''
        explicitly_placed = bool(owners[3].get((_text(row.get('series_id')), recorded_day)))
        item = {
            'id': row['artifact_id'], 'seriesId': row['series_id'], 'occurrenceId': row.get('occurrence_id'),
            'displayWeekTitle': display_link[1] if display_link and display_link[0] == week_key else '',
            'sessionNumber': row.get('session_number'),
            'startsAt': _iso(row.get('scheduled_start')), 'recordedAt': _iso(row.get('created_datetime')),
            'endsAt': _iso(row.get('end_datetime')),
            'state': state if state in ('pending', 'ready', 'failed') else 'pending',
            'status': recording_status(state), 'duplicateCount': 0,
            **({'playbackProvider': 'bunny'} if uses_bunny else {}),
            'placementReview': row['artifact_id'] in placement_reviews and not explicitly_placed,
            'hiddenFromLearners': artifact_metadata(row).get('lmsHiddenFromLearners') is True,
            **({'teachingExclusion':exclusion} if exclusion else {})}
        kept[key] = item
        bucket['recordings'].append(item)
    for module_id, entry in (attention or {}).items():
        delivery = deliveries.setdefault(module_id, _delivery(entry['row']))
        delivery['attention'] = entry['sessions']
    result = []
    order = lambda item: tuple(item[key].casefold() for key in ('programme', 'cohort', 'group', 'title')) + (str(item['moduleId']),)
    for delivery in sorted(deliveries.values(), key=order):
        # Unmatched recordings sort last; matched weeks follow the module's own order.
        weeks_out = sorted(delivery['weeks'].values(), key=lambda item: (item['weekId'] is None, item['order']))
        for week in weeks_out:
            week.pop('order')
        result.append({**delivery, 'weeks': weeks_out,
                       'recordingCount': sum(len(week['recordings']) for week in weeks_out)})
    return {'deliveries': result, 'recordingCount': sum(delivery['recordingCount'] for delivery in result),
            'attentionChecked': attention is not None}


@require_GET
@require_role('admin', 'staff')
def recordings_library(request):
    try:
        snapshot = read_library_snapshot()
    except (InterfaceError, OperationalError):
        # Do not pay another connection/statement timeout during an outage.
        return unavailable()
    except DatabaseError:
        # Preserve the established partial-result paths if optional calendar
        # storage is unavailable: the smaller reads still list saved files.
        snapshot = None
    try:
        module_rows = snapshot['modules'] if snapshot is not None else read(MODULES_SQL)
        modules = module_index(module_rows)
        module_map = {row['module_catalogue_id']: row for row in module_rows}
        recordings = module_details(snapshot['recordings'] if snapshot is not None else read(RECORDINGS_SQL), module_map)
        module_ids = sorted({row['module_catalogue_id'] for row in recordings})
        weeks = snapshot['weeks'] if snapshot is not None else read(WEEKS_SQL, [module_ids]) if module_ids else []
        try:
            component_rows = module_details(
                expand_component_settings(snapshot['components'] if snapshot is not None
                                          else read(LIBRARY_COMPONENTS_SQL, [module_ids])), module_map)
            components, schedule_components, calendar_components = component_views(component_rows)
        except DatabaseError:
            # A calendar/schema failure must still leave saved recordings
            # accessible through the smaller, original ownership read.
            components = read(LIVE_COMPONENTS_SQL, [module_ids]) if module_ids else []
            schedule_components = calendar_components = None
    except DatabaseError:
        return unavailable()
    placement_reviews = set()
    try:
        now = datetime.now(timezone.utc)
        if calendar_components is None:
            raise DatabaseError('The calendar component read is unavailable.')
        occurrences = module_details(expand_occurrence_links(snapshot['occurrences'] if snapshot is not None
                                                            else read(OCCURRENCES_SQL)), module_map)
        placement_reviews = placement_review_ids(recordings, occurrences)
        confirmed_occurrences = {row['occurrence_id'] for row in recordings
                                 if row['artifact_id'] not in placement_reviews}
        for occurrence in occurrences:
            occurrence['has_recording'] = occurrence['id'] in confirmed_occurrences
        attention = attention_by_module(schedule_components, occurrences, now)
        sessions = calendar_sessions(calendar_components, occurrences, now)
        calendar_available = True
    except DatabaseError:
        # The recordings still list, but an empty calendar would be misleading.
        attention = None
        sessions = []
        calendar_available = False
    payload = build_library(recordings, weeks, components, attention, placement_reviews)
    payload['modules'] = modules
    payload['sessions'] = sessions
    payload['calendarAvailable'] = calendar_available
    response = JsonResponse(payload)
    response['Cache-Control'] = 'private, no-store'
    return response
