"""Fold the plan into ledger responses without double counting: drop the mirror rows a plan
row supersedes, and add a learner's plan aggregates to their cohort months.
"""

from manual_audit_api.plan_overlay.domain.plan_values import _month_label
from manual_audit_api.plan_tables import assignment_name_key


def suppress_claimed_mirror_rows(items, claims):
    """Drop mirror rows a plan row supersedes (LMS materials + sessions).

    Returns ``(kept, dropped_ids)``. The dropped ids travel to the frontend so
    the client-side overlay merge can skip overlays keyed to superseded mirror
    rows instead of resurrecting them next to the plan row.
    """
    if not claims["lms_ids"] and not claims["sessions"]:
        return items, []
    kept, dropped = [], []
    for item in items:
        if item.get("source") != "Manual_audit" or str(item.get("activity_id", "")).startswith("plan:"):
            kept.append(item)
            continue
        ref = str(item.get("activity_id") or "")
        if ref.startswith("la:"):
            if item.get("source_activity_id") in claims["lms_ids"]:
                dropped.append(ref)
                continue
        elif ref.startswith("att:"):
            slug = assignment_name_key(item.get("group_name") or "")
            if (slug, item.get("date") or "") in claims["sessions"]:
                dropped.append(ref)
                continue
        kept.append(item)
    return kept, dropped


def merge_learner_months(learner, overlay_entry):
    """Fold one learner's plan aggregates into their cohort payload in place."""
    if not overlay_entry:
        return
    months = {item["month"]: item for item in learner.get("months", [])}
    # Subtract mirror attendance hours for claimed sessions first.
    for month, hours in overlay_entry["claimed"].items():
        bucket = months.get(month)
        if bucket and hours:
            bucket["actual"] = round(max(0.0, float(bucket.get("actual", 0)) - hours), 2)
            bucket["att_actual"] = round(max(0.0, float(bucket.get("att_actual", 0)) - hours), 2)
    for month, plan_bucket in overlay_entry["months"].items():
        bucket = months.get(month)
        if bucket is None:
            bucket = {
                "month": month, "label": _month_label(month), "planned": 0,
                "actual": 0, "not_accepted": 0, "att_actual": 0, "asg_actual": 0,
                "media_actual": 0, "bundle_actual": 0, "unallocated_actual": 0,
            }
            months[month] = bucket
        for key in ("planned", "actual", "not_accepted", "att_actual",
                    "asg_actual", "media_actual", "bundle_actual"):
            bucket[key] = round(float(bucket.get(key, 0)) + plan_bucket[key], 2)
        # Marks the month as plan-backed so the frontend keeps it visible in
        # month pickers even when it is post-cutoff and planned-only.
        bucket["plan"] = True
    learner["months"] = sorted(months.values(), key=lambda item: item["month"])
    # Counter = plan rows added minus mirror rows the plan superseded, so the
    # search table's Activities column matches the deduped feed exactly.
    learner["activity_count"] = max(
        0,
        int(learner.get("activity_count", 0))
        + overlay_entry["activity_count"]
        - int(overlay_entry.get("claimed_rows", 0)),
    )
    # A learner with a plan always has meaningful planned/actual month buckets.
    if overlay_entry["months"]:
        learner["has_manual_plan"] = True
