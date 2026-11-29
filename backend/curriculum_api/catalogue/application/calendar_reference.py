"""Reference query and compatibility projection, using explicit read capabilities."""
from curriculum_api.catalogue.domain.calendar_policy import (
    country_reference, effective_configuration, has_explicit_configuration,
    stored_configuration, FIELDS,
)


def load_reference(read_rows):
    return country_reference(read_rows())


def reference_payload(reference):
    # Coverage describes the existing provider contract, not country support.
    coverage = {'GB': 'England (existing coverage)', 'US': 'Federal holidays',
                'CA': 'National holidays', 'AU': 'National holidays'}
    return [{'code': code, 'label': row['country_name'], 'isSupported': row['is_supported'],
             'weekendDays': list(row['default_weekend_days']), 'coverageLabel': coverage.get(code, '')}
            for code, row in reference.items() if row['is_supported']]


def resolve_configuration(row, parent, reference):
    return {'stored': stored_configuration(row),
            'effective': effective_configuration(row, parent, reference)}


def compatibility_policy(row, parent, reference):
    effective = effective_configuration(row, parent, reference)
    if not has_explicit_configuration(row):
        return None
    return {**effective, 'excludedHolidayIds': [], 'manualHolidays': []}


def prepare_calendar_rows(rows, *, read_reference, read_parents, modules=True):
    """One reference/parent batch for a payload; preserve raw stored fields."""
    normalized = [row for row in rows if any(key in row for key in FIELDS)]
    if not normalized:
        return rows
    try:
        reference = read_reference()
        parent_ids = list(dict.fromkeys(row.get('cohort_id') for row in normalized if row.get('cohort_id')))
        parents = read_parents(parent_ids) if modules and parent_ids else {}
        error = ''
    except ValueError as exc:
        reference, parents, error = None, {}, str(exc)
    result = []
    for row in rows:
        if not any(key in row for key in FIELDS):
            result.append(row)
            continue
        copy = dict(row)
        try:
            if error:
                raise ValueError(error)
            copy['calendar_policy'] = compatibility_policy(row, parents.get(row.get('cohort_id')), reference)
            copy['_effective_calendar_policy'] = {
                **effective_configuration(row, parents.get(row.get('cohort_id')), reference),
                'excludedHolidayIds': [], 'manualHolidays': [],
            }
            copy['_calendar_error'] = ''
        except ValueError as exc:
            # Never turn an invalid stored country into a GB selection. Raw
            # fields remain available; calculations must inspect this warning.
            copy['calendar_policy'] = {
                'country': row.get('calendar_country_code'),
                'observePublicHolidays': row.get('observe_public_holidays'),
                'weekendDays': list(row.get('weekend_days') or []),
                'excludedHolidayIds': [], 'manualHolidays': [],
            }
            copy['_calendar_error'] = str(exc)
        result.append(copy)
    return result


def require_calendar_projection(rows):
    """Compatibility for non-normalized inputs; normalized reads require wiring."""
    if any(any(key in row for key in FIELDS) for row in rows):
        raise ValueError('Normalized calendar projection must be supplied by the composition boundary.')
    return rows
