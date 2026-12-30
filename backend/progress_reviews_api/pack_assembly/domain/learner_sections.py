"""Learner, review, programme progress and OTJ sections of the pack."""

from __future__ import annotations

from datetime import date

from progress_reviews_api.pack_assembly.domain.ksb_progress import completed_component_ids
from progress_reviews_api.pack_assembly.domain.pack_values import (
    NOT_AVAILABLE,
    _clean,
    _num,
    _parse_date,
)
from progress_reviews_api.period import ReviewPeriod


def _build_learner_section(source, profile, detail, warnings: list) -> dict:
    start = _parse_date(getattr(profile, "start_date", None)) or _parse_date(getattr(source, "start_date", None))
    end = (
        _parse_date(getattr(profile, "end_date", None))
        or _parse_date(getattr(source, "end_date", None))
        or _parse_date(getattr(source, "apprenticeship_end_date", None))
        or _parse_date(getattr(source, "practical_period_end_date", None))
    )
    programme = detail.get("programme") or getattr(source, "programme", None) or NOT_AVAILABLE
    role = NOT_AVAILABLE
    warnings.append("Learner job role/title has no source column in the current schema; reported as 'Not available'.")

    return {
        "learner_id": str(source.id),
        "full_name": detail.get("name") or _clean(source.username) or NOT_AVAILABLE,
        "email": detail.get("email") or _clean(source.email) or NOT_AVAILABLE,
        "programme": programme,
        # The standard's name IS the programme name in this schema — there is
        # no separate "apprenticeship standard" column to source this from.
        "apprenticeship_standard": programme,
        "employer": detail.get("employer") or _clean(source.employer) or NOT_AVAILABLE,
        "role": role,
        "manager_name": detail.get("lineManager") or _clean(source.line_manager) or NOT_AVAILABLE,
        "cohort": detail.get("cohort") or _clean(source.cohort) or NOT_AVAILABLE,
        "group": detail.get("group") or _clean(source.group) or NOT_AVAILABLE,
        "coach": _clean(getattr(profile, "coach_name", None)) or _clean(source.coach_name) or NOT_AVAILABLE,
        "programme_start_date": start.isoformat() if start else NOT_AVAILABLE,
        "planned_end_date": end.isoformat() if end else NOT_AVAILABLE,
        "active_status": bool(profile and _clean(getattr(profile, "lifecycle_status", "")).lower() == "active"),
    }


def _build_review_section(period: ReviewPeriod, *, review_id, generated_by, generated_at) -> dict:
    return {
        "review_id": review_id,
        "review_number": period.review_number,
        "review_date": period.review_date.isoformat(),
        "review_period_start": period.review_period_start.isoformat(),
        "review_period_end": period.review_period_end.isoformat(),
        "action_period_start": period.action_period_start.isoformat(),
        "action_period_end": period.action_period_end.isoformat(),
        "generated_by": generated_by or NOT_AVAILABLE,
        "generated_at": generated_at.isoformat(),
    }


def _programme_elapsed_fraction(source, profile, on_day):
    start = _parse_date(getattr(source, "start_date", None)) or _parse_date(getattr(profile, "start_date", None))
    end = _parse_date(getattr(profile, "end_date", None)) or _parse_date(getattr(source, "end_date", None))
    if not (start and end and end > start):
        return None
    return max(0.0, min(1.0, (on_day - start).days / (end - start).days))


