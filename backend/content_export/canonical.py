"""Canonical Curriculum read projections shared by Content Export V1 and V2."""

from curriculum_api.canonical_read_sql import (
    component_ksb_mappings_sql,
    current_status_sql,
    standard_source_sql,
)
from curriculum_api.catalogue.domain.calendar_policy import (
    country_reference,
    effective_configuration,
)


def active(alias):
    """Approved Curriculum lifecycle predicate for a named SQL alias."""
    return current_status_sql(alias)


def programme_current(module_alias="m", programme_alias="p"):
    """A module is current only when it and its owning programme are current."""
    return (
        f"{active(module_alias)} AND "
        f"({programme_alias}.programme_id IS NULL OR {active(programme_alias)})"
    )


def ksb_mappings(component_alias="c"):
    return component_ksb_mappings_sql(component_alias)


def standard_source(programme_alias="p"):
    return standard_source_sql(programme_alias)


CALENDAR_COLUMNS = """m.calendar_country_code,m.observe_public_holidays,
    m.weekend_days_mode,m.weekend_days,
    co.cohort_id AS _cohort_present,
    co.calendar_country_code AS _cohort_calendar_country_code,
    co.observe_public_holidays AS _cohort_observe_public_holidays,
    co.weekend_days_mode AS _cohort_weekend_days_mode,
    co.weekend_days AS _cohort_weekend_days"""


def attach_calendar_policy(conn, row):
    """Resolve the legacy calendar-policy DTO from normalized stored owners.

    The compatibility field remains public, but its value is now calculated by
    the same pure Curriculum domain rule used by module scheduling.  Calendar
    country rows are reference data; no write/bootstrap helper is invoked.
    """
    module = {
        key: row.pop(key, None)
        for key in (
            "calendar_country_code",
            "observe_public_holidays",
            "weekend_days_mode",
            "weekend_days",
        )
    }
    cohort = {
        key: row.pop("_cohort_" + key, None)
        for key in (
            "calendar_country_code",
            "observe_public_holidays",
            "weekend_days_mode",
            "weekend_days",
        )
    }
    cohort = cohort if row.pop("_cohort_present", None) else None
    reference = country_reference(
        list(
            conn.execute(
                """SELECT country_code,country_name,is_supported,default_weekend_days
                FROM curriculum.calendar_countries ORDER BY country_code"""
            )
        )
    )
    policy = effective_configuration(module, cohort, reference)
    row["calendar_policy"] = {
        **policy,
        "excludedHolidayIds": [],
        "manualHolidays": [],
    }
    return row
