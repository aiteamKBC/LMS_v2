"""Monthly OTJH targets from a learner's training plan: component lookups, expected hours and month windows. Pure: works on values the caller already loaded."""

from __future__ import annotations

from typing import TYPE_CHECKING

from calendar import monthrange
from coach_api.shared.domain.dates import parse_date_value
from coach_api.shared.domain.values import clean_text
from coach_api.shared.domain.values import list_or_empty
from datetime import date
from datetime import datetime
from datetime import timedelta
from types import SimpleNamespace

if TYPE_CHECKING:  # annotation only; the domain never loads Django models
    from learner_api.models import LearnerProfile


def curriculum_monthly_target_hours_weeks(training_plan) -> list[list[str]]:
    """Training plan components grouped by week, in plan order.

    A learner's plan is a flat sequence of weeks (module order, then week order
    within it) with no date of its own. Split out from
    `curriculum_monthly_target_hours` so callers can collect component ids
    across many learners and fetch `expected_otjh` in one batched query instead
    of one per learner.
    """
    weeks: list[list[str]] = []
    for module in list_or_empty(training_plan):
        if not isinstance(module, dict):
            continue
        for week in list_or_empty(module.get("weeks")):
            if not isinstance(week, dict):
                continue
            component_ids = [
                training_plan_component_id(component)
                for component in list_or_empty(week.get("components"))
                if isinstance(component, dict) and training_plan_component_id(component)
            ]
            weeks.append(component_ids)
    return weeks


def training_plan_has_components(training_plan) -> bool:
    return any(component_ids for component_ids in curriculum_monthly_target_hours_weeks(training_plan))


def training_plan_component_count(training_plan) -> int:
    return sum(len(component_ids) for component_ids in curriculum_monthly_target_hours_weeks(training_plan))


def training_plan_component_id(component: dict) -> str:
    return clean_text(
        component.get("componentId")
        or component.get("component_id")
        or component.get("id")
    )


def training_plan_expected_otjh_lookup(training_plan) -> dict[str, float]:
    lookup: dict[str, float] = {}
    for module in list_or_empty(training_plan):
        if not isinstance(module, dict):
            continue
        for week in list_or_empty(module.get("weeks")):
            if not isinstance(week, dict):
                continue
            for component in list_or_empty(week.get("components")):
                if not isinstance(component, dict):
                    continue
                component_id = training_plan_component_id(component)
                expected = component.get("expectedOtjh")
                if expected in (None, ""):
                    expected = component.get("expected_otjh")
                if not component_id or expected in (None, ""):
                    continue
                try:
                    lookup[component_id] = float(expected)
                except (TypeError, ValueError):
                    continue
    return lookup


def curriculum_monthly_target_hours(
    training_plan,
    learner_start_date: date | None,
    start_date: date,
    end_date: date,
    expected_by_id: dict[str, float],
) -> float:
    """The learner's own planned OTJH for one month, read off their training plan.

    A week's components count toward the month whose [start_date, end_date]
    window contains that week's start. This is an estimate, not the authored
    calendar: weeks are assumed contiguous with no gaps for holidays or breaks.

    `expected_by_id` is a pre-fetched, batched lookup (see
    `curriculum_monthly_target_hours_weeks` and `curriculum_expected_otjh_by_component_id`)
    — this function does no DB work of its own.
    """
    raw_weeks = [
        week
        for module in list_or_empty(training_plan)
        if isinstance(module, dict)
        for week in list_or_empty(module.get("weeks"))
        if isinstance(week, dict)
    ]
    if not raw_weeks:
        return 0.0

    plan_expected_by_id = training_plan_expected_otjh_lookup(training_plan)
    total_hours = 0.0
    for index, week in enumerate(raw_weeks):
        explicit_start = parse_date_value(
            week.get("sessionDate") or week.get("session_date")
            or week.get("startDate") or week.get("start_date")
            or week.get("weekStart") or week.get("week_start")
        )
        if isinstance(explicit_start, datetime):
            explicit_start = explicit_start.date()
        # Prefer authored curriculum week dates. Older plans have no dates, so
        # retain the contiguous-week calculation from the learner start date;
        # when that is also absent, anchor week 1 to the requested month.
        week_start = explicit_start or (
            (learner_start_date or start_date) + timedelta(weeks=index)
        )
        if not (start_date <= week_start <= end_date):
            continue
        component_ids = [
            training_plan_component_id(component)
            for component in list_or_empty(week.get("components"))
            if isinstance(component, dict) and training_plan_component_id(component)
        ]
        total_hours += sum(
            expected_by_id.get(component_id, plan_expected_by_id.get(component_id, 0.0))
            for component_id in component_ids
        )
    return round(total_hours, 1)


def monthly_target_start_date(row: LearnerProfile | SimpleNamespace) -> date | None:
    source = getattr(row, "_caseload_source", None)
    start_value = getattr(source, "start_date", None) if source is not None else None
    start_value = start_value or getattr(row, "start_date", None)
    start_date = parse_date_value(start_value)
    if isinstance(start_date, datetime):
        return start_date.date()
    return start_date


def recent_month_end_dates(today: date, count: int = 6) -> list[date]:
    """Month-end cut-offs ending with ``today`` for the open month."""
    first_of_this_month = today.replace(day=1)
    cutoffs: list[date] = []
    for months_back in range(count - 1, -1, -1):
        absolute_month = first_of_this_month.year * 12 + first_of_this_month.month - 1 - months_back
        year, zero_based_month = divmod(absolute_month, 12)
        month = zero_based_month + 1
        cutoffs.append(
            today
            if months_back == 0
            else date(year, month, monthrange(year, month)[1])
        )
    return cutoffs


def historical_progress_date(record: dict) -> date | None:
    # Same rule as entry_activity_date: reporting follows the declared working
    # instant, audit keeps the real click.
    value = record.get("declaredCompletedAt") or record.get("submittedAt") or record.get("startedAt")
    parsed = parse_date_value(value)
    return parsed.date() if isinstance(parsed, datetime) else parsed


def training_plan_component_lookup(training_plan) -> dict[str, dict[str, str]]:
    lookup: dict[str, dict[str, str]] = {}
    for module in list_or_empty(training_plan):
        if not isinstance(module, dict):
            continue
        module_title = clean_text(module.get("moduleTitle") or module.get("module"))
        for week in list_or_empty(module.get("weeks")):
            if not isinstance(week, dict):
                continue
            week_title = clean_text(week.get("weekTitle") or week.get("week"))
            for component in list_or_empty(week.get("components")):
                if not isinstance(component, dict):
                    continue
                component_id = training_plan_component_id(component)
                if not component_id:
                    continue
                lookup[component_id] = {
                    "module": module_title,
                    "week": week_title,
                    "title": clean_text(component.get("componentTitle") or component.get("title")),
                    "expectedOtjh": component.get("expectedOtjh") or component.get("expected_otjh"),
                }
    return lookup


def component_expected_otjh_hours(component_id: str, component_meta: dict, expected_by_id: dict[str, float], progress_entry: dict | None = None) -> float | None:
    if isinstance(progress_entry, dict):
        snapshot_expected = progress_entry.get("expectedOtjh") or progress_entry.get("expected_otjh")
        if snapshot_expected not in (None, ""):
            try:
                return float(snapshot_expected)
            except (TypeError, ValueError):
                pass
    if component_id in expected_by_id:
        return expected_by_id[component_id]
    expected = component_meta.get("expectedOtjh")
    if expected in (None, ""):
        return None
    try:
        return float(expected)
    except (TypeError, ValueError):
        return None
