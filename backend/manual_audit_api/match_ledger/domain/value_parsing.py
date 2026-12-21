"""Dates, learner ids and training-plan rows parsed from the audit copy; no I/O.

Moved from manual_audit_api/match_ledger_views.py unchanged.
"""
import json
import re


def _iso_date(value):
    """Pull a ``YYYY-MM-DD`` string out of the many timestamp formats used in
    the JSON. Returns None when nothing date-like is present."""
    if not value:
        return None
    match = re.search(r"(\d{4})-(\d{2})-(\d{2})", str(value))
    return match.group(0) if match else None


def _training_plan_from_audit(raw_plan):
    """Normalise the deployed ``Audit.learner_match.aptem_training_plan``."""
    import copy as _copy

    if isinstance(raw_plan, str):
        try:
            raw_plan = json.loads(raw_plan)
        except ValueError:
            raw_plan = []
    if not isinstance(raw_plan, list):
        raw_plan = []

    source_plan = _copy.deepcopy(raw_plan)
    months = []
    total = 0
    completed = 0
    for month in raw_plan:
        if not isinstance(month, dict):
            continue
        modules = []
        for item in month.get("modules") or []:
            if not isinstance(item, dict):
                continue
            component = item.get("components") if isinstance(item.get("components"), dict) else {}
            status = component.get("status") or "Unknown"
            total += 1
            if str(status).strip().lower() == "completed":
                completed += 1
            modules.append({
                "name": item.get("module") or "Untitled module",
                "type": component.get("type") or "",
                "status": status,
                "components": _copy.deepcopy(component),
                "raw": _copy.deepcopy(item),
            })
        months.append({
            "month": month.get("month") or "",
            "date": _iso_date(month.get("date")),
            "modules": modules,
            "raw": _copy.deepcopy(month),
        })

    return {
        "total_modules": total,
        "completed_modules": completed,
        "months": months,
        "raw": source_plan,
    }


def _learner_id(name):
    """Stable slug used as the learner filter key (id == lowercased name)."""
    return (name or "").strip().lower()
