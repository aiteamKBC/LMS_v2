"""Plan group endpoints: list/create, detail, members, months and member suggestions.

Moved from manual_audit_api/plan_views.py unchanged.
"""
from django.db import DatabaseError, connections, transaction
from django.http import HttpRequest, JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET
from manual_audit_api.common import CONN
from manual_audit_api.plan.api.request_body import _actor, _body
from manual_audit_api.plan.domain.plan_inputs import (
    _add_months,
    _date_or_none,
    _int_or_none,
    _month_label,
    _month_or_none,
)
from manual_audit_api.plan.domain.plan_payloads import _group_payload
from manual_audit_api.plan.infrastructure.month_sync import (
    _seed_group_months_from_plans,
    _sync_member_months,
    _training_plan_months,
)
from manual_audit_api.plan.infrastructure.plan_reads import (
    _activities_payload,
    _aptem_group_learners,
    _group_row,
    _learner_rows,
    _lms_group_learners,
    _members_payload,
    _months_payload,
)
from manual_audit_api.plan_tables import ensure_plan_tables, log_plan_event


@csrf_exempt
def plan_groups(request: HttpRequest) -> JsonResponse:
    """GET: list groups (+counts). POST: create a group (cohort or individual)."""
    if request.method == "GET":
        try:
            with connections[CONN].cursor() as cur:
                ensure_plan_tables(cur)
                cur.execute(
                    '''
                    select g.id, g.name, g.kind, g.programme_id, g.programme_name,
                           g.status, g.start_month, g.created_by, g.created_at,
                           g.updated_by, g.updated_at, g.aptem_group,
                           coalesce(m.member_count, 0), coalesce(a.activity_count, 0)
                    from "Manual_audit".plan_groups g
                    left join (
                        select group_id, count(*) as member_count
                        from "Manual_audit".plan_group_members
                        where left_at is null group by group_id
                    ) m on m.group_id = g.id
                    left join (
                        select group_id, count(*) as activity_count
                        from "Manual_audit".plan_activities
                        where included group by group_id
                    ) a on a.group_id = g.id
                    order by g.status = 'archived', g.created_at desc
                    '''
                )
                rows = cur.fetchall()
        except (KeyError, DatabaseError) as error:
            return JsonResponse({"error": "Could not list plan groups.", "details": str(error)}, status=503)
        groups = []
        for row in rows:
            payload = _group_payload(row[:12])
            payload["member_count"] = row[12]
            payload["activity_count"] = row[13]
            groups.append(payload)
        return JsonResponse({"items": groups})

    if request.method != "POST":
        return JsonResponse({"error": "Method not allowed."}, status=405)
    body = _body(request)
    if body is None:
        return JsonResponse({"error": "Invalid JSON body."}, status=400)

    name = str(body.get("name") or "").strip()[:300]
    if not name:
        return JsonResponse({"error": "name is required"}, status=400)
    kind = str(body.get("kind") or "cohort").strip()
    if kind not in {"cohort", "individual"}:
        return JsonResponse({"error": "kind must be cohort or individual"}, status=400)
    programme_name = str(body.get("programme_name") or "").strip()[:300] or None
    programme_id = _int_or_none(body.get("programme_id"))
    try:
        start_month = _month_or_none(body.get("start_month"), "start_month")
    except ValueError as error:
        return JsonResponse({"error": str(error)}, status=400)
    months_count = _int_or_none(body.get("months_count")) or 0
    if months_count < 0 or months_count > 48:
        return JsonResponse({"error": "months_count must be between 0 and 48"}, status=400)
    members = body.get("members") or []
    if not isinstance(members, list):
        return JsonResponse({"error": "members must be a list of aptem ids"}, status=400)
    member_ids = []
    for item in members:
        parsed = _int_or_none(item)
        if parsed is None:
            return JsonResponse({"error": f"invalid member aptem_id: {item!r}"}, status=400)
        member_ids.append(parsed)
    lms_group_id = _int_or_none(body.get("lms_group_id"))
    aptem_group = str(body.get("aptem_group") or "").strip()[:300] or None
    if aptem_group and not programme_name:
        return JsonResponse({"error": "aptem_group requires programme_name"}, status=400)
    # Default when an Aptem/LMS group drives the creation: months come from
    # the members' Aptem training plans (per-learner dates included).
    months_from_plan = bool(
        body.get("months_from_training_plan", bool(lms_group_id or aptem_group))
    )
    actor = _actor(body)

    try:
        with transaction.atomic(using=CONN):
            with connections[CONN].cursor() as cur:
                ensure_plan_tables(cur)
                if aptem_group:
                    # Aptem is the source of truth: the group's learners come
                    # from Aptem's own (Program Name, Group) assignment.
                    member_ids.extend(
                        row[0] for row in _aptem_group_learners(cur, programme_name, aptem_group)
                    )
                if lms_group_id:
                    member_ids.extend(
                        row[0] for row in _lms_group_learners(cur, lms_group_id, programme_name)
                    )
                member_ids = list(dict.fromkeys(member_ids))
                known = _learner_rows(cur, member_ids)
                missing = [item for item in member_ids if item not in known]
                if missing:
                    return JsonResponse(
                        {"error": "Some learners are outside the manual-audit cohort.", "missing": missing},
                        status=404,
                    )
                cur.execute(
                    '''
                    insert into "Manual_audit".plan_groups
                        (name, kind, programme_id, programme_name, aptem_group,
                         status, start_month, created_by, updated_by)
                    values (%s, %s, %s, %s, %s, 'draft', %s, %s, %s)
                    returning id, name, kind, programme_id, programme_name, status, start_month,
                              created_by, created_at, updated_by, updated_at, aptem_group
                    ''',
                    [name, kind, programme_id, programme_name, aptem_group, start_month, actor, actor],
                )
                row = cur.fetchone()
                group_id = row[0]
                if start_month and months_count:
                    for index in range(months_count):
                        month = _add_months(start_month, index)
                        cur.execute(
                            '''
                            insert into "Manual_audit".plan_months
                                (group_id, month_index, calendar_month, label)
                            values (%s, %s, %s, %s)
                            on conflict (group_id, month_index) do nothing
                            ''',
                            [group_id, index + 1, month, _month_label(month)],
                        )
                for aptem_id in member_ids:
                    learner_name, learner_email = known[aptem_id]
                    cur.execute(
                        '''
                        insert into "Manual_audit".plan_group_members
                            (group_id, aptem_id, learner_name, learner_email, added_by)
                        values (%s, %s, %s, %s, %s)
                        ''',
                        [group_id, aptem_id, learner_name, learner_email, actor],
                    )
                members_synced = 0
                if months_from_plan and member_ids:
                    # Group months = the majority training plan; each learner
                    # whose own plan differs keeps THEIR dates via
                    # plan_member_months (the projection prefers them).
                    plans = _training_plan_months(cur, member_ids)
                    _seed_group_months_from_plans(cur, group_id, plans)
                    members_synced = _sync_member_months(cur, group_id, member_ids)
                log_plan_event(cur, "group", group_id, "created", new={
                    "name": name, "kind": kind, "programme_name": programme_name,
                    "start_month": start_month, "months_count": months_count,
                    "lms_group_id": lms_group_id, "aptem_group": aptem_group,
                    "months_from_plan": months_from_plan,
                    "members": member_ids, "member_month_overrides": members_synced,
                }, actor=actor)
                payload = _group_payload(row)
                payload["months"] = _months_payload(cur, group_id)
                payload["members"] = _members_payload(cur, group_id)
                payload["activities"] = []
    except (KeyError, DatabaseError) as error:
        return JsonResponse({"error": "Could not create the plan group.", "details": str(error)}, status=503)
    return JsonResponse(payload, status=201)


