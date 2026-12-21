"""Create, replace, delete and restore overlay activities.

Moved from manual_audit_api/match_ledger_views.py unchanged.
"""
import json
import uuid

from django.db import DatabaseError, connections, transaction
from django.http import HttpRequest, JsonResponse
from django.views.decorators.csrf import csrf_exempt
from manual_audit_api.common import CONN
from manual_audit_api.match_ledger.domain.overlay_values import _validate_overlay_activity
from manual_audit_api.match_ledger.infrastructure.overlay_store import (
    _ensure_activity_overlay_table,
    _overlay_learner,
)


@csrf_exempt
def activity_overrides(request: HttpRequest) -> JsonResponse:
    """List/create/update/soft-delete manual-audit activity overlays."""
    if request.method == "GET":
        raw_id = request.GET.get("aptem_id", "").strip()
        try:
            aptem_id = int(raw_id) if raw_id else None
        except ValueError:
            return JsonResponse({"error": "aptem_id must be an integer"}, status=400)
        try:
            with connections[CONN].cursor() as cur:
                _ensure_activity_overlay_table(cur)
                if aptem_id is None:
                    cur.execute('''select aptem_id, activity_id, operation, payload, source_payload, updated_by, updated_at, created_at from "Manual_audit".activity_overrides order by updated_at''')
                else:
                    cur.execute('''select aptem_id, activity_id, operation, payload, source_payload, updated_by, updated_at, created_at from "Manual_audit".activity_overrides where aptem_id = %s order by updated_at''', [aptem_id])
                rows = cur.fetchall()
        except (KeyError, DatabaseError) as error:
            return JsonResponse({"error": "Could not read activity overrides.", "details": str(error)}, status=503)
        return JsonResponse({"items": [
            {"aptem_id": row[0], "activity_id": row[1], "operation": row[2], "payload": row[3], "source_payload": row[4], "updated_by": row[5], "updated_at": row[6].isoformat() if row[6] else None, "created_at": row[7].isoformat() if row[7] else None}
            for row in rows
        ]})

    if request.method not in {"POST", "PUT", "PATCH", "DELETE"}:
        return JsonResponse({"error": "Method not allowed."}, status=405)
    try:
        body = json.loads(request.body or b"{}")
        aptem_id = int(body.get("aptem_id"))
    except (TypeError, ValueError):
        return JsonResponse({"error": "aptem_id must be an integer"}, status=400)
    try:
        learner = _overlay_learner(aptem_id)
    except (KeyError, DatabaseError) as error:
        return JsonResponse({"error": "Could not validate learner.", "details": str(error)}, status=503)
    if not learner:
        return JsonResponse({"error": "Learner is outside the manual-audit cohort."}, status=404)

    updated_by = str(body.get("updated_by") or "").strip()[:200] or None
    activity_id = str(body.get("activity_id") or "").strip()
    source_payload = None

    # POST with group_id: create the SAME activity once per member of that LMS
    # group (each learner tracks their own hours/completion, so per-learner
    # overlay rows are the shared-activity mechanism here).
    if request.method == "POST" and body.get("group_id") not in (None, ""):
        try:
            lms_group_id = int(body.get("group_id"))
        except (TypeError, ValueError):
            return JsonResponse({"error": "group_id must be an integer"}, status=400)
        try:
            with connections[CONN].cursor() as cur:
                cur.execute(
                    '''
                    select distinct l.aptem_id, l.learner_name
                    from "Manual_audit".group_learners gl
                    join "Manual_audit".learners l on l.learner_id = gl.learner_id
                    where gl.group_id = %s and l.aptem_id is not null
                    ''',
                    [lms_group_id],
                )
                members = {int(row[0]): row[1] for row in cur.fetchall()}
        except (KeyError, DatabaseError) as error:
            return JsonResponse({"error": "Could not load the LMS group's members.", "details": str(error)}, status=503)
        # The learner the row was created from always gets it, member or not.
        members.setdefault(aptem_id, learner["name"])
        try:
            per_member = []
            for member_id, member_name in sorted(members.items()):
                member_activity_id = f"audit:{uuid.uuid4()}"
                per_member.append((member_id, member_activity_id, _validate_overlay_activity(
                    body.get("activity"), aptem_id=member_id,
                    learner_name=member_name or f"Learner {member_id}",
                    activity_id=member_activity_id,
                )))
        except ValueError as error:
            return JsonResponse({"error": str(error)}, status=400)
        try:
            with transaction.atomic(using=CONN):
                with connections[CONN].cursor() as cur:
                    _ensure_activity_overlay_table(cur)
                    for member_id, member_activity_id, member_payload in per_member:
                        cur.execute(
                            '''
                            insert into "Manual_audit".activity_overrides (aptem_id, activity_id, operation, payload, source_payload, updated_by)
                            values (%s, %s, 'created', %s::jsonb, null, %s)
                            ''',
                            [member_id, member_activity_id, json.dumps(member_payload), updated_by],
                        )
                    cur.execute("select now()")
                    updated_at = cur.fetchone()[0]
        except (KeyError, DatabaseError) as error:
            return JsonResponse({"error": "Could not save the group's activities.", "details": str(error)}, status=503)
        own_id, own_payload = next(
            (member_activity_id, member_payload)
            for member_id, member_activity_id, member_payload in per_member
            if member_id == aptem_id
        )
        return JsonResponse({
            "ok": True, "aptem_id": aptem_id, "activity_id": own_id,
            "operation": "created", "payload": own_payload,
            "group_id": lms_group_id, "created_for": len(per_member),
            "updated_by": updated_by, "updated_at": updated_at.isoformat(),
        })

    try:
        if request.method == "POST":
            activity_id = f"audit:{uuid.uuid4()}"
            payload = _validate_overlay_activity(
                body.get("activity"), aptem_id=aptem_id,
                learner_name=learner["name"], activity_id=activity_id,
            )
            operation = "created"
        elif request.method == "PUT":
            if not activity_id:
                raise ValueError("activity_id is required")
            with connections[CONN].cursor() as cur:
                _ensure_activity_overlay_table(cur)
                cur.execute('''select source_payload from "Manual_audit".activity_overrides where aptem_id = %s and activity_id = %s and operation = 'replaced' ''', [aptem_id, activity_id])
                existing = cur.fetchone()
            raw_source = existing[0] if existing and existing[0] else body.get("snapshot")
            if not isinstance(raw_source, dict):
                raise ValueError("snapshot is required for a reversible date change")
            source_payload = _validate_overlay_activity(
                raw_source, aptem_id=aptem_id,
                learner_name=learner["name"], activity_id=activity_id,
                allow_any_category=True,
            )
            payload = _validate_overlay_activity(
                body.get("activity"), aptem_id=aptem_id,
                learner_name=learner["name"], activity_id=activity_id,
                allow_any_category=True,
            )
            payload["audit_replaced"] = True
            operation = "replaced"
        elif request.method == "PATCH":
            if not activity_id.startswith("audit:"):
                return JsonResponse({"error": "Only audit-created activities can be patched here."}, status=400)
            with connections[CONN].cursor() as cur:
                _ensure_activity_overlay_table(cur)
                cur.execute('''select payload from "Manual_audit".activity_overrides where aptem_id = %s and activity_id = %s and operation = 'created' ''', [aptem_id, activity_id])
                existing = cur.fetchone()
            if not existing:
                return JsonResponse({"error": "Audit activity was not found."}, status=404)
            merged = {**(existing[0] or {}), **(body.get("patch") or {})}
            payload = _validate_overlay_activity(
                merged, aptem_id=aptem_id,
                learner_name=learner["name"], activity_id=activity_id,
                allow_any_category=True,
            )
            operation = "created"
        else:
            if not activity_id:
                raise ValueError("activity_id is required")
            raw_snapshot = body.get("snapshot")
            with connections[CONN].cursor() as cur:
                _ensure_activity_overlay_table(cur)
                cur.execute('''select source_payload from "Manual_audit".activity_overrides where aptem_id = %s and activity_id = %s and operation = 'replaced' ''', [aptem_id, activity_id])
                existing = cur.fetchone()
            if existing and existing[0]:
                raw_snapshot = existing[0]
            if not isinstance(raw_snapshot, dict):
                raise ValueError("snapshot is required for a reversible deletion")
            payload = _validate_overlay_activity(
                raw_snapshot, aptem_id=aptem_id,
                learner_name=learner["name"], activity_id=activity_id,
                allow_any_category=True,
            )
            operation = "deleted"
    except ValueError as error:
        return JsonResponse({"error": str(error)}, status=400)

    try:
        with connections[CONN].cursor() as cur:
            _ensure_activity_overlay_table(cur)
            cur.execute(
                '''
                insert into "Manual_audit".activity_overrides (aptem_id, activity_id, operation, payload, source_payload, updated_by)
                values (%s, %s, %s, %s::jsonb, %s::jsonb, %s)
                on conflict (aptem_id, activity_id) do update set
                    operation = excluded.operation, payload = excluded.payload,
                    source_payload = excluded.source_payload,
                    updated_by = excluded.updated_by, updated_at = now()
                returning updated_at
                ''',
                [aptem_id, activity_id, operation, json.dumps(payload), json.dumps(source_payload) if source_payload else None, updated_by],
            )
            updated_at = cur.fetchone()[0]
    except (KeyError, DatabaseError) as error:
        return JsonResponse({"error": "Could not save activity override.", "details": str(error)}, status=503)
    return JsonResponse({
        "ok": True, "aptem_id": aptem_id, "activity_id": activity_id,
        "operation": operation, "payload": payload,
        "updated_by": updated_by, "updated_at": updated_at.isoformat(),
    })