def _build_progress_section(detail: dict, source, profile, metrics, period: ReviewPeriod, warnings: list):
    """Programme progress is activities completed out of activities planned,
    the learner dashboard's own figure (dashboard_metrics.read_metrics), not
    an OTJ-hours ratio. The target is the share of programme time elapsed by
    the review date."""
    programme = (metrics or {}).get("programme") or {}
    ready = programme.get("status") == "ready" and programme.get("percent") is not None
    current_pct = round(programme["percent"]) if ready else None
    elapsed = _programme_elapsed_fraction(source, profile, period.review_date)
    target_pct = round(elapsed * 100) if elapsed is not None else None
    if current_pct is None:
        warnings.append("Programme progress could not be computed (learner activity metrics unavailable).")
    if target_pct is None:
        warnings.append("Programme progress target could not be computed (missing or invalid programme dates).")

    done_ids = completed_component_ids(detail)
    modules: dict[str, dict] = {}
    for component in detail.get("components") or []:
        module = component.get("module") or NOT_AVAILABLE
        bucket = modules.setdefault(module, {"module": module, "total": 0, "done": 0})
        bucket["total"] += 1
        if component.get("componentId") in done_ids:
            bucket["done"] += 1

    lms_modules = []
    next_module = None
    for module_name, bucket in modules.items():
        pct = round(bucket["done"] / bucket["total"] * 100) if bucket["total"] else 0
        lms_modules.append({"module": module_name, "completion_percentage": pct, "components_done": bucket["done"], "components_total": bucket["total"]})
        if pct < 100 and next_module is None:
            next_module = module_name
    if next_module is None:
        next_module = detail.get("currentModule") or NOT_AVAILABLE

    warnings.append("Overdue LMS activities could not be determined: no due-date column exists on curriculum components.")

    progress = {
        "current_programme_progress_percentage": current_pct if current_pct is not None else NOT_AVAILABLE,
        "target_progress_percentage": target_pct if target_pct is not None else NOT_AVAILABLE,
        "progress_variance": (current_pct - target_pct) if current_pct is not None and target_pct is not None else NOT_AVAILABLE,
        "next_module": next_module,
        "overdue_lms_activities": NOT_AVAILABLE,
        "action_notes": (
            "Agree the next module or evidence project for the upcoming action period."
            if next_module and next_module != NOT_AVAILABLE
            else "Confirm the learner's next learning activity with their coach."
        ),
    }
    return progress, lms_modules


def _build_otj_section(source, profile, detail: dict, metrics, warnings: list) -> dict:
    """OTJ hours from dashboard_metrics.read_metrics, with the target rescaled
    and the RAG status derived as the coach caseload does
    (coach_api.views.apply_canonical_learner_metrics). Missing current actuals
    remain unavailable instead of substituting the profile's legacy cache."""
    from learner_api.learner_detail import otjh_status_from_variance

    completed = None
    target = _num(getattr(profile, "target_hours", None))
    planned = _num(getattr(profile, "planned_hours", None))
    minimum = _num(getattr(source, "minimum_required_hours", None))
    status = _clean(getattr(profile, "otjh_status", None)) or detail.get("otjhStatus") or NOT_AVAILABLE

    otjh = (metrics or {}).get("otjh") or {}
    if otjh.get("planned") is not None:
        canonical_plan = _num(otjh["planned"])
        ratio = target / planned if target is not None and planned else None
        if ratio is not None and target > 1 and 0 < ratio <= 1:
            target = max(round(canonical_plan * ratio, 2), 1)
        planned = canonical_plan
    if otjh.get("actual") is not None:
        completed = round(_num(otjh["actual"]), 1)
    else:
        warnings.append("Current accepted OTJ hours are unavailable.")
    if completed is not None and target:
        status = otjh_status_from_variance(completed - target)

    start = _parse_date(getattr(profile, "start_date", None)) or _parse_date(getattr(source, "start_date", None))
    end = _parse_date(getattr(profile, "end_date", None)) or _parse_date(getattr(source, "end_date", None))
    forecast = NOT_AVAILABLE
    if completed is not None and start and end and end > start:
        today = date.today()
        elapsed_days = max((min(today, end) - start).days, 1)
        total_days = (end - start).days
        elapsed_fraction = min(1.0, elapsed_days / total_days) if total_days else None
        if elapsed_fraction and elapsed_fraction > 0:
            forecast = round(completed / elapsed_fraction, 1)
    if forecast == NOT_AVAILABLE:
        warnings.append("OTJ forecast hours could not be computed (missing/invalid programme dates).")

    variance = None
    if completed is not None and target is not None:
        variance = round(completed - target, 1)

    return {
        "completed_otj_hours": completed if completed is not None else NOT_AVAILABLE,
        "required_otj_hours_to_date": target if target is not None else NOT_AVAILABLE,
        "variance": variance if variance is not None else NOT_AVAILABLE,
        "forecast_hours": forecast,
        "minimum_required_hours": minimum if minimum is not None else NOT_AVAILABLE,
        "planned_hours": planned if planned is not None else NOT_AVAILABLE,
        "risk_status": status,
        "duplicate_or_weak_otj_warning": NOT_AVAILABLE,
    }