@csrf_exempt
def plan_group_detail(request: HttpRequest, group_id: int) -> JsonResponse:
    """GET: the full group (months, members, activities). PATCH: rename/status."""
    if request.method == "GET":
        try:
            with connections[CONN].cursor() as cur:
                ensure_plan_tables(cur)
                row = _group_row(cur, group_id)
                if not row:
                    return JsonResponse({"error": "Plan group not found."}, status=404)
                payload = _group_payload(row)
                payload["months"] = _months_payload(cur, group_id)
                payload["members"] = _members_payload(cur, group_id)
                payload["activities"] = _activities_payload(cur, group_id)
        except (KeyError, DatabaseError) as error:
            return JsonResponse({"error": "Could not load the plan group.", "details": str(error)}, status=503)
        return JsonResponse(payload)

    if request.method not in {"PATCH", "DELETE"}:
        return JsonResponse({"error": "Method not allowed."}, status=405)
    body = _body(request) or {}
    actor = _actor(body)

    try:
      with transaction.atomic(using=CONN):
        with connections[CONN].cursor() as cur:
            ensure_plan_tables(cur)
            row = _group_row(cur, group_id)
            if not row:
                return JsonResponse({"error": "Plan group not found."}, status=404)

            if request.method == "DELETE":
                cur.execute(
                    'update "Manual_audit".plan_groups set status = %s, updated_by = %s, updated_at = now() where id = %s',
                    ["archived", actor, group_id],
                )
                log_plan_event(cur, "group", group_id, "archived", actor=actor)
                return JsonResponse({"ok": True, "id": group_id, "status": "archived"})

            updates, params = [], []
            name = body.get("name")
            if name is not None:
                name = str(name).strip()[:300]
                if not name:
                    return JsonResponse({"error": "name cannot be empty"}, status=400)
                updates.append("name = %s")
                params.append(name)
            status = body.get("status")
            if status is not None:
                if status not in {"draft", "active", "archived"}:
                    return JsonResponse({"error": "status must be draft, active, or archived"}, status=400)
                updates.append("status = %s")
                params.append(status)
            programme_name = body.get("programme_name")
            if programme_name is not None:
                updates.append("programme_name = %s")
                params.append(str(programme_name).strip()[:300] or None)
            if not updates:
                return JsonResponse({"error": "Nothing to update."}, status=400)
            updates.append("updated_by = %s")
            params.append(actor)
            params.append(group_id)
            cur.execute(
                f'update "Manual_audit".plan_groups set {", ".join(updates)}, updated_at = now() where id = %s',
                params,
            )
            log_plan_event(cur, "group", group_id, "updated", new=body, actor=actor)
            refreshed = _group_row(cur, group_id)
    except (KeyError, DatabaseError) as error:
        return JsonResponse({"error": "Could not update the plan group.", "details": str(error)}, status=503)
    return JsonResponse(_group_payload(refreshed))


