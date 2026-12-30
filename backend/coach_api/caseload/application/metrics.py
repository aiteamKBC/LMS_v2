"""Caseload progress, KSB, hours and attendance metrics.

This module keeps the overlays that put metrics on a serialized learner row
(apply_otjh_to_date_metrics, apply_canonical_learner_metrics,
apply_audit_hour_totals). The bulk reads live beside it: progress_projections
(KSB fallback and latest activity), audit_figures (audit KSB counts and OTJ
hours), canonical_metrics (the learner dashboard facts) and attendance_metrics
(attendance summaries and KBC rates). They are re-exported here, so existing
imports keep working; coach_api.views stays the patch point.
"""

from coach_api.caseload.domain.ksb_progress import derive_ksb_status
from coach_api.caseload.domain.status import build_active_user_risk_flags
from coach_api.caseload.domain.status import determine_active_user_status
from coach_api.shared.domain.dates import parse_date_value
from coach_api.shared.domain.values import clean_text
from coach_api.shared.domain.values import percentage
from coach_api.shared.domain.values import to_number
from datetime import date
from datetime import datetime
from django.utils import timezone
from learner_api.learner_detail import otjh_status_from_variance
from coach_api.caseload.application.progress_projections import (  # noqa: F401 - compatibility exports
    caseload_completed_ksb_codes,
    caseload_dashboard_progress_projections,
    caseload_latest_learning_activities,
    learner_activity_feed_entries,
)
from coach_api.caseload.application.audit_figures import (  # noqa: F401 - compatibility exports
    caseload_audit_hour_totals,
    caseload_evidenced_ksb_counts,
)
from coach_api.caseload.application.canonical_metrics import (  # noqa: F401 - compatibility exports
    caseload_canonical_metrics,
)
from coach_api.caseload.application.attendance_metrics import (  # noqa: F401 - compatibility exports
    caseload_canonical_attendance,
    caseload_kbc_attendance_rates,
)


def apply_otjh_to_date_metrics(payload: dict, *, today: date | None = None) -> dict:
    """Attach the canonical coach-facing OTJH target and RAG fields.

    ``otjhPlanned`` is the whole-programme plan and ``otjhCompleted`` is the
    active canonical actual.  The dashboard target is the portion of that plan
    due by the business date, paced over the programme window.  These fields
    are emitted by the API so cards, tables, filters and KPI legends do not
    each re-implement the denominator in the browser.

    A missing/invalid programme window stays unavailable. Legacy target fields
    can contain whole-programme totals and cannot supply target-to-date.
    """
    total = to_number(payload.get("otjhPlanned"))

    start = parse_date_value(payload.get("otjhProgrammeStartDate", payload.get("startDate")))
    end = parse_date_value(payload.get("plannedEndDate"))
    start_day = start.date() if isinstance(start, datetime) else start
    end_day = end.date() if isinstance(end, datetime) else end
    current_day = today or timezone.localdate()

    target: float | None = None
    target_source = "unavailable"
    if total > 0 and start_day and end_day and end_day > start_day:
        if current_day < start_day:
            target = 0.0
        elif current_day >= end_day:
            target = total
        else:
            elapsed_days = (current_day - start_day).days
            programme_days = (end_day - start_day).days
            target = max(0.0, min(total, total * elapsed_days / programme_days))
        target_source = "ssot:programme-plan-window"

    actual = to_number(payload.get("otjhCompleted"))
    # Classify the same precision exposed by the API, so a rounded 40h
    # shortfall cannot be labelled >40h by an unrounded intermediate.
    target = round(target, 2) if target is not None else None
    if target is None or payload.get("otjhCompleted") is None:
        status = "unavailable"
        percent = None
        shortfall = None
        delta = None
    else:
        shortfall = round(max(target - actual, 0.0), 2)
        delta = actual - target
        # Keep the frontend boundary exact: >40 is red, >20 is amber.
        status = "at-risk" if shortfall > 40 else "need-attention" if shortfall > 20 else "on-track"
        percent = max(0.0, min(100.0, (actual / target) * 100)) if target > 0 else None

    payload["otjhTargetAsOfToday"] = round(target, 2) if target is not None else None
    payload["otjhProgressAsOfToday"] = round(percent, 2) if percent is not None else None
    payload["otjhShortfallHours"] = round(shortfall, 2) if shortfall is not None else None
    payload["otjhDeltaHours"] = round(delta, 2) if delta is not None else None
    payload["otjhRagStatus"] = status
    payload["otjhRagSource"] = target_source
    return payload


