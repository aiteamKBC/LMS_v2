"""QR attendance: resolve a registered email to its placement and list its lectures.

Shared by the public QR endpoint and the evidence store's confirm step.
"""
import json
from datetime import timezone as utc

from django.utils import timezone

from ...attendance.infrastructure import qr_attendance_store as store


INVALID = {'cancelled', 'canceled', 'deleted', 'failed', 'superseded', 'invalid'}


class AttendanceError(Exception):
    def __init__(self, message, code, status=400):
        super().__init__(message)
        self.code, self.status = code, status


def clean(value):
    return str(value or '').strip()


def unique(values, label):
    values = {clean(value) for value in values if clean(value)}
    if len(values) > 1:
        raise AttendanceError(f'Your {label} needs checking. Please contact the college.', 'ambiguous_placement', 409)
    return next(iter(values), None)


def module_programme(module):
    ids = {clean(module.get(key)) for key in ('programme_id', 'group_programme_id',
           'cohort_programme_id', 'group_cohort_programme_id') if clean(module.get(key))}
    conflicting_cohort = (module.get('cohort_id') and module.get('group_cohort_id')
                          and module['cohort_id'] != module['group_cohort_id'])
    return next(iter(ids)) if len(ids) == 1 and not module['deleted'] and not conflicting_cohort else None


def named_placement(rows, value, name_field):
    """Legacy placement fallback: exact, unique, and already programme-scoped."""
    wanted = clean(value).casefold()
    matches = [row for row in rows if wanted and wanted in
               {clean(row['id']).casefold(), clean(row.get(name_field)).casefold()}]
    return matches[0] if len(matches) == 1 else None


def context(email):
    matches = store.students(email)
    if len(matches) != 1:
        message = ('We could not find this registered email. Please check it or contact the college.'
                   if not matches else 'This email matches more than one record. Please contact the college.')
        raise AttendanceError(message, 'email_not_resolved', 400)
    student = matches[0]
    profiles = store.placements(student.id)
    placement = {'programme_id': unique((row.get('programme_id') for row in profiles), 'programme')}
    profile_values = {}
    for key in ('group_id', 'cohort_id'):
        values = {clean(row.get(key)) for row in profiles if clean(row.get(key))}
        profile_values[key] = values
        # Ambiguous original placement is unknown, not an eligibility gate.
        placement[key] = next(iter(values)) if len(values) == 1 else None
    programmes = store.programmes()
    if placement['programme_id']:
        programme_id = placement['programme_id']
        valid = any(row['id'] == programme_id for row in programmes)
    else:
        # Legacy enrolments carry a programme name, not an ID. Resolve only an
        # exact, unique registered programme (never a module title).
        wanted = clean(student.programme).casefold()
        ids = {row['id'] for row in programmes if wanted and
               wanted in {clean(row['id']).casefold(), clean(row['name']).casefold()}}
        programme_id = next(iter(ids)) if len(ids) == 1 else None
        valid = programme_id is not None
    if not valid:
        raise AttendanceError('Your programme could not be verified. Please contact the college.', 'programme_unresolved', 409)
    groups = {row['id']: row for row in store.groups() if row['programme_id'] == programme_id}
    cohorts = {row['id']: row for row in store.cohorts() if row['programme_id'] == programme_id}
    # IDs survive renames. Only genuinely absent IDs can use legacy names;
    # conflicting/stale IDs must not be silently replaced with a guessed name.
    if not profile_values['cohort_id']:
        cohort = named_placement(cohorts.values(), getattr(student, 'cohort', ''), 'cohort_name')
        placement['cohort_id'] = cohort['id'] if cohort else None
    if not profile_values['group_id']:
        candidates = [row for row in groups.values() if not placement['cohort_id']
                      or row.get('cohort_id') == placement['cohort_id']]
        resolved_group = named_placement(candidates, student.group, 'group_name')
        placement['group_id'] = resolved_group['id'] if resolved_group else None
    # Missing placement is permitted. It affects suggestions/snapshots only.
    group = groups.get(placement['group_id'])
    placement['group_id'] = group['id'] if group else None
    placement['cohort_id'] = placement['cohort_id'] if placement['cohort_id'] in cohorts else None
    if group and not profile_values['cohort_id'] and not placement['cohort_id'] and group['cohort_id'] in cohorts:
        placement['cohort_id'] = group['cohort_id']
    catalog = {row['id']: row for row in store.modules()}
    eligible = {key: row for key, row in catalog.items() if module_programme(row) == programme_id}
    student.programme_id = programme_id
    student.group_id = placement['group_id'] or ''
    student.cohort_id = placement['cohort_id'] or ''
    student.qr_group = group
    # The learner profile(s) linked to this enrolment: module membership is read
    # through them. More than one is ambiguous and assigns nothing.
    student.profile_ids = {row['id'] for row in profiles if row.get('id') is not None}
    return student, programme_id, placement, catalog, eligible


