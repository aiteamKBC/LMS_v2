"""Plan activity endpoint.

Moved from manual_audit_api/plan_views.py unchanged.
"""
import datetime
import json
import uuid

from django.db import DatabaseError, connections, transaction
from django.http import HttpRequest, JsonResponse
from django.views.decorators.csrf import csrf_exempt
from manual_audit_api.common import CONN
from manual_audit_api.plan.api.request_body import _actor, _body
from manual_audit_api.plan.domain.plan_inputs import (
    _date_or_none,
    _hours,
    _int_or_none,
    _ksbs_or_none,
    _validate_activity_input,
)
from manual_audit_api.plan.infrastructure.plan_reads import (
    _active_member_ids,
    _group_calendar_months,
    _group_row,
    _signed_warnings,
)
from manual_audit_api.plan_tables import (
    PLAN_CATEGORIES,
    assignment_name_key,
    ensure_plan_tables,
    log_plan_event,
)


@csrf_exempt
def plan_activities(request: HttpRequest) -> JsonResponse:
    """POST: add activities. PATCH: edit one. DELETE: soft-exclude one."""
    body = _body(request)
    if body is None:
        return JsonResponse({"error": "Invalid JSON body."}, status=400)
    actor = _actor(body)

    if request.method == "POST":
        group_id = _int_or_none(body.get("group_id"))
        if not group_id:
            return JsonResponse({"error": "group_id is required"}, status=400)
        raw_items = body.get("activities")
        if raw_items is None:
            raw_items = [body]
        if not isinstance(raw_items, list) or not raw_items:
            return JsonResponse({"error": "activities must be a non-empty list"}, status=400)
        try:
            items = [_validate_activity_input(item) for item in raw_items]
        except ValueError as error:
            return JsonResponse({"error": str(error)}, status=400)

        assignment_refs = body.get("assignment_refs") or []
        try:
            with transaction.atomic(using=CONN):
                with connections[CONN].cursor() as cur:
                    ensure_plan_tables(cur)
                    if not _group_row(cur, group_id):
                        return JsonResponse({"error": "Plan group not found."}, status=404)
                    months = _group_calendar_months(cur, group_id, [item["month_index"] for item in items])
                    unknown = sorted({item["month_index"] for item in items} - set(months))
                    if unknown:
                        return JsonResponse(
                            {"error": "Add these months to the group schedule first.", "unknown_months": unknown},
                            status=400,
                        )
                    # Duplicate-material check (warning only; the UI decides).
                    # Covers both refs already in the plan AND repeats inside
                    # this same batch.
                    refs = [item["material_ref"] for item in items if item["material_ref"]]
                    seen_refs, intra_batch = set(), set()
                    for ref in refs:
                        if ref in seen_refs:
                            intra_batch.add(ref)
                        seen_refs.add(ref)
                    duplicates = set(intra_batch)
                    if refs:
                        cur.execute(
                            '''
                            select material_ref from "Manual_audit".plan_activities
                            where group_id = %s and included and material_ref = any(%s)
                            ''',
                            [group_id, refs],
                        )
                        duplicates.update(row[0] for row in cur.fetchall())
                    duplicates = sorted(duplicates)

                    created = []
                    for item in items:
                        cur.execute(
                            '''
                            insert into "Manual_audit".plan_activities
                                (group_id, month_index, week_slot, position, category, title,
                                 subtitle, material_ref, planned_hours, planned_date, ksbs,
                                 bundle_refs, created_by, updated_by)
                            values (
                                %s, %s, %s,
                                coalesce((
                                    select max(position) + 1 from "Manual_audit".plan_activities
                                    where group_id = %s and month_index = %s and week_slot = %s
                                ), 0),
                                %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
                            )
                            returning activity_key
                            ''',
                            [
                                group_id, item["month_index"], item["week_slot"],
                                group_id, item["month_index"], item["week_slot"],
                                item["category"], item["title"], item["subtitle"],
                                item["material_ref"],
                                item["planned_hours"],
                                item["planned_date"],
                                json.dumps(item["ksbs"]) if item["ksbs"] is not None else None,
                                json.dumps(item["bundle_refs"]) if item.get("bundle_refs") else None,
                                actor, actor,
                            ],
                        )
                        created.append(str(cur.fetchone()[0]))

                    # Snapshot per-learner assignment component ids (name-keyed refs).
                    for ref in assignment_refs:
                        if not isinstance(ref, dict):
                            continue
                        aptem_id = _int_or_none(ref.get("aptem_id"))
                        component_id = _int_or_none(ref.get("component_id"))
                        name_key = assignment_name_key(ref.get("component_name") or ref.get("name_key"))
                        if not aptem_id or not component_id or not name_key:
                            continue
                        cur.execute(
                            '''
                            insert into "Manual_audit".plan_assignment_refs
                                (group_id, name_key, aptem_id, component_id, component_name, assignment_month)
                            values (%s, %s, %s, %s, %s, %s)
                            on conflict (group_id, name_key, aptem_id) do update set
                                component_id = excluded.component_id,
                                component_name = excluded.component_name,
                                assignment_month = excluded.assignment_month
                            ''',
                            [
                                group_id, name_key, aptem_id, component_id,
                                str(ref.get("component_name") or "").strip()[:500] or None,
                                str(ref.get("assignment_month") or "").strip()[:10] or None,
                            ],
                        )

                    members = _active_member_ids(cur, group_id)
                    warnings = _signed_warnings(
                        cur, members, [months[item["month_index"]] for item in items],
                    )
                    log_plan_event(cur, "group", group_id, "activities_added", new={
                        "activity_keys": created,
                        "count": len(created),
                    }, actor=actor)
        except (KeyError, DatabaseError) as error:
            return JsonResponse({"error": "Could not add the activities.", "details": str(error)}, status=503)
        return JsonResponse(
            {"ok": True, "activity_keys": created, "duplicate_refs": duplicates, "signed_warnings": warnings},
            status=201,
        )

    if request.method not in {"PATCH", "DELETE"}:
        return JsonResponse({"error": "Method not allowed."}, status=405)

    raw_key = str(body.get("activity_key") or "").strip()
    try:
        activity_key = str(uuid.UUID(raw_key))
    except ValueError:
        return JsonResponse({"error": "activity_key must be a uuid"}, status=400)

    try:
        with transaction.atomic(using=CONN):
            with connections[CONN].cursor() as cur:
                ensure_plan_tables(cur)
                cur.execute(
                    '''
                    select group_id, month_index, week_slot, category, title, subtitle,
                           material_ref, planned_hours, planned_date, included, ksbs
                    from "Manual_audit".plan_activities where activity_key = %s
                    ''',
                    [activity_key],
                )
                existing = cur.fetchone()
                if not existing:
                    return JsonResponse({"error": "Plan activity not found."}, status=404)
                group_id = existing[0]
                members = _active_member_ids(cur, group_id)

                if request.method == "DELETE":
                    cur.execute(
                        '''
                        update "Manual_audit".plan_activities
                        set included = false, excluded_at = now(), updated_by = %s, updated_at = now()
                        where activity_key = %s
                        ''',
                        [actor, activity_key],
                    )
                    cur.execute(
                        'select count(*) from "Manual_audit".plan_learner_progress '
                        'where activity_key = %s and archived_at is null',
                        [activity_key],
                    )
                    progress_count = cur.fetchone()[0]
                    months = _group_calendar_months(cur, group_id, [existing[1]])
                    warnings = _signed_warnings(cur, members, list(months.values()))
                    log_plan_event(cur, "activity", activity_key, "excluded", old={
                        "title": existing[4], "month_index": existing[1],
                        "progress_rows_kept": progress_count,
                    }, actor=actor)
                    return JsonResponse({
                        "ok": True, "activity_key": activity_key, "included": False,
                        "progress_rows_kept": progress_count, "signed_warnings": warnings,
                    })

                patch = body.get("patch")
                if not isinstance(patch, dict) or not patch:
                    return JsonResponse({"error": "patch object is required"}, status=400)
                updates, params = [], []
                try:
                    if "title" in patch:
                        title = str(patch.get("title") or "").strip()
                        if not title or len(title) > 500:
                            raise ValueError("title must be 1..500 characters")
                        updates.append("title = %s")
                        params.append(title)
                    if "subtitle" in patch:
                        updates.append("subtitle = %s")
                        params.append(str(patch.get("subtitle") or "").strip()[:2000] or None)
                    if "category" in patch:
                        category = str(patch.get("category") or "").strip().lower()
                        if category not in PLAN_CATEGORIES:
                            raise ValueError(f"category must be one of: {', '.join(PLAN_CATEGORIES)}")
                        updates.append("category = %s")
                        params.append(category)
                    if "planned_hours" in patch:
                        updates.append("planned_hours = %s")
                        params.append(_hours(patch.get("planned_hours"), "planned_hours", default=0.0))
                    if "planned_date" in patch:
                        updates.append("planned_date = %s")
                        params.append(_date_or_none(patch.get("planned_date"), "planned_date"))
                    if "week_slot" in patch:
                        week_slot = _int_or_none(patch.get("week_slot"))
                        if not week_slot or week_slot < 1 or week_slot > 4:
                            raise ValueError("week_slot must be 1..4")
                        updates.append("week_slot = %s")
                        params.append(week_slot)
                    if "month_index" in patch:
                        month_index = _int_or_none(patch.get("month_index"))
                        if not month_index or month_index < 1 or month_index > 60:
                            raise ValueError("month_index must be 1..60")
                        if not _group_calendar_months(cur, group_id, [month_index]):
                            raise ValueError("month_index is not on the group schedule")
                        updates.append("month_index = %s")
                        params.append(month_index)
                    if "position" in patch:
                        position = _int_or_none(patch.get("position"))
                        if position is None or position < 0:
                            raise ValueError("position must be >= 0")
                        updates.append("position = %s")
                        params.append(position)
                    if "included" in patch:
                        included = bool(patch.get("included"))
                        updates.append("included = %s")
                        params.append(included)
                        updates.append("excluded_at = %s")
                        params.append(None if included else datetime.datetime.now(datetime.timezone.utc))
                    if "ksbs" in patch:
                        ksbs = _ksbs_or_none(patch.get("ksbs"))
                        updates.append("ksbs = %s")
                        params.append(json.dumps(ksbs) if ksbs is not None else None)
                    if "exempted" in patch:
                        exempted = [item for item in (_int_or_none(v) for v in patch.get("exempted") or []) if item]
                        cur.execute(
                            'delete from "Manual_audit".plan_activity_exemptions where activity_key = %s',
                            [activity_key],
                        )
                        for aptem_id in dict.fromkeys(exempted):
                            cur.execute(
                                '''
                                insert into "Manual_audit".plan_activity_exemptions
                                    (activity_key, aptem_id, exempted_by)
                                values (%s, %s, %s)
                                ''',
                                [activity_key, aptem_id, actor],
                            )
                except ValueError as error:
                    return JsonResponse({"error": str(error)}, status=400)

                if updates:
                    updates.append("updated_by = %s")
                    params.append(actor)
                    params.append(activity_key)
                    cur.execute(
                        f'update "Manual_audit".plan_activities set {", ".join(updates)}, updated_at = now() '
                        'where activity_key = %s',
                        params,
                    )
                month_indexes = [existing[1]]
                if "month_index" in patch and _int_or_none(patch.get("month_index")):
                    month_indexes.append(int(patch["month_index"]))
                months = _group_calendar_months(cur, group_id, month_indexes)
                warnings = _signed_warnings(cur, members, list(months.values()))
                log_plan_event(cur, "activity", activity_key, "updated", old={
                    "title": existing[4], "month_index": existing[1],
                }, new=patch, actor=actor)
    except (KeyError, DatabaseError) as error:
        return JsonResponse({"error": "Could not update the activity.", "details": str(error)}, status=503)
    return JsonResponse({"ok": True, "activity_key": activity_key, "signed_warnings": warnings})
