"""Module calendar read orchestration; infrastructure is supplied explicitly."""
from ..domain.holiday_identity import resolve_holiday_identity
from ..domain.module_holiday_decisions import canonical_id, resolve_calendar, scoped_decision_update

from ..domain.holiday_identity import holiday_row_source as _default_holiday_row_source
from ..domain.values import format_date as _default_format_date, clean_str as _default_clean_str
from ..domain.read_contracts import HOLIDAY_SOURCE_GOVUK as _default_HOLIDAY_SOURCE_GOVUK
from ..domain.read_contracts import BANK_HOLIDAY_TYPE as _default_BANK_HOLIDAY_TYPE
from ..domain.read_contracts import BANK_HOLIDAY_COLOR as _default_BANK_HOLIDAY_COLOR
from ..domain.read_contracts import AUTHORED_HOLIDAY_COLOR as _default_AUTHORED_HOLIDAY_COLOR


def serialize_holiday_row(
    row,
    *,
    holiday_row_source=_default_holiday_row_source,
    format_date=_default_format_date,
    clean_str=_default_clean_str,
    HOLIDAY_SOURCE_GOVUK=_default_HOLIDAY_SOURCE_GOVUK,
    BANK_HOLIDAY_TYPE=_default_BANK_HOLIDAY_TYPE,
    BANK_HOLIDAY_COLOR=_default_BANK_HOLIDAY_COLOR,
    AUTHORED_HOLIDAY_COLOR=_default_AUTHORED_HOLIDAY_COLOR,
):
    """One holiday in the shape the whole curriculum reads.

    Two tables arrive here. ``curriculum.england_holidays`` gives a single dated
    bank holiday with a ``title``; ``curriculum.holidays`` gives an authored
    closure period with a ``label`` and its own start and end date. Both come out
    as a ``label`` plus a ``startDate``/``endDate`` pair -- a bank holiday simply
    has the two dates equal -- so ``holiday_date_set``, ``date_ranges_overlap``
    and the day arithmetic treat a one-day national holiday and a fortnight's
    closure the same way, which is the only way they should be treated.

    Rows that already arrived serialized are passed straight back through. A
    caller previewing an unsaved cohort sends holidays as JSON, and it sends
    them in this shape, not the database one.
    """
    row = row or {}
    source = holiday_row_source(row)
    holiday_date = format_date(
        row.get('holiday_date') or row.get('date')
        or row.get('start_date') or row.get('startDate')
    )
    end_date = format_date(row.get('end_date') or row.get('endDate')) or holiday_date
    label = clean_str(row.get('title') or row.get('label') or row.get('name'))
    bank_holiday = source == HOLIDAY_SOURCE_GOVUK
    item = {
        'id': row.get('id'),
        'label': label,
        'startDate': holiday_date,
        'endDate': end_date,
        # A bank holiday's type is not stored -- being in the GOV.UK mirror is
        # what makes it one -- while an authored holiday's type is whatever was
        # typed on it, including nothing at all.
        'type': clean_str(row.get('type')) or (BANK_HOLIDAY_TYPE if bank_holiday else ''),
        'color': clean_str(row.get('color')) or (BANK_HOLIDAY_COLOR if bank_holiday else AUTHORED_HOLIDAY_COLOR),
        'source': source,
    }
    if row.get('country') or row.get('country_code'):
        item['country'] = row.get('country') or row['country_code']
    if row.get('calendar_holiday_id') or row.get('calendarHolidayId'):
        item['calendarHolidayId'] = row.get('calendar_holiday_id') or row['calendarHolidayId']
    if bank_holiday:
        # Only GOV.UK rows carry these, and only 'Substitute day' ever appears in
        # notes. Passed through so a picker can say why Boxing Day moved. An
        # authored row's notes column is internal bookkeeping (see
        # append_notes_meta) and is deliberately not published.
        notes = clean_str(row.get('notes'))
        if notes:
            item['notes'] = notes
        if row.get('bunting') is not None:
            item['bunting'] = bool(row.get('bunting'))
    return item


class ModuleCalendarConflict(ValueError):
    def __init__(self, current_revision):
        self.current_revision = current_revision
        super().__init__('The Module changed. Reload its calendar before saving; your draft is retained.')


