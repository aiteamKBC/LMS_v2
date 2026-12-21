"""Off-the-job hours history, monthly targets and risk history for caseload learners."""

from coach_api.caseload.domain.status import get_lms_row_program_status
from coach_api.caseload.domain.status import normalize_program_status
from coach_api.monthly_activity.domain.entries import entry_activity_date
from coach_api.monthly_activity.domain.entries import monthly_activity_identity
from coach_api.monthly_activity.domain.entries import monthly_learning_detail
from coach_api.monthly_activity.domain.entries import monthly_learning_title
from coach_api.monthly_activity.domain.entries import monthly_learning_type
from coach_api.monthly_activity.domain.entries import reported_minutes
from coach_api.monthly_activity.domain.targets import component_expected_otjh_hours
from coach_api.monthly_activity.domain.targets import curriculum_monthly_target_hours
from coach_api.monthly_activity.domain.targets import curriculum_monthly_target_hours_weeks
from coach_api.monthly_activity.domain.targets import historical_progress_date
from coach_api.monthly_activity.domain.targets import monthly_target_start_date
from coach_api.monthly_activity.domain.targets import recent_month_end_dates
from coach_api.monthly_activity.domain.targets import training_plan_component_lookup
from coach_api.shared.domain.dates import format_date
from coach_api.shared.domain.values import clean_text
from coach_api.shared.infrastructure.databases import _same_database
from coach_api.shared.infrastructure.log import logger
from coach_api.shared.domain.month_validation import validate_month
from collections import defaultdict
from datetime import date
from django.db import DatabaseError
from django.db import connections
from django.utils import timezone
from learner_api.active_users import completed_hours_value_from_progress
from learner_api.active_users import dedupe_otjh_progress_records
from learner_api.ksb_codes import extract_ksb_codes
from learner_api.models import LearnerProfile
from learner_api.models import LearnerProgressEntry
from types import SimpleNamespace
import re


def parse_month_bounds(value: str | None) -> tuple[date, date, str, str]:
    return validate_month(value)


def monthly_target_training_plan(row: LearnerProfile | SimpleNamespace):
    # Caseload profiles prefetch the normalized module/week/component tree.
    # Never compare it with or replace it from enrolment-side compatibility JSON.
    return getattr(row, "training_plan", None) or []


def progress_entry_history_record(entry: LearnerProgressEntry) -> dict:
    submitted_at = (
        timezone.localtime(entry.submitted_at)
        if entry.submitted_at and timezone.is_aware(entry.submitted_at)
        else entry.submitted_at
    )
    started_at = (
        timezone.localtime(entry.started_at)
        if entry.started_at and timezone.is_aware(entry.started_at)
        else entry.started_at
    )
    return {
        "kind": entry.kind,
        "componentId": entry.component_ref,
        "quizId": entry.quiz_ref,
        "attempt": entry.attempt,
        "moduleTitle": entry.module_title,
        "weekTitle": entry.week_title,
        "componentTitle": entry.component_title,
        "expectedOtjh": entry.expected_otjh,
        "reportedTime": entry.reported_time,
        "submittedAt": submitted_at.isoformat() if submitted_at else "",
        "declaredCompletedAt": (
            entry.declared_completed_at.isoformat() if entry.declared_completed_at else ""
        ),
        "startedAt": started_at.isoformat() if started_at else "",
        "claimedSeconds": entry.claimed_seconds,
        "verifiedSeconds": entry.verified_seconds,
        "timeTrackingSource": entry.time_tracking_source,
    }


def caseload_progress_history(rows) -> dict[int, list[dict]]:
    """Load only the progress columns needed by the six-month risk chart."""
    learner_ids = [int(row.id) for row in rows or [] if getattr(row, "id", None) is not None]
    result: dict[int, list[dict]] = defaultdict(list)
    if not learner_ids:
        return result
    entries = (
        LearnerProgressEntry.objects
        .filter(learner_id__in=learner_ids)
        .exclude(kind="activity_event")
        # Must list every field progress_entry_history_record reads: a field
        # left out is deferred and costs one extra query per progress entry.
        .only(
            "learner_id", "kind", "component_ref", "quiz_ref", "attempt",
            "module_title", "week_title", "component_title", "expected_otjh",
            "reported_time", "submitted_at", "declared_completed_at", "started_at",
            "claimed_seconds", "verified_seconds", "time_tracking_source",
        )
        .order_by("learner_id", "entry_order", "id")
    )
    for entry in entries:
        result[int(entry.learner_id)].append(progress_entry_history_record(entry))
    return result