def shared_sources(module_id, catalog):
    # Same directed owner chain as curriculum/attendance, without calling the
    # views' schema-provisioning helpers. A shared source is not programme membership.
    chain = []
    while module_id:
        if module_id in chain or len(chain) >= 32:
            raise AttendanceError('This shared lecture setup needs checking. Please contact the college.', 'invalid_shared_session', 409)
        module = catalog.get(module_id)
        if module is None or module['deleted']:
            raise AttendanceError('This module is no longer available.', 'invalid_module', 400)
        chain.append(module_id)
        source = clean(module.get('shared_source'))
        relation = clean(module.get('share_relation'))
        if source and relation and source != relation:
            raise AttendanceError('This shared lecture setup needs checking. Please contact the college.', 'invalid_shared_session', 409)
        module_id = source or relation
    return chain


def aware(value):
    # Existing occurrence timestamps without timezone are UTC, not local time.
    return timezone.make_aware(value, utc.utc) if value and timezone.is_naive(value) else value


def business_day(instant):
    return timezone.localdate(instant, timezone.get_default_timezone())


def component_settings(value):
    if isinstance(value, dict):
        return value
    try:
        decoded = json.loads(value or '')
    except (TypeError, ValueError):
        return {}
    return decoded if isinstance(decoded, dict) else {}


def lecture_title(occurrence, components, module_ids):
    """Use the unique authored Title linked to this occurrence, never list position."""
    matches = {}
    for component in components:
        settings = component_settings(component.get('settings_json'))
        settings = {**component_settings(settings.get('legacySettings')), **settings}
        if clean(settings.get('teamsCalendarBinding')) in {'unverified', 'missing'}:
            continue
        extra = clean(settings.get('extraTeamsLiveSessionId'))
        occurrence_id = clean(settings.get('teamsOccurrenceId'))
        series_id = clean(settings.get('teamsLiveSessionId'))
        if extra:
            # An additional meeting owns its single occurrence, not the inherited series.
            linked = extra == clean(occurrence['live_session_id']) and occurrence['session_number'] == 1
        elif occurrence_id:
            linked = occurrence_id == clean(occurrence['id']) and (
                not series_id or series_id == clean(occurrence['live_session_id']))
        else:
            linked = (series_id == clean(occurrence['live_session_id'])
                      and clean(settings.get('teamsSessionNumber')) == clean(occurrence['session_number']))
        if linked:
            matches.setdefault(component['module_catalogue_id'], {})[component['id']] = clean(component.get('title'))
    # Prefer the selected delivery's authoring, then its directed shared source.
    # Ambiguous or absent labels retain the occurrence without inventing a title.
    for module_id in module_ids:
        titles = matches.get(module_id, {})
        if titles:
            title = next(iter(titles.values())) if len(titles) == 1 else ''
            return title or f"Session {occurrence['session_number']}"
    return f"Session {occurrence['session_number']}"


def lecture_options(module_id, catalog, eligible, *, now=None, loaded_occurrences=None, loaded_components=None):
    if module_id not in eligible:
        raise AttendanceError('Choose a module in your programme.', 'invalid_module')
    module = eligible[module_id]
    now = now or timezone.now()
    today = business_day(now)
    result = {}
    sources = shared_sources(module_id, catalog)
    components = store.lecture_components(sources) if loaded_components is None else [
        item for item in loaded_components if item['module_catalogue_id'] in sources]
    occurrences = store.occurrences(sources) if loaded_occurrences is None else [
        item for item in loaded_occurrences if item['source_module_id'] in sources]
    for row in occurrences:
        if any(clean(row[key]).lower() in INVALID for key in ('status', 'series_status')):
            continue
        start, end = aware(row['scheduled_start']), aware(row['scheduled_end'])
        if start is None or (end is not None and end <= start):
            continue
        completed = clean(row['status']).lower() == 'completed'
        current = bool(not completed and end and start <= now < end)  # Suggestion only.
        result[row['id']] = {
            'id': row['id'], 'moduleId': module_id,
            'title': lecture_title(row, components, sources),
            'startsAt': start.isoformat(), 'endsAt': end.isoformat() if end else None,
            'group': module.get('group_name') or '', 'cohort': module.get('cohort_name') or '',
            'current': current,
            # The whole scheduled business day is open, including completed lectures.
            'dueToday': business_day(start) == today,
            '_order': (start, row['id']),
        }
    ordered = sorted(result.values(), key=lambda row: row['_order'])
    for row in ordered:
        row.pop('_order')
    return ordered
