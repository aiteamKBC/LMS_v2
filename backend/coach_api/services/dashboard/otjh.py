"""Live, slim Profile OTJH overlay for cached and durable Dashboard rows.

Read paths (every Dashboard learners/summary GET, including cache hits) reuse
each learner's OTJH facts for COACH_DASHBOARD_OTJH_CACHE_SECONDS (default 60).
Without it, every page, sort, search and the parallel summary request
recomputed the whole caseload's hours: about 100 queries and 3.5 s per
request (coach_dashboard_stage logs, 1-5 Dec 2026), on average 3.4 requests
per coach per minute. Snapshot builds still read fresh facts.
"""
import logging

from django.conf import settings
from django.core.cache import cache

from learner_api.canonical_learning import otjh_summary_bulk
from coach_api.selectors.otjh import learner_programme_window

from .timing import dashboard_stage

logger = logging.getLogger(__name__)

CACHE_PREFIX = "coach-dashboard-otjh:v1:"
DEFAULT_CACHE_SECONDS = 60


def otjh_cache_seconds():
    try:
        return max(0, int(getattr(settings, "COACH_DASHBOARD_OTJH_CACHE_SECONDS", DEFAULT_CACHE_SECONDS)))
    except (TypeError, ValueError):
        return DEFAULT_CACHE_SECONDS


def cached_otjh_summary_bulk(enrolment_ids):
    """otjh_summary_bulk with a short per-learner cache.

    The facts of one learner don't depend on the other learners in the batch,
    so each enrolment is cached on its own and only the missing ones are read.
    "No facts" (None) is cached too. Any cache error falls back to a fresh read.
    """
    ids = list(dict.fromkeys(int(value) for value in enrolment_ids if value is not None))
    seconds = otjh_cache_seconds()
    if not ids or not seconds:
        return otjh_summary_bulk(ids)
    keys = {f"{CACHE_PREFIX}{enrolment_id}": enrolment_id for enrolment_id in ids}
    try:
        cached = cache.get_many(list(keys))
    except Exception:
        logger.warning("coach_dashboard_otjh_cache_read_failed", exc_info=True)
        cached = {}
    result = {}
    for key, enrolment_id in keys.items():
        entry = cached.get(key)
        if isinstance(entry, dict) and "facts" in entry:
            result[enrolment_id] = entry["facts"]
    missing = [enrolment_id for enrolment_id in ids if enrolment_id not in result]
    if missing:
        fresh = otjh_summary_bulk(missing)
        for enrolment_id in missing:
            result[enrolment_id] = fresh.get(enrolment_id)
        try:
            cache.set_many({f"{CACHE_PREFIX}{enrolment_id}": {"facts": result[enrolment_id]} for enrolment_id in missing},
                           seconds)
        except Exception:
            logger.warning("coach_dashboard_otjh_cache_write_failed", exc_info=True)
    return result


def refresh_otjh_rows(payload, rows, *, today, totals=None, use_cache=False):
    from coach_api import views as domain

    rows_by_id = {str(row.id): row for row in rows}
    read = cached_otjh_summary_bulk if use_cache else otjh_summary_bulk
    with dashboard_stage("otjh_enrichment") as stats:
        if totals is None:
            totals = read([getattr(row, "enrolment_id", None) for row in rows])
        stats["row_count"] = len(totals)
    for learner in payload.get("learners") or []:
        row = rows_by_id.get(str(learner.get("id")))
        facts = totals.get(getattr(row, "enrolment_id", None))
        # Never use another profile's facts through a stale enrolment link.
        if facts is not None and facts["profile_id"] != int(row.id):
            facts = None
        facts = facts or {}
        start, end = learner_programme_window(row, getattr(row, "_caseload_source", None))
        learner.update(
            otjhCompleted=facts.get("actual"), otjhPlanned=facts.get("planned"),
            otjhProgrammeStartDate=domain.format_date(start),
            plannedEndDate=domain.format_date(end),
        )
        domain.apply_otjh_to_date_metrics(learner, today=today)
        learner["otjhTarget"] = learner["otjhTargetAsOfToday"]
        # Missing actual hours must remain unavailable, not a fabricated zero.
        if facts.get("actual") is None:
            learner.update(otjhProgressAsOfToday=None, otjhShortfallHours=None,
                           otjhDeltaHours=None, otjhRagStatus="unavailable")
    return payload
