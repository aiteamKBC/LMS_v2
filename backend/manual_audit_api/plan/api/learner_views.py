"""Learner-first plan endpoint.

Moved from manual_audit_api/plan_views.py unchanged.
"""
from django.db import DatabaseError, connections, transaction
from django.http import HttpRequest, JsonResponse
from django.views.decorators.csrf import csrf_exempt
from learner_api.aptem_identity import CURRENT_APTEM_IDENTITY_CTE
from manual_audit_api.common import CONN
from manual_audit_api.plan.api.request_body import _actor, _body
from manual_audit_api.plan.domain.plan_inputs import _int_or_none
from manual_audit_api.plan.domain.plan_payloads import _learner_plan_payload
from manual_audit_api.plan.infrastructure.month_sync import _seed_months_from_learner_plan
from manual_audit_api.plan.infrastructure.plan_reads import _learner_rows
from manual_audit_api.plan_tables import ensure_plan_tables, log_plan_event


# --- learner-first plans -------------------------------------------------------
#
# The manual workspace pivoted to learner-first: the auditor adds ONE learner
# at a time (picked from Aptem) and gets that learner's own training-plan
# months (Aptem's labels and dates, untouched) with 4 weeks inside each to
# fill with activities. Under the hood a learner-plan is a plan_groups row
# with kind='individual' and a single member, so the whole engine (pickers,
# progress, suggestions, journal projection) works unchanged. Shared cohort
# filtering stays possible later because activities keep material_ref and the
# plan keeps the learner's Aptem programme/group linkage.

@csrf_exempt
def plan_learners(request: HttpRequest) -> JsonResponse:
    """GET: list learner-plans. POST: add one learner (from Aptem) manually."""
    if request.method == "GET":
        try:
            with connections[CONN].cursor() as cur:
                ensure_plan_tables(cur)
                cur.execute(
                    '''
                    select g.id, g.name, g.programme_name, g.aptem_group, g.status,
                           g.created_at, g.updated_at,
                           m.aptem_id, m.learner_name, m.learner_email,
                           coalesce(mo.month_count, 0), coalesce(a.activity_count, 0)
                    from "Manual_audit".plan_groups g
                    join "Manual_audit".plan_group_members m
                      on m.group_id = g.id and m.left_at is null
                    left join (
                        select group_id, count(*) as month_count
                        from "Manual_audit".plan_months group by group_id
                    ) mo on mo.group_id = g.id
                    left join (
                        select group_id, count(*) as activity_count
                        from "Manual_audit".plan_activities
                        where included group by group_id
                    ) a on a.group_id = g.id
                    where g.kind = 'individual' and g.status <> 'archived'
                    order by g.created_at desc
                    '''
                )
                rows = cur.fetchall()
        except (KeyError, DatabaseError) as error:
            return JsonResponse({"error": "Could not list learner plans.", "details": str(error)}, status=503)
        return JsonResponse({"items": [_learner_plan_payload(row) for row in rows]})

    if request.method != "POST":
        return JsonResponse({"error": "Method not allowed."}, status=405)
    body = _body(request)
    if body is None:
        return JsonResponse({"error": "Invalid JSON body."}, status=400)
    aptem_id = _int_or_none(body.get("aptem_id"))
    if aptem_id is None:
        return JsonResponse({"error": "aptem_id is required"}, status=400)
    actor = _actor(body)

    try:
        with transaction.atomic(using=CONN):
            with connections[CONN].cursor() as cur:
                ensure_plan_tables(cur)
                known = _learner_rows(cur, [aptem_id])
                if aptem_id not in known:
                    return JsonResponse(
                        {"error": "This learner is outside the manual-audit cohort."}, status=404,
                    )
                learner_name, learner_email = known[aptem_id]
                # One active plan per learner — reopen attempts return it.
                cur.execute(
                    '''
                    select g.id from "Manual_audit".plan_groups g
                    join "Manual_audit".plan_group_members m
                      on m.group_id = g.id and m.left_at is null
                    where g.kind = 'individual' and g.status <> 'archived'
                      and m.aptem_id = %s
                    ''',
                    [aptem_id],
                )
                existing = cur.fetchone()
                if existing:
                    return JsonResponse(
                        {"error": "This learner already has a plan.", "id": existing[0]},
                        status=409,
                    )
                # The learner's own Aptem linkage (programme + group), kept for
                # the shared cohort filtering that comes later.
                cur.execute(
                    f'''with {CURRENT_APTEM_IDENTITY_CTE}
                    select btrim(identity.programme_name), btrim(identity.group_name)
                    from current_aptem_identity identity where identity.aptem_id = %s
                    ''',
                    [aptem_id],
                )
                aptem_row = cur.fetchone()
                programme_name = (aptem_row[0] or None) if aptem_row else None
                aptem_group = (aptem_row[1] or None) if aptem_row else None
                cur.execute(
                    '''
                    insert into "Manual_audit".plan_groups
                        (name, kind, programme_name, aptem_group, status, created_by, updated_by)
                    values (%s, 'individual', %s, %s, 'active', %s, %s)
                    returning id, created_at, updated_at
                    ''',
                    [learner_name or f"Learner {aptem_id}", programme_name, aptem_group, actor, actor],
                )
                plan_id, created_at, updated_at = cur.fetchone()
                cur.execute(
                    '''
                    insert into "Manual_audit".plan_group_members
                        (group_id, aptem_id, learner_name, learner_email, added_by)
                    values (%s, %s, %s, %s, %s)
                    ''',
                    [plan_id, aptem_id, learner_name, learner_email, actor],
                )
                month_count = _seed_months_from_learner_plan(cur, plan_id, aptem_id)
                log_plan_event(cur, "group", plan_id, "created", new={
                    "kind": "individual", "aptem_id": aptem_id,
                    "programme_name": programme_name, "aptem_group": aptem_group,
                    "months_seeded": month_count,
                }, actor=actor)
    except (KeyError, DatabaseError) as error:
        return JsonResponse({"error": "Could not add the learner.", "details": str(error)}, status=503)
    return JsonResponse(_learner_plan_payload((
        plan_id, learner_name or f"Learner {aptem_id}", programme_name, aptem_group,
        "active", created_at, updated_at, aptem_id, learner_name, learner_email,
        month_count, 0,
    )), status=201)
