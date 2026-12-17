"""Live, slim Profile OTJH overlay for cached and durable Dashboard rows.

Read paths reuse the directory's canonical learner cache. Source writes
invalidate its revision, so the next request sees new hours without waiting
for a time-to-live or rereading unchanged learners. Snapshot builds read fresh.
"""
from learner_api.canonical_learning import otjh_summary_bulk
from coach_api.selectors.otjh import learner_programme_window

from .timing import dashboard_stage

def cached_otjh_summary_bulk(enrolment_ids, *, profiles=None):
    """Use write-invalidated facts only with the caller's owned profiles.

    Older callers supplying only enrolment IDs read fresh. The former TTL cache
    cannot establish canonical ownership or notice a source write.
    """
    ids = list(dict.fromkeys(int(value) for value in enrolment_ids if value is not None))
    if not ids:
        return {}
    if profiles is None:
        return otjh_summary_bulk(ids)
    from .chart_cache import otjh_totals
    requested = set(ids)
    owned = [row for row in profiles if getattr(row, 'enrolment_id', None) in requested]
    result = otjh_totals(owned, read_totals=otjh_summary_bulk)
    return {ident: result.get(ident) for ident in ids}


def refresh_otjh_rows(payload, rows, *, today, totals=None, use_cache=False):
    from coach_api import views as domain

    rows_by_id = {str(row.id): row for row in rows}
    with dashboard_stage("otjh_enrichment") as stats:
        if totals is None:
            ids = [getattr(row, "enrolment_id", None) for row in rows]
            totals = (cached_otjh_summary_bulk(ids, profiles=rows) if use_cache
                      else otjh_summary_bulk(ids))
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
