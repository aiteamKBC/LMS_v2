"""Concrete canonical Module calendar reads; no providers, healing or bootstrap."""
from django.db import connection, transaction

from ..application.module_calendar import module_calendars
from ..application.calendar_reference import prepare_calendar_rows as project_settings
from ..domain.calendar_policy import FIELDS, effective_configuration, normalise_compatibility_policy, CalendarReferenceUnavailable
from ..domain.values import parse_date
from .calendar_country_reads import calendar_countries, read_calendar_countries, prepare_calendar_rows as prepare_settings_rows
from .country_calendar_reads import CalendarUnavailable, holidays_for_period, TABLE
from .database_reads import fetch_all, table_exists
from . import holiday_store


def lock_module_owner(module_id):
    """Same physical owner row as the structure writer, on the default alias."""
    if not connection.in_atomic_block:
        raise RuntimeError('Module calendar locking requires an atomic transaction.')
    from curriculum_api import schema_gate
    if schema_gate.runtime_bootstrap_allowed():
        raise CalendarUnavailable('Module decisions require provisioned storage; runtime bootstrap must be disabled.')
    rows = fetch_all('SELECT * FROM curriculum.modules WHERE module_catalogue_id = %s FOR UPDATE', [module_id])
    return rows[0] if rows else None


def proposed_module_context(owner, payload):
    """Use the structure PATCH's aliases and empty-value retention for its draft.

    Changing only a Group must not silently reparent an existing Cohort. The
    proposed hierarchy must agree before calendar decisions can be validated.
    """
    proposed = dict(owner)
    for api, column in (('programmeId', 'programme_id'), ('cohortId', 'cohort_id'),
                        ('groupId', 'group_id'), ('startDate', 'start_date'), ('endDate', 'end_date')):
        value = payload.get(api) or payload.get(column) or owner.get(column)
        proposed[column] = str(value).strip() if column.endswith('_id') and value is not None else value
    changed = any(proposed.get(key) != owner.get(key) for key in ('programme_id', 'cohort_id', 'group_id'))
    if changed:
        cohort_id, group_id, programme_id = (proposed.get(key) for key in ('cohort_id', 'group_id', 'programme_id'))
        cohorts = fetch_all('SELECT * FROM curriculum.cohorts WHERE cohort_id = %s', [cohort_id]) if cohort_id else []
        groups = fetch_all('SELECT * FROM curriculum.groups WHERE group_id = %s', [group_id]) if group_id else []
        if cohort_id and not cohorts:
            raise ValueError('The destination Cohort was not found.')
        if group_id and not groups:
            raise ValueError('The destination Group was not found.')
        if groups and str(groups[0].get('cohort_id') or '') != str(cohort_id or ''):
            raise ValueError('The destination Group does not belong to the selected Cohort.')
        for rows, name in ((cohorts, 'Cohort'), (groups, 'Group')):
            if rows and programme_id and str(rows[0].get('programme_id') or '') != programme_id:
                raise ValueError(f'The destination {name} does not belong to the selected Programme.')
    return proposed


def prepare_module_decision_change(module_id, payload, expected_revision, *, read_revision, policy_write):
    from ..application.module_calendar import prepare_decision_change

    def calendar(owner, draft):
        proposed = proposed_module_context(owner, draft)
        update = policy_write(draft, proposed, 'modules')
        prepared = prepare_module_calendars([{**proposed, **update}])[0]
        if prepared.get('_calendar_error'):
            raise CalendarUnavailable(prepared['_calendar_error'])
        return prepared['holidayCalendar']

    return prepare_decision_change(module_id, payload, expected_revision,
        lock_owner=lock_module_owner, read_revision=read_revision, read_calendar=calendar)


def persist_module_decision_change(module_id, changes, *, invalidate):
    holiday_store.store_module_decisions(module_id, changes, connection=connection)
    transaction.on_commit(invalidate, using=connection.alias)


def module_decision_result(module_id):
    return {'catalogueId': module_id, 'moduleCatalogueId': module_id,
            'holidayCalendar': effective_module_calendar({'module_catalogue_id': module_id})}