def prepare_decision_change(module_id, payload, expected_revision, *, lock_owner, read_revision, read_calendar):
    """Prepare under the caller's transaction; revision is mandatory for this mutation."""
    if not expected_revision:
        raise ValueError('expectedRevision is required for Module holiday decisions.')
    owner = lock_owner(module_id)
    if owner is None:
        raise ValueError('Module not found.')
    current = read_revision(module_id)
    if not current:
        raise ValueError('The Module revision is unavailable; no changes were saved.')
    if current != expected_revision:
        raise ModuleCalendarConflict(current)
    calendar = read_calendar(owner, payload)
    changes = scoped_decision_update(payload, calendar['decisions'], calendar)
    if changes is None:
        changes = {'remove': [], 'upsert': []}
    return owner, changes


def calendar_candidates(policy, canonical_rows, snapshot_rows=None):
    """Keep international JSON authoritative; identity enrichment is read-only."""
    if policy['country'] == 'GB':
        return [{**serialize_holiday_row(row), 'calendar_holiday_id': canonical_id(row),
                 'source_kind': row['source_kind'], 'country_code': row.get('country_code'),
                 'is_archived': bool(row.get('is_archived'))} for row in canonical_rows]
    candidates, represented = [], set()
    for snapshot in snapshot_rows or []:
        found = resolve_holiday_identity(snapshot.get('id'), canonical_rows)
        # Matching a public identifier is not permission to cross source/country.
        confirmed = found and found.get('source_kind') == 'country_official' and found.get('country_code') == policy['country']
        identity = canonical_id(found) if confirmed else ''
        represented.add(identity)
        candidates.append({**snapshot, 'calendar_holiday_id': identity,
                           'is_archived': bool(found.get('is_archived')) if confirmed else False})
    for row in canonical_rows:
        if canonical_id(row) not in represented:
            candidates.append({**serialize_holiday_row(row), 'calendar_holiday_id': canonical_id(row),
                               'source_kind': row['source_kind'], 'country_code': row.get('country_code'),
                               'is_archived': bool(row.get('is_archived')), '_available': False})
    return candidates


def module_calendars(rows, *, prepare_settings, read_holidays, read_decisions, read_cohort_decisions,
                     read_parents, read_international):
    """Load each relationship collection once for the requested Module batch."""
    if not rows:
        return []
    prepared = prepare_settings(rows)
    ids = sorted({str(row['module_catalogue_id']) for row in prepared if row.get('module_catalogue_id')})
    cohorts = sorted({str(row['cohort_id']) for row in prepared if row.get('cohort_id')})
    holidays = read_holidays()
    decisions = read_decisions(ids) if ids else {}
    inherited = read_cohort_decisions(cohorts) if cohorts else {}
    parents = read_parents(cohorts) if cohorts else {}
    snapshots = {}
    result = []
    for row in prepared:
        if row.get('_calendar_error'):
            result.append(row)
            continue
        policy = row['_effective_calendar_policy']
        parent = parents.get(str(row.get('cohort_id')), {})
        start = parent.get('start_date') or row.get('start_date') or row.get('startDate')
        snapshot = None
        if policy['country'] != 'GB' and policy['observePublicHolidays']:
            key = (policy['country'], str(row.get('start_date') or row.get('startDate') or start),
                   str(row.get('end_date') or row.get('endDate') or ''))
            if key not in snapshots:
                try:
                    snapshots[key] = read_international(*key)
                except ValueError as exc:
                    snapshots[key] = exc
            snapshot = snapshots[key]
            if isinstance(snapshot, ValueError):
                result.append({**row, '_calendar_error': str(snapshot)})
                continue
        calendar = resolve_calendar(policy, calendar_candidates(policy, holidays, snapshot),
                                    inherited.get(str(row.get('cohort_id')), []),
                                    decisions.get(str(row.get('module_catalogue_id')), []), start=start)
        calendar.update(moduleCatalogueId=str(row.get('module_catalogue_id') or ''),
                        cohortId=str(row.get('cohort_id') or ''), effectivePolicy=policy)
        result.append({**row, 'holidayCalendar': calendar})
    return result