@csrf_exempt
def plan_group_members(request: HttpRequest, group_id: int) -> JsonResponse:
    """POST {add:[aptem_id], remove:[aptem_id]} — membership with history."""
    if request.method != "POST":
        return JsonResponse({"error": "Method not allowed."}, status=405)
    body = _body(request)
    if body is None:
        return JsonResponse({"error": "Invalid JSON body."}, status=400)
    add = [item for item in (_int_or_none(v) for v in body.get("add") or []) if item]
    remove = [item for item in (_int_or_none(v) for v in body.get("remove") or []) if item]
    if not add and not remove:
        return JsonResponse({"error": "Provide add and/or remove lists."}, status=400)
    actor = _actor(body)

    try:
        with transaction.atomic(using=CONN):
            with connections[CONN].cursor() as cur:
                ensure_plan_tables(cur)
                if not _group_row(cur, group_id):
                    return JsonResponse({"error": "Plan group not found."}, status=404)
                known = _learner_rows(cur, add)
                missing = [item for item in add if item not in known]
                if missing:
                    return JsonResponse(
                        {"error": "Some learners are outside the manual-audit cohort.", "missing": missing},
                        status=404,
                    )
                added, skipped = [], []
                for aptem_id in dict.fromkeys(add):
                    learner_name, learner_email = known[aptem_id]
                    cur.execute(
                        '''
                        insert into "Manual_audit".plan_group_members
                            (group_id, aptem_id, learner_name, learner_email, added_by)
                        select %s, %s, %s, %s, %s
                        where not exists (
                            select 1 from "Manual_audit".plan_group_members
                            where group_id = %s and aptem_id = %s and left_at is null
                        )
                        returning id
                        ''',
                        [group_id, aptem_id, learner_name, learner_email, actor, group_id, aptem_id],
                    )
                    (added if cur.fetchone() else skipped).append(aptem_id)
                # Late joiners keep their OWN training-plan dates too.
                if added:
                    _sync_member_months(cur, group_id, added)
                removed = []
                for aptem_id in dict.fromkeys(remove):
                    cur.execute(
                        '''
                        update "Manual_audit".plan_group_members set left_at = now()
                        where group_id = %s and aptem_id = %s and left_at is null
                        returning id
                        ''',
                        [group_id, aptem_id],
                    )
                    if cur.fetchone():
                        removed.append(aptem_id)
                log_plan_event(cur, "group", group_id, "membership", new={
                    "added": added, "removed": removed, "already_member": skipped,
                }, actor=actor)
                members = _members_payload(cur, group_id)
    except (KeyError, DatabaseError) as error:
        return JsonResponse({"error": "Could not update the members.", "details": str(error)}, status=503)
    return JsonResponse({"ok": True, "added": added, "removed": removed, "already_member": skipped, "members": members})