def preview_module_calendar(module_id, payload):
    """Resolve a draft from trusted definitions/links; no lock, write or provider."""
    from ..domain.calendar_policy import policy_column_update
    from ..domain.module_holiday_decisions import scoped_decision_update, resolve_calendar
    rows = fetch_all('SELECT * FROM curriculum.modules WHERE module_catalogue_id = %s', [module_id])
    if not rows:
        raise ValueError('Module not found.')
    owner = proposed_module_context(rows[0], payload)
    if 'calendarPolicy' in payload or 'calendar_policy' in payload:
        value = payload['calendarPolicy'] if 'calendarPolicy' in payload else payload['calendar_policy']
        # Preview-only closures stay in the caller's preview; never persist or
        # reinterpret them as canonical decisions. Existing save guards remain.
        settings = {key: value[key] for key in ('country', 'observePublicHolidays', 'weekendDays') if key in value} if isinstance(value, dict) else value
        reference = calendar_countries()
        parents = parent_calendar_rows([owner['cohort_id']]) if owner.get('cohort_id') else {}
        effective = None
        try:
            effective = effective_configuration(owner, parents.get(owner.get('cohort_id')), reference)
        except ValueError:
            # Match policy_write: a valid explicit proposal can repair invalid
            # stored settings, but reference-read failures above still surface.
            pass
        owner.update(policy_column_update(settings, owner, reference, effective=effective))
    prepared = prepare_module_calendars([owner])[0]
    if prepared.get('_calendar_error'):
        raise CalendarUnavailable(prepared['_calendar_error'])
    calendar = prepared['holidayCalendar']
    changes = scoped_decision_update(payload, calendar['decisions'], calendar)
    if changes is not None:
        decisions = {r['calendarHolidayId']: r['decision'] for r in calendar['decisions']}
        for identity in changes['remove']:
            decisions.pop(identity, None)
        decisions.update(changes['upsert'])
        # Preserve the eligibility already resolved from country/snapshot/period.
        candidates = [{**row, '_available': row['eligible']} for row in calendar['holidays']]
        inherited = [{'calendar_holiday_id': r['calendarHolidayId'], 'decision': r['cohortDecision']}
                     for r in candidates if r.get('calendarHolidayId') and r.get('cohortDecision')]
        resolved = resolve_calendar(calendar['effectivePolicy'], candidates, inherited,
            [{'calendar_holiday_id': identity, 'decision': decision} for identity, decision in decisions.items()])
        # Applying a decision does not change the trusted eligibility calculation.
        # Keep its specific country/period/archive explanation as well as its veto.
        for original, updated in zip(calendar['holidays'], resolved['holidays']):
            if not original['eligible']:
                updated['decisionUnavailableReason'] = original['decisionUnavailableReason']
        calendar = {**calendar, **resolved}
    return calendar


def parent_calendar_rows(ids):
    if not ids:
        return {}
    rows = fetch_all('SELECT cohort_id, start_date, end_date, calendar_country_code, observe_public_holidays, '
                     'weekend_days_mode, weekend_days FROM curriculum.cohorts WHERE cohort_id = ANY(%s)', [ids])
    if len(rows) != len(set(ids)):
        raise CalendarUnavailable('The parent delivery calendar is unavailable.')
    return {str(row['cohort_id']): row for row in rows}


def cohort_decisions(ids):
    values = holiday_store.cohort_choices(ids, CHOICES_TABLE='cohort_calendar_holidays', TABLE='calendar_holidays',
        _ref=lambda name: 'curriculum.' + name, connection=connection, with_identity=True)
    return {owner: [{'calendar_holiday_id': identity, 'decision': decision}
                    for key, decision in (('selected', 'include'), ('excluded', 'exclude'))
                    for _, identity in entry[key]] for owner, entry in values.items()}


def prepare_module_calendars(rows, *, read_reference=None):
    """All owners/parents/decisions loaded in batches, scoped to this operation."""
    if not rows:
        return []
    reference = (read_reference or calendar_countries)()
    parent_ids = sorted({str(row.get('cohort_id') or row.get('cohortId')) for row in rows
                         if row.get('cohort_id') or row.get('cohortId')})
    parents = parent_calendar_rows(parent_ids)

    def settings(batch):
        prepared = []
        for row in project_settings(batch, read_reference=lambda: reference, read_parents=lambda ids: parents):
            if row.get('_calendar_error'):
                prepared.append(row)
                continue
            parent = parents.get(str(row.get('cohort_id') or row.get('cohortId')))
            policy = row.get('_effective_calendar_policy') or effective_configuration(row, parent, reference)
            if not any(key in row for key in FIELDS):
                value = row.get('calendarPolicy', row.get('calendar_policy'))
                if value is not None:
                    policy = normalise_compatibility_policy(value, reference)
            prepared.append({**row, '_effective_calendar_policy': policy})
        return prepared

    try:
        prepared = settings(rows)
        country_years = set()
        for row in prepared:
            if row.get('_calendar_error'):
                continue
            policy = row['_effective_calendar_policy']
            parent = parents.get(str(row.get('cohort_id')), {})
            start = parse_date(row.get('start_date') or row.get('startDate') or parent.get('start_date'))
            end = parse_date(row.get('end_date') or row.get('endDate')) or start
            if policy['country'] != 'GB' and policy['observePublicHolidays'] and start:
                country_years.update((policy['country'], year) for year in range(start.year, max(start.year, end.year) + 1))
        # One statement binds definitions and snapshots to the same committed
        # view. Empty results are explicit and reused only for this operation.
        snapshots = []
        if country_years and table_exists(TABLE):
            definitions, snapshots = holiday_store.calendar_identity_snapshot_rows(country_years, connection=connection)
        else:
            definitions = holiday_store.calendar_identity_rows(connection=connection)
        return module_calendars(prepared, prepare_settings=lambda batch: batch,
            read_holidays=lambda: definitions,
            read_decisions=lambda ids: holiday_store.module_decisions(ids, connection=connection),
            read_cohort_decisions=cohort_decisions, read_parents=lambda ids: parents,
            read_international=lambda country, start, end: holidays_for_period(
                country, start, end, read_calendars=lambda: snapshots))
    except ValueError as exc:
        # Ambiguity has its existing 409 type and must not become an empty read.
        from ..domain.holiday_identity import AmbiguousHolidayIdentity
        if isinstance(exc, AmbiguousHolidayIdentity):
            raise
        raise CalendarUnavailable(str(exc)) from exc