def build_monthly_risk_history(
    rows: list[LearnerProfile | SimpleNamespace],
    progress_by_learner: dict[int, list[dict]],
    expected_by_id: dict[str, float],
    *,
    today: date,
    hydrated_plans_by_learner: dict[int, object] | None = None,
) -> list[dict]:
    """Count active caseload learners whose OTJH variance was at risk.

    Closed months are reconstructed from timestamped OTJH activity and the
    cumulative target in the learner's current training plan. The open month
    deliberately uses the persisted current status, so its bar always agrees
    with the dashboard's current OTJH counter.
    """
    active_rows = [
        row for row in rows
        if normalize_program_status(get_lms_row_program_status(row)) == "active"
    ]
    hydrated_plans_by_learner = hydrated_plans_by_learner or {}
    learner_context = {
        int(row.id): (
            monthly_target_start_date(row),
            hydrated_plans_by_learner[int(row.id)]
            if int(row.id) in hydrated_plans_by_learner
            else monthly_target_training_plan(row),
        )
        for row in active_rows
    }
    points = []
    cutoffs = recent_month_end_dates(today)
    for cutoff in cutoffs:
        is_current_month = cutoff.year == today.year and cutoff.month == today.month
        at_risk = 0
        insufficient_history = False
        for row in active_rows:
            if is_current_month:
                normalized_status = re.sub(
                    r"[\s_-]+", "", clean_text(getattr(row, "otjh_status", None)).casefold()
                )
                at_risk += normalized_status == "atrisk"
                continue

            learner_start, training_plan = learner_context[int(row.id)]
            if learner_start is None or learner_start > cutoff:
                if learner_start is None:
                    insufficient_history = True
                continue
            target_hours = curriculum_monthly_target_hours(
                training_plan,
                learner_start,
                learner_start,
                cutoff,
                expected_by_id,
            )
            if target_hours <= 0:
                insufficient_history = True
                continue
            historical_progress = [
                record
                for record in progress_by_learner.get(int(row.id), [])
                if (historical_progress_date(record) or date.max) <= cutoff
            ]
            completed_hours = completed_hours_value_from_progress(historical_progress)
            shortfall = max(target_hours - completed_hours, 0)
            if shortfall > 40:
                at_risk += 1

        points.append({
            "month": cutoff.strftime("%Y-%m"),
            "label": cutoff.strftime("%b"),
            "count": at_risk,
            "available": not insufficient_history,
        })
    return points


def dashboard_monthly_risk_history(
    rows: list[LearnerProfile | SimpleNamespace],
    *,
    today: date,
) -> list[dict] | None:
    """Load the inputs for the six-month chart without writing snapshots."""
    active_rows = [
        row for row in rows
        if normalize_program_status(get_lms_row_program_status(row)) == "active"
    ]
    if not active_rows:
        return build_monthly_risk_history([], {}, {}, today=today)

    try:
        plans_by_learner = {
            int(row.id): monthly_target_training_plan(row)
            for row in active_rows
        }
        component_ids = [
            component_id
            for plan in plans_by_learner.values()
            for week in curriculum_monthly_target_hours_weeks(plan)
            for component_id in week
        ]
        expected_by_id = curriculum_expected_otjh_by_component_id(component_ids)
        progress_by_learner = caseload_progress_history(active_rows)
        return build_monthly_risk_history(
            active_rows,
            progress_by_learner,
            expected_by_id,
            today=today,
            hydrated_plans_by_learner=plans_by_learner,
        )
    except DatabaseError:
        logger.exception("coach_dashboard_monthly_risk_history_failed")
        return None


