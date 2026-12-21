"""The group's Aptem training plan endpoint.

Moved from manual_audit_api/plan_views.py unchanged.
"""
from django.db import DatabaseError, connections
from django.http import HttpRequest, JsonResponse
from django.views.decorators.http import require_GET
from manual_audit_api.common import CONN
from manual_audit_api.plan.domain.plan_inputs import _MONTH_RE, _tp_status_bucket
from manual_audit_api.plan.infrastructure.plan_reads import _group_row
from manual_audit_api.plan_tables import assignment_name_key, ensure_plan_tables


@require_GET
def plan_group_training_plan(request: HttpRequest, group_id: int) -> JsonResponse:
    """The group's Aptem training plan — the general (majority) plan backbone
    with every member's own module status and month date beside it.

    Group months were seeded from the same majority signature, so
    ``month_index`` here lines up with the Plan tab's month pills. Learners
    share the plan structure with shifted dates, so each member's module is
    matched by name within the same month index first, then anywhere in
    their plan (their months can lag the majority).
    """
    try:
        with connections[CONN].cursor() as cur:
            ensure_plan_tables(cur)
            if not _group_row(cur, group_id):
                return JsonResponse({"error": "Plan group not found."}, status=404)
            cur.execute(
                '''
                select gm.aptem_id, coalesce(l.learner_name, gm.learner_name),
                       lm.aptem_training_plan
                from "Manual_audit".plan_group_members gm
                left join "Manual_audit".learners l on l.aptem_id = gm.aptem_id
                left join "Audit".learner_match lm on lm.aptem_id = gm.aptem_id
                where gm.group_id = %s and gm.left_at is null
                order by 2
                ''',
                [group_id],
            )
            member_rows = cur.fetchall()
    except (KeyError, DatabaseError) as error:
        return JsonResponse(
            {"error": "Could not load the group's training plan.", "details": str(error)},
            status=503,
        )

    from manual_audit_api.match_ledger.domain.value_parsing import _training_plan_from_audit

    members_total = len(member_rows)
    plans = {}
    names = {}
    no_plan = []
    for aptem_id, name, raw_plan in member_rows:
        names[aptem_id] = name
        plan = _training_plan_from_audit(raw_plan) if raw_plan else None
        if plan and plan["months"]:
            plans[aptem_id] = plan["months"]
        else:
            no_plan.append({"aptem_id": aptem_id, "name": name})

    if not plans:
        return JsonResponse({
            "group_id": group_id, "members_total": members_total,
            "members_with_plan": 0, "majority_count": 0,
            "members_without_plan": no_plan, "months": [],
        })

    # The general plan = the most common month signature among members. Ties
    # break on the signature itself so the pick is deterministic across
    # requests (dict iteration order would otherwise decide).
    signatures = {}
    for aptem_id, months in plans.items():
        signature = tuple(str(month.get("date") or "")[:7] for month in months)
        bucket = signatures.setdefault(signature, {"count": 0, "months": months, "signature": signature})
        bucket["count"] += 1
    top = max(signatures.values(), key=lambda item: (item["count"], item["signature"]))
    backbone = top["months"]

    def _month_num(calendar):
        try:
            year, month = calendar.split("-")
            return int(year) * 12 + int(month)
        except (AttributeError, ValueError):
            return None

    # Precompute each member's module lookup once (backbone x members x
    # modules would otherwise re-normalise names inside three nested loops):
    # per month position name_key -> [instances in order] (module names DO
    # repeat within one month), plus every occurrence anywhere for the
    # cross-month fallback (shifted starts push modules across months).
    member_maps = {}
    for aptem_id, own_months in plans.items():
        by_month = []
        anywhere = {}
        for own_month in own_months:
            local = {}
            own_cal = str(own_month.get("date") or "")[:7]
            for module in own_month.get("modules", []):
                key = assignment_name_key(module.get("name"))
                local.setdefault(key, []).append(module)
                anywhere.setdefault(key, []).append((_month_num(own_cal), own_month, module))
            by_month.append((own_month, local))
        member_maps[aptem_id] = (by_month, anywhere)

    # Month numbering matches the seeders: months without a real YYYY-MM date
    # (the trailing EPA/end-of-programme rows) are skipped, so month_index
    # here lines up with the plan_months pills. Member matching still uses the
    # raw backbone position, which aligns with the members' raw plans.
    numbered = []
    seen_index = 0
    for month_pos, month in enumerate(backbone):
        if _MONTH_RE.match(str(month.get("date") or "")[:7]):
            seen_index += 1
            numbered.append((seen_index, month_pos, month))

    months_payload = []
    for month_index, month_pos, month in numbered:
        modules_payload = []
        backbone_num = _month_num(str(month.get("date") or "")[:7])
        ordinals = {}
        for module in month.get("modules", []):
            name_key = assignment_name_key(module.get("name"))
            ordinal = ordinals.get(name_key, 0)
            ordinals[name_key] = ordinal + 1
            counts = {"completed": 0, "in_progress": 0, "not_started": 0, "other": 0, "missing": 0}
            learners = []
            for aptem_id in plans:
                by_month, anywhere = member_maps[aptem_id]
                own_month, own = None, None
                # Same month, same occurrence ordinal (repeated names map
                # 1st -> 1st, 2nd -> 2nd instead of collapsing onto the first).
                if month_pos < len(by_month):
                    instances = by_month[month_pos][1].get(name_key) or []
                    if ordinal < len(instances):
                        own_month, own = by_month[month_pos][0], instances[ordinal]
                if own is None:
                    # Fallback: the occurrence closest in calendar time to the
                    # backbone month — recurring modules (progress reviews,
                    # monthly job activities) must not all map to the first.
                    occurrences = anywhere.get(name_key) or []
                    if occurrences:
                        _, own_month, own = min(
                            occurrences,
                            key=lambda occ: abs(occ[0] - backbone_num)
                            if occ[0] is not None and backbone_num is not None else 10 ** 9,
                        )
                if own is None:
                    counts["missing"] += 1
                    learners.append({
                        "aptem_id": aptem_id, "name": names.get(aptem_id),
                        "status": "Not on plan", "bucket": "missing", "date": None,
                    })
                    continue
                bucket = _tp_status_bucket(own.get("status"))
                counts[bucket] += 1
                learners.append({
                    "aptem_id": aptem_id, "name": names.get(aptem_id),
                    "status": own.get("status") or "Unknown", "bucket": bucket,
                    "date": str(own_month.get("date") or "")[:10] or None,
                })
            modules_payload.append({
                "name": module.get("name"),
                "type": module.get("type"),
                "counts": counts,
                "learners": learners,
            })
        months_payload.append({
            "month_index": month_index,
            "label": month.get("month"),
            "date": str(month.get("date") or "")[:10] or None,
            "modules": modules_payload,
        })

    return JsonResponse({
        "group_id": group_id,
        "members_total": members_total,
        "members_with_plan": len(plans),
        "majority_count": top["count"],
        "members_without_plan": no_plan,
        "months": months_payload,
    })
