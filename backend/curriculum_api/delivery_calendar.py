"""Compatibility exports for the concrete delivery-calendar capabilities."""
from .calendar_policy import apply_holiday_choices, merge_policy, read_policy
from .catalogue.infrastructure.country_calendar_reads import holidays_for_period
from .catalogue.infrastructure.delivery_calendar_runtime import (
    policy_holidays, module_policy, module_holidays, policy_write, date_non_delivery_reason,
)
from .catalogue.infrastructure.calendar_display import display_cohort_holidays
from .catalogue.infrastructure.module_calendar import hydrate_module_calendars, calendar_review_material
from .catalogue.infrastructure.country_calendar_reads import CalendarUnavailable
from .catalogue.domain.delivery_values import module_stored_session_count


def read_module_calendar_context(rows):
    """Complete projected Module inputs once, then use the owned calendar engine.

    Caller-supplied keys (including NULL/false/empty) retain precedence. This is
    a read adapter, never authoring-table provisioning or a schedule writer.
    """
    from functools import partial
    from .catalogue.infrastructure.authoring_runtime import authoring_fetch_all
    from .catalogue.infrastructure.session_reads import module_rows
    from .catalogue.infrastructure.database_reads import AUTHORING_MODULES_TABLE

    fields = ('module_catalogue_id', 'cohort_id', 'source_type', 'start_date', 'end_date',
              'calendar_country_code', 'observe_public_holidays', 'weekend_days_mode', 'weekend_days',
              'week_boundary_mode', 'week_starts_on', 'weeks_number', 'schedule_mode',
              'weekly_schedule', 'session_holidays', 'session_overrides')
    rows = [dict(row) for row in rows]
    ids = list(dict.fromkeys(row['module_catalogue_id'] for row in rows
        if 'holidayCalendar' not in row and any(key not in row for key in fields)))
    stored = {row['module_catalogue_id']: row for row in module_rows(ids,
        authoring_fetch_all=partial(authoring_fetch_all, ensure_tables=False, columns=fields),
        modules_table=AUTHORING_MODULES_TABLE)} if ids else {}
    if set(ids) != set(stored):
        raise CalendarUnavailable('The module delivery calendar is unavailable.')
    merged = [{**stored.get(row['module_catalogue_id'], {}), **row} for row in rows]
    _fill_authored_week_counts(merged, [row for row in rows if 'weeks_number' not in row], authoring_fetch_all)
    return hydrate_module_calendars(merged)


def _fill_authored_week_counts(merged, unsupplied, authoring_fetch_all):
    """Count a module's active week rows when no weeks_number is stored.

    Same rule as the programme card and the module structure endpoint: the
    stored weeks_number wins, and a module without one has the weeks it actually
    holds. The normalised database has no weeks_number column at all, so without
    this a calendar-weeks module planned zero weeks and every reader of this
    context dropped all of its live sessions. A caller-supplied weeks_number,
    even an empty one, is left alone.
    """
    from .catalogue.domain.archive_policy import active_week_rows
    from .catalogue.domain.values import parse_int
    from .catalogue.infrastructure.database_reads import AUTHORING_WEEKS_TABLE

    unsupplied_ids = {row['module_catalogue_id'] for row in unsupplied}
    missing = sorted({row['module_catalogue_id'] for row in merged
                      if row['module_catalogue_id'] in unsupplied_ids
                      and parse_int(row.get('weeks_number'), 0) <= 0})
    if not missing:
        return
    counts = {}
    for week in active_week_rows(authoring_fetch_all(
        AUTHORING_WEEKS_TABLE, 'module_catalogue_id = ANY(%s)', [missing], ensure_tables=False,
        columns=['module_catalogue_id', 'status', 'deleted_at', 'is_programme_deleted', 'is_deleted'],
    )):
        module_id = str(week.get('module_catalogue_id') or '').strip()
        counts[module_id] = counts.get(module_id, 0) + 1
    for row in merged:
        if row['module_catalogue_id'] in missing and counts.get(row['module_catalogue_id']):
            row['weeks_number'] = counts[row['module_catalogue_id']]


def module_session_plan_for_count(*args, **kwargs):
    from .catalogue.infrastructure.session_plan_composition import module_session_plan_for_count as read
    return read(*args, **kwargs)


def module_session_plan_for_weeks(*args, **kwargs):
    from .catalogue.infrastructure.session_plan_composition import module_session_plan_for_weeks as read
    return read(*args, **kwargs)


def project_module_session_plan_to_weeks(*args, **kwargs):
    """Enrich caller-owned in-memory weeks; the persistence writer is not exposed."""
    from .catalogue.infrastructure.session_plan_persistence import apply_module_session_plan_to_weeks
    return apply_module_session_plan_to_weeks(*args, **kwargs)


def calendar_read_generation():
    """Read the existing committed epoch, without schema bootstrap or a cache fallback.

    Failures disable response caching at the consumer. Epoch publication still
    depends on existing writers; this cannot guarantee successful invalidation.
    """
    from .catalogue.api.cache_generation import calendar_read_generation as read
    return read()