def _shared_expected_otjh(ids):
    """These components' expected_otjh from the shared curriculum cache, or None.

    Only when both aliases the lookup below tries are the same database: the
    alias fallback exists for a deployment where they are not, and there the
    original per-alias reads must decide.
    """
    if not _same_database("default", "enrolment"):
        return None
    from curriculum_api import content_cache
    try:
        with connections["default"].cursor() as cur:
            return content_cache.expected_otjh(cur, ids)
    except Exception as exc:
        logger.warning("Shared expected_otjh unavailable; reading by id: %s", exc)
        return None


def curriculum_expected_otjh_by_component_id(component_ids: list[str]) -> dict[str, float]:
    ids = sorted({clean_text(component_id) for component_id in component_ids if clean_text(component_id)})
    if not ids:
        return {}
    known = _shared_expected_otjh(ids)
    if known is not None:
        return {
            component_id: float(known[component_id])
            for component_id in ids
            if component_id in known and known[component_id] is not None
        }
    for alias in ("default", "enrolment"):
        try:
            with connections[alias].cursor() as cur:
                cur.execute(
                    "SELECT id, expected_otjh FROM curriculum.components WHERE id = ANY(%s)",
                    [ids],
                )
                values = {
                    component_id: float(expected)
                    for component_id, expected in cur.fetchall()
                    if expected is not None
                }
                if values:
                    return values
        except DatabaseError as exc:
            logger.warning("Could not look up component expected_otjh on %s: %s", alias, exc)
    return {}


def caseload_expected_otjh_batch(rows) -> SimpleNamespace | None:
    """Expected OTJH for every component the given rows' progress can name.

    One read for the whole caseload instead of one per learner.
    ``expected_otjh_from_batch`` then gives each learner exactly what
    ``curriculum_expected_otjh_by_component_id`` returns for its own ids.
    ``ids`` is every id looked up, so a learner naming any other id keeps
    its own read.
    """
    ids = set()
    for row in rows:
        cache = getattr(row, "_prefetched_objects_cache", None) or {}
        for entry in cache.get("progress_entries") or ():
            if getattr(entry, "kind", None) == "quiz_reading":
                component_id = f"quiz-reading:{entry.quiz_ref}:{entry.attempt or entry.pk}"
            else:
                component_id = entry.component_ref
            component_id = clean_text(component_id)
            if component_id:
                ids.add(component_id)
    if not ids:
        return None
    ordered = sorted(ids)
    return SimpleNamespace(ids=frozenset(ids), ordered=ordered, shared=_shared_expected_otjh(ordered), by_alias={})


def _batch_alias_values(batch, alias):
    """``{id: expected}`` (non-null) on one alias for the batch, or None on error."""
    if alias not in batch.by_alias:
        try:
            with connections[alias].cursor() as cur:
                cur.execute(
                    "SELECT id, expected_otjh FROM curriculum.components WHERE id = ANY(%s)",
                    [batch.ordered],
                )
                batch.by_alias[alias] = {
                    component_id: float(expected)
                    for component_id, expected in cur.fetchall()
                    if expected is not None
                }
        except DatabaseError as exc:
            logger.warning("Could not look up component expected_otjh on %s: %s", alias, exc)
            batch.by_alias[alias] = None
    return batch.by_alias[alias]


def expected_otjh_from_batch(batch, component_ids) -> dict[str, float] | None:
    """One learner's ``curriculum_expected_otjh_by_component_id`` from a batch.

    None when the batch did not look up every one of these ids.
    """
    ids = sorted({clean_text(component_id) for component_id in component_ids if clean_text(component_id)})
    if batch is None or not set(ids) <= batch.ids:
        return None
    if not ids:
        return {}
    if batch.shared is not None:
        known = batch.shared
        return {
            component_id: float(known[component_id])
            for component_id in ids
            if component_id in known and known[component_id] is not None
        }
    for alias in ("default", "enrolment"):
        values = _batch_alias_values(batch, alias)
        if values is None:
            continue
        own = {component_id: values[component_id] for component_id in ids if component_id in values}
        if own:
            return own
    return {}