def apply_canonical_learner_metrics(payload: dict, metrics: dict | None, *, learner_workspace=False) -> dict:
    """Overlay the exact learner-profile metrics onto a coach learner row.

    The caseload table and learner case file are two views of the same learner
    facts. The Case File header prefers the canonical planned total, so the
    table must use that same denominator after audit enrichment.
    """
    if not metrics and not learner_workspace:
        return payload
    metrics = metrics or {}
    programme = metrics.get("programme") or {}
    ksb = metrics.get("ksb") or {}
    otjh = metrics.get("otjh") or {}

    canonical_plan = otjh.get("planned")
    # Match buildCoachLearnerCaseFileData's nullish fallback exactly:
    # canonical planned hours first, then learner-detail target hours.
    fallback_plan = payload.get("otjhPlanned")
    if fallback_plan is None:
        fallback_plan = payload.get("otjhTarget")
    if learner_workspace:
        # Overview prefers the Aptem programme plan and shows the canonical
        # actual total, rather than the Case File's completed-only total.
        if metrics.get("aptem_planned_total") is not None:
            canonical_plan = metrics["aptem_planned_total"]
        fallback_plan = None
    resolved_plan = canonical_plan if canonical_plan is not None else fallback_plan
    payload["otjhTarget"] = resolved_plan
    payload["otjhPlanned"] = resolved_plan
    completed_actual = otjh.get("actual") if learner_workspace else otjh.get("completed_actual", otjh.get("actual"))
    if learner_workspace:
        payload["otjhCompleted"] = completed_actual
    elif completed_actual is not None:
        payload["otjhCompleted"] = to_number(completed_actual)
    payload["otjhActual"] = otjh.get("actual")

    payload["programmeCompleted"] = programme.get("completed")
    payload["programmeTarget"] = programme.get("total")
    payload["programmeProgress"] = programme.get("percent")
    payload["programmeProgressAvailable"] = programme.get("status") == "ready"
    payload["componentsCompleted"] = programme.get("completed")
    payload["componentsPlanned"] = programme.get("total")
    payload["activityProgress"] = programme.get("percent")
    payload["activityProgressAvailable"] = programme.get("status") == "ready"
    # Preserve the established fallback when the canonical reader cannot
    # produce a complete KSB population. Dashboard payloads start unavailable,
    # so no ratio is invented here.
    if learner_workspace and ksb.get("status") != "ready":
        payload.update(ksbCompleted=None, ksbTarget=None, ksbProgress=None,
                       ksbProgressAvailable=False, ksbStatus="Unavailable")
    if ksb.get("status") == "ready":
        payload["ksbCompleted"] = ksb.get("completed")
        payload["ksbTarget"] = ksb.get("total")
        payload["ksbProgress"] = ksb.get("percent") or 0
        payload["ksbProgressAvailable"] = True
        payload["ksbStatus"] = derive_ksb_status(ksb.get("completed"), ksb.get("total"))

    target = to_number(payload.get("otjhTarget"))
    actual = to_number(payload.get("otjhCompleted"))
    hours_available = target > 0
    hours_progress = percentage(actual, target) if hours_available else 0
    if metrics.get("migrated"):
        payload["overallProgress"] = programme.get("percent")
        payload["overallProgressAvailable"] = programme.get("status") == "ready"
    else:
        payload["overallProgress"] = hours_progress
        payload["overallProgressAvailable"] = hours_available
    progress_variance = clean_text(payload.get("progressVariance"))
    payload["otjhStatus"] = otjh_status_from_variance(
        actual - target if target > 0 else None
    )
    component_available = programme.get("status") == "ready"
    component_progress = int(round(to_number(programme.get("percent")))) if component_available else 0
    ksb_available = payload["ksbProgressAvailable"]
    ksb_progress = int(round(to_number(payload["ksbProgress"]))) if ksb_available else 0
    payload["status"] = determine_active_user_status(
        program_status=payload.get("rawProgramStatus") or payload.get("enrollmentStatus") or "",
        otjh_status=payload.get("otjhStatus") or "", progress_variance=progress_variance,
        hours_progress=hours_progress, hours_available=hours_available,
        ksb_progress=ksb_progress, ksb_available=ksb_available,
        component_progress=component_progress, component_available=component_available,
    )
    payload["riskFlags"] = build_active_user_risk_flags(
        otjh_status=payload.get("otjhStatus") or "", ksb_status=payload.get("ksbStatus") or "", progress_variance=progress_variance,
        hours_progress=hours_progress, hours_available=hours_available,
        ksb_progress=ksb_progress, ksb_available=ksb_available,
        component_progress=component_progress, component_available=component_available,
    )
    payload["metricsSource"] = "learner-dashboard"
    if metrics.get("migrated"):
        payload["ksbSource"] = "learner-dashboard"
        payload["otjhSource"] = "learner-dashboard"
    return apply_otjh_to_date_metrics(payload)


def apply_audit_hour_totals(payload: dict, totals: dict | None) -> dict:
    """Overlay the Audit OTJ figures on one serialized caseload learner.

    Mirrors the learner workspace's own precedence (workspace/learner/page.tsx):
    the Audit pair replaces completed/planned when present, and the
    cumulative-to-date `otjhTarget` is rescaled by the same ratio so a card
    showing "x% - completed / target" stays internally consistent. A missing
    half of the pair leaves that half untouched.
    """
    if not totals:
        return payload
    planned = totals.get("audit_tp_planned")
    actual = totals.get("audit_lms_actual")
    if actual is not None:
        payload["otjhCompleted"] = actual
    if planned is not None:
        previous_planned = to_number(payload.get("otjhPlanned"))
        previous_target = to_number(payload.get("otjhTarget"))
        # otjhTarget paces the programme plan to the current week, so carry that
        # pacing over to the audit plan rather than dropping back to the whole
        # programme total, which would read as "behind" for everyone.
        #
        # The serializers floor otjhTarget at 1 (`max(..., 1)`), so a stored 1
        # against a larger plan is that placeholder rather than a real to-date
        # figure -- rescaling it would invent a target. Those learners fall back
        # to the whole audit plan, the same denominator their own workspace uses.
        ratio = previous_target / previous_planned if previous_planned > 0 else 0
        paced = previous_target > 1 and 0 < ratio <= 1
        payload["otjhTarget"] = max(round(planned * ratio, 2), 1) if paced else planned
        payload["otjhPlanned"] = planned
    # `overallProgress` is the OTJH-against-target percentage the cards print
    # beside the hours ratio, so it has to be recomputed off the overlaid pair
    # or the two would disagree on the same card.
    payload["overallProgress"] = percentage(payload["otjhCompleted"], payload["otjhTarget"])
    payload["overallProgressAvailable"] = True
    payload["otjhSource"] = "audit"
    return apply_otjh_to_date_metrics(payload)