def prepare_calendar_rows(rows, *, modules=True):
    selected = [row for row in rows if modules and row.get('module_catalogue_id')
                and row.get('source_type') != 'free_course' and any(key in row for key in FIELDS)]
    if not selected:
        return prepare_settings_rows(rows, modules=modules)
    calendars = {str(row['module_catalogue_id']): row for row in prepare_module_calendars(selected)}
    others = [row for row in rows if str(row.get('module_catalogue_id')) not in calendars]
    prepared = iter(prepare_settings_rows(others, modules=modules))
    return [calendars[str(row['module_catalogue_id'])] if str(row.get('module_catalogue_id')) in calendars
            else next(prepared) for row in rows]


def effective_module_calendar(module, *, read_reference=None):
    if 'holidayCalendar' in module:
        return module['holidayCalendar']
    identity = module.get('module_catalogue_id') or module.get('catalogueId') or module.get('moduleCatalogueId')
    row = dict(module)
    if identity and not any(key in row for key in FIELDS):
        stored = fetch_all('SELECT module_catalogue_id, cohort_id, start_date, end_date, calendar_country_code, '
                           'observe_public_holidays, weekend_days_mode, weekend_days '
                           'FROM curriculum.modules WHERE module_catalogue_id = %s', [identity])
        drafted = 'calendarPolicy' in module or 'calendar_policy' in module or module.get('cohort_id') or module.get('cohortId')
        if not stored and not drafted:
            raise CalendarUnavailable('The module delivery calendar is unavailable.')
        if stored:
            # Retain caller dates and draft policy, but not empty projection defaults.
            row = {**stored[0], **{key: value for key, value in row.items() if value is not None and value != ''}}
        else:
            # A module being saved for the first time (the pre-save tutor and
            # holiday checks) has no row yet: it starts from its cohort's calendar,
            # as the stored row will, and its draft policy is applied below.
            row.update(zip(FIELDS, (None, None, 'inherit', [])))
            row.setdefault('cohort_id', module.get('cohortId'))
    if 'calendarPolicy' in module or 'calendar_policy' in module:
        from ..domain.calendar_policy import policy_column_update
        value = module.get('calendarPolicy', module.get('calendar_policy'))
        settings = {key: value[key] for key in ('country', 'observePublicHolidays', 'weekendDays') if key in value} if isinstance(value, dict) else value
        row.update(policy_column_update(settings, row, calendar_countries()))
    prepared = prepare_module_calendars([row], read_reference=read_reference)[0]
    if prepared.get('_calendar_error'):
        raise CalendarUnavailable(prepared['_calendar_error'])
    return prepared['holidayCalendar']


def calendar_review_material(module):
    """Re-read committed settings, definitions and decisions for every review check."""
    from ..domain.module_holiday_decisions import calendar_review_material as material
    identity = module.get('module_catalogue_id')
    if not identity:
        raise CalendarUnavailable('The module delivery calendar is unavailable.')
    # Do not trust a hydrated or draft calendar carried over from the preview.
    try:
        return material(effective_module_calendar({'module_catalogue_id': identity}, read_reference=read_calendar_countries))
    except CalendarReferenceUnavailable as exc:
        raise CalendarUnavailable(str(exc)) from exc


def hydrate_module_calendars(rows):
    """Prepare missing canonical inputs once for a multi-module consumer."""
    rows = list(rows)
    wanted = [row for row in rows if row.get('module_catalogue_id')
              and row.get('source_type') != 'free_course' and 'holidayCalendar' not in row]
    missing = sorted({row['module_catalogue_id'] for row in wanted if not any(key in row for key in FIELDS)})
    stored = {}
    if missing:
        stored = {row['module_catalogue_id']: row for row in fetch_all(
            'SELECT module_catalogue_id, cohort_id, start_date, end_date, calendar_country_code, '
            'observe_public_holidays, weekend_days_mode, weekend_days FROM curriculum.modules '
            'WHERE module_catalogue_id = ANY(%s)', [missing])}
        if len(stored) != len(missing):
            raise CalendarUnavailable('The module delivery calendar is unavailable.')
    prepared = prepare_module_calendars([{**stored.get(row['module_catalogue_id'], {}), **row} for row in wanted])
    by_id = {row['module_catalogue_id']: row for row in prepared}
    return [by_id.get(row.get('module_catalogue_id'), row) for row in rows]