def build_otjh_completed_entries(
    progress_entries: list[dict],
    activity_entries: list[dict],
    training_plan,
    *,
    expected_by_id: dict[str, float] | None = None,
) -> list[dict]:
    component_lookup = training_plan_component_lookup(training_plan)
    activity_by_quiz: dict[str, dict] = {}
    activity_by_component: dict[str, dict] = {}

    for activity in activity_entries:
        if not isinstance(activity, dict):
            continue
        quiz_id = clean_text(activity.get("quizId"))
        component_id = clean_text(activity.get("componentId"))
        kind = clean_text(activity.get("kind")).lower()
        if quiz_id and quiz_id not in activity_by_quiz:
            activity_by_quiz[quiz_id] = activity
        if component_id:
            keyed_component = f"{kind}:{component_id}" if kind else component_id
            activity_by_component.setdefault(keyed_component, activity)
            activity_by_component.setdefault(component_id, activity)

    entries: list[dict] = []
    if expected_by_id is None:
        expected_by_id = curriculum_expected_otjh_by_component_id([
            clean_text(entry.get("componentId"))
            for entry in progress_entries
            if isinstance(entry, dict)
        ])
    for index, entry in enumerate(dedupe_otjh_progress_records(progress_entries)):
        if not isinstance(entry, dict):
            continue

        kind = clean_text(entry.get("kind")).lower()
        quiz_id = clean_text(entry.get("quizId"))
        component_id = clean_text(entry.get("componentId"))
        component_meta = component_lookup.get(component_id, {})
        expected_hours = component_expected_otjh_hours(component_id, component_meta, expected_by_id, entry)
        minutes = expected_hours * 60 if expected_hours is not None else reported_minutes(entry.get("reportedTime"))
        if minutes <= 0:
            continue

        activity = (
            activity_by_quiz.get(quiz_id)
            if quiz_id
            else activity_by_component.get(f"{kind}:{component_id}") or activity_by_component.get(component_id)
        )
        merged_entry = {
            **(activity or {}),
            **entry,
            "title": (
                clean_text(entry.get("title"))
                or clean_text(entry.get("quizName"))
                or clean_text(entry.get("componentTitle"))
                or clean_text((activity or {}).get("title"))
                or clean_text(component_meta.get("title"))
            ),
            "module": (
                clean_text(entry.get("moduleTitle") or entry.get("module"))
                or clean_text((activity or {}).get("module"))
                or clean_text(component_meta.get("module"))
            ),
            "week": (
                clean_text(entry.get("weekTitle") or entry.get("week"))
                or clean_text((activity or {}).get("week"))
                or clean_text(component_meta.get("week"))
            ),
        }
        # Declared first, exactly as entry_activity_date orders it: this month's
        # list is filtered by the declared instant, so the date shown beside an
        # entry has to be the same one, or a September list prints October dates.
        recorded_at = (
            clean_text(entry.get("declaredCompletedAt"))
            or clean_text(entry.get("submittedAt"))
            or clean_text((activity or {}).get("at"))
            or clean_text(entry.get("startedAt"))
        )
        entries.append({
            "id": f'{monthly_activity_identity(merged_entry, index)}:{index}',
            "title": monthly_learning_title(merged_entry),
            "typeLabel": monthly_learning_type(merged_entry),
            "kind": kind or "activity",
            "module": clean_text(merged_entry.get("module")) or "--",
            "week": clean_text(merged_entry.get("week")) or "--",
            "reportedTime": clean_text(entry.get("reportedTime")) or "--",
            "hours": round(minutes / 60, 2),
            "completedAt": recorded_at or "",
            "completedDate": format_date(recorded_at or entry_activity_date(entry)),
            "detail": monthly_learning_detail(merged_entry),
            "ksbs": sorted(extract_ksb_codes(entry.get("ksbs"))),
        })

    entries.sort(
        key=lambda item: (
            clean_text(item.get("completedAt")),
            clean_text(item.get("title")),
        ),
        reverse=True,
    )
    return entries