@csrf_exempt
def plan_group_months(request: HttpRequest, group_id: int) -> JsonResponse:
    """PUT {months:[{month_index, calendar_month, label?, anchor_date?}]}."""
    if request.method != "PUT":
        return JsonResponse({"error": "Method not allowed."}, status=405)
    body = _body(request)
    if body is None or not isinstance(body.get("months"), list):
        return JsonResponse({"error": "months list is required"}, status=400)
    actor = _actor(body)

    parsed = []
    try:
        for item in body["months"]:
            if not isinstance(item, dict):
                raise ValueError("each month must be an object")
            index = _int_or_none(item.get("month_index"))
            if not index or index < 1 or index > 60:
                raise ValueError("month_index must be 1..60")
            month = _month_or_none(item.get("calendar_month"), "calendar_month")
            if not month:
                raise ValueError("calendar_month is required")
            parsed.append({
                "month_index": index,
                "calendar_month": month,
                "label": str(item.get("label") or "").strip()[:200] or _month_label(month),
                "anchor_date": _date_or_none(item.get("anchor_date"), "anchor_date"),
            })
    except ValueError as error:
        return JsonResponse({"error": str(error)}, status=400)
    if len({item["month_index"] for item in parsed}) != len(parsed):
        return JsonResponse({"error": "month_index values must be unique"}, status=400)

    try:
        with transaction.atomic(using=CONN):
            with connections[CONN].cursor() as cur:
                ensure_plan_tables(cur)
                if not _group_row(cur, group_id):
                    return JsonResponse({"error": "Plan group not found."}, status=404)
                keep = [item["month_index"] for item in parsed]
                # Months referenced by activities cannot be dropped silently.
                cur.execute(
                    '''
                    select distinct month_index from "Manual_audit".plan_activities
                    where group_id = %s and not (month_index = any(%s))
                    ''',
                    [group_id, keep or [0]],
                )
                orphaned = [row[0] for row in cur.fetchall()]
                if orphaned:
                    return JsonResponse(
                        {"error": "Months with activities cannot be removed.", "months_with_activities": orphaned},
                        status=400,
                    )
                cur.execute(
                    'delete from "Manual_audit".plan_months where group_id = %s and not (month_index = any(%s))',
                    [group_id, keep or [0]],
                )
                for item in parsed:
                    cur.execute(
                        '''
                        insert into "Manual_audit".plan_months
                            (group_id, month_index, calendar_month, label, anchor_date)
                        values (%s, %s, %s, %s, %s)
                        on conflict (group_id, month_index) do update set
                            calendar_month = excluded.calendar_month,
                            label = excluded.label,
                            anchor_date = excluded.anchor_date
                        ''',
                        [group_id, item["month_index"], item["calendar_month"], item["label"], item["anchor_date"]],
                    )
                log_plan_event(cur, "group", group_id, "months_updated", new={"months": parsed}, actor=actor)
                months = _months_payload(cur, group_id)
    except (KeyError, DatabaseError) as error:
        return JsonResponse({"error": "Could not update the months.", "details": str(error)}, status=503)
    return JsonResponse({"ok": True, "months": months})


@require_GET
def plan_suggest_members(request: HttpRequest, group_id: int) -> JsonResponse:
    """Cohort learners for the member-selection step, flagged by membership."""
    try:
        with connections[CONN].cursor() as cur:
            ensure_plan_tables(cur)
            if not _group_row(cur, group_id):
                return JsonResponse({"error": "Plan group not found."}, status=404)
            cur.execute(
                '''
                select l.aptem_id, l.learner_name, l.learner_email, l.programme_name,
                       l.programme_status, l.learner_id,
                       exists (
                           select 1 from "Manual_audit".plan_group_members pm
                           where pm.aptem_id = l.aptem_id and pm.left_at is null and pm.group_id = %s
                       ) as in_this_group,
                       exists (
                           select 1 from "Manual_audit".plan_group_members pm
                           join "Manual_audit".plan_groups pg on pg.id = pm.group_id
                           where pm.aptem_id = l.aptem_id and pm.left_at is null
                             and pm.group_id <> %s and pg.kind = 'cohort' and pg.status <> 'archived'
                       ) as in_other_group
                from "Manual_audit".learners l
                where l.aptem_id is not null
                order by lower(coalesce(l.learner_name, '')), l.aptem_id
                ''',
                [group_id, group_id],
            )
            rows = cur.fetchall()
    except (KeyError, DatabaseError) as error:
        return JsonResponse({"error": "Could not load learners.", "details": str(error)}, status=503)
    return JsonResponse({
        "items": [
            {
                "aptem_id": row[0],
                "name": row[1],
                "email": row[2],
                "programme": row[3],
                "status": row[4] or "Unknown",
                # NULL learner_id => no LMS linkage => suggestions impossible.
                "lms_linked": row[5] is not None,
                "in_this_group": bool(row[6]),
                "in_other_group": bool(row[7]),
            }
            for row in rows
        ]
    })
