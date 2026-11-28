"""Bind calendar policy to concrete curriculum reads and payload encoding.

Normalized inheritance uses the authoritative country reference. Holiday
selection and provider snapshot ownership remain at their existing boundaries.
"""
from curriculum_api.calendar_policy import apply_holiday_choices, read_policy
from curriculum_api.catalogue.domain.calendar_policy import FIELDS, has_explicit_configuration, policy_column_update, stored_configuration
from .calendar_country_reads import calendar_countries, prepare_calendar_rows
from .cache_runtime import curriculum_read_scope
from curriculum_api.catalogue.domain.calendar_policy import effective_configuration
from curriculum_api.catalogue.domain.holiday_identity import england_calendar_rows
from .country_calendar_reads import holidays_for_period, CalendarUnavailable
from curriculum_api.catalogue.infrastructure.authoring_schema_runtime import COHORT_AUTHORING_DETAILS_TABLE
from curriculum_api.catalogue.domain.hierarchy_dates import calculate_cohort_end_date
from curriculum_api.catalogue.infrastructure.catalogue_sources import england_non_delivery_reason
from curriculum_api.catalogue.infrastructure.placement_runtime import fetch_cohort_row
from curriculum_api.catalogue.infrastructure.catalogue_sources import get_holiday_rows_safe
from curriculum_api.catalogue.infrastructure.database_reads import has_column
from curriculum_api.catalogue.domain.values import parse_date
from curriculum_api.catalogue.domain.values import parse_int


def policy_holidays(policy, start, end, legacy_rows):
    if policy is None:
        return list(legacy_rows or [])
    if policy['country'] == 'GB':
        rows = england_calendar_rows(legacy_rows)
    elif policy['observePublicHolidays']:
        rows = holidays_for_period(policy['country'], start, end)
    else:
        rows = []
    return apply_holiday_choices(policy, rows)


@curriculum_read_scope()
def module_policy(module):
    if (module or {}).get('holidayCalendar') is not None:
        return module['holidayCalendar']['effectivePolicy']
    if any(key in (module or {}) for key in FIELDS):
        prepared = prepare_calendar_rows([module])[0]
        if prepared.get('_calendar_error'):
            raise CalendarUnavailable(prepared['_calendar_error'])
        return prepared['_effective_calendar_policy']
    own = read_policy(module)
    if own is not None:
        return own
    cohort_id = (module or {}).get('cohort_id') or (module or {}).get('cohortId')
    if cohort_id:
        parent = fetch_cohort_row(cohort_id)
        if parent is None:
            raise CalendarUnavailable('The parent delivery calendar is unavailable.')
        policy = read_policy(parent)
        if policy is not None:
            return policy
    return {**effective_configuration({}, None, calendar_countries()), 'excludedHolidayIds': [], 'manualHolidays': []}


def module_holidays(module, inherited):
    if module.get('source_type') != 'free_course' and (
            module.get('module_catalogue_id') or module.get('catalogueId') or module.get('holidayCalendar')):
        from .module_calendar import effective_module_calendar
        # A prepared calendar already carries validated reference settings.
        # Only legacy/draft private closures need compatibility normalization.
        value = module.get('calendarPolicy', module.get('calendar_policy'))
        policy = read_policy(module) if value else {}
        return [*effective_module_calendar(module)['effectiveHolidays'], *(policy.get('manualHolidays') or [])]
    policy = module_policy(module)
    if policy is None:
        return list(inherited or [])
    own = read_policy(module) if not any(key in module for key in FIELDS) or has_explicit_configuration(module) else None
    # A cohort policy's selections already apply to the supplied slice.
    if own is None and inherited is not None:
        return list(inherited)
    start = module.get('start_date') or module.get('startDate')
    end = module.get('end_date') or module.get('endDate') or start
    return policy_holidays(policy, start, end, get_holiday_rows_safe())


@curriculum_read_scope()
def policy_write(payload, stored, table):
    if payload.get('sessionHolidays') or payload.get('session_holidays'):
        raise ValueError('Saving private calendar closures is unavailable until their storage is approved.')
    if 'calendarPolicy' not in payload and 'calendar_policy' not in payload:
        return {}
    stored = stored or {}
    value = payload.get('calendarPolicy') if 'calendarPolicy' in payload else payload.get('calendar_policy')
    # These representations have no approved persistence adapter in Batch 3A.
    # Reject before returning any columns, including an attempted clear/reset.
    for row in (payload, stored):
        previous = row.get('calendarPolicy') if 'calendarPolicy' in row else row.get('calendar_policy')
        if isinstance(previous, str):
            import json
            previous = json.loads(previous) if previous else None
        closures = row.get('sessionHolidays', row.get('session_holidays'))
        if isinstance(closures, str):
            import json
            closures = json.loads(closures) if closures else []
        if closures or (isinstance(previous, dict) and previous.get('manualHolidays')):
            raise ValueError('Saving private calendar closures is unavailable until their storage is approved.')
    reference = calendar_countries()
    effective = None
    if isinstance(value, dict) and any(key in stored for key in FIELDS):
        try:
            effective = read_policy(stored, reference=reference) if table == COHORT_AUTHORING_DETAILS_TABLE else module_policy(stored)
        except ValueError:
            # An invalid stored selection may be explicitly corrected. Only the
            # fully validated proposed configuration below can be persisted.
            effective = None
    update = policy_column_update(value, stored, reference, effective=effective)
    if any(not has_column(table, field) for field in FIELDS):
        raise ValueError('Normalized delivery calendar storage is unavailable.')
    proposed = {**stored_configuration(stored), **stored, **update}
    if table == COHORT_AUTHORING_DETAILS_TABLE:
        policy = read_policy(proposed, reference=reference)
    else:
        policy = module_policy(proposed)
    if policy['country'] != 'GB' and policy['observePublicHolidays']:
        start = payload.get('startDate') or payload.get('start_date') or stored.get('start_date')
        end = payload.get('endDate') or payload.get('end_date') or stored.get('end_date')
        if not end and table == COHORT_AUTHORING_DETAILS_TABLE:
            end = calculate_cohort_end_date(start, parse_int(payload.get('durationMonths'), 0))
        holidays_for_period(policy['country'], start, end)
    return update


def date_non_delivery_reason(value, module):
    from curriculum_api.calendar_policy import non_delivery_reason
    policy = module_policy(module)
    if policy is None:
        return england_non_delivery_reason(value)
    day = parse_date(value)
    if not day:
        return ''
    rows = module_holidays(module, None)
    return non_delivery_reason(day, policy, rows)
