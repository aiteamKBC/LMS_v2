"""Learner progress endpoints and the members-by-activities matrix.

Moved from manual_audit_api/plan_views.py unchanged.
"""
import uuid

from django.db import DatabaseError, connections, transaction
from django.http import HttpRequest, JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET
from manual_audit_api.common import CONN, normalize_lms_category
from manual_audit_api.plan.api.request_body import _actor, _body
from manual_audit_api.plan.domain.plan_inputs import _int_or_none, _validate_progress_patch
from manual_audit_api.plan.infrastructure.plan_reads import (
    _SLUG_SQL,
    _active_membership_set,
    _activity_group_and_month,
    _group_row,
    _signed_warnings,
)
from manual_audit_api.plan.infrastructure.progress_store import _upsert_progress
from manual_audit_api.plan_tables import ensure_plan_tables, log_plan_event


@csrf_exempt
def plan_progress(request: HttpRequest) -> JsonResponse:
    """POST: upsert one learner's progress cell. DELETE: clear it (back to suggested)."""
    body = _body(request)
    if body is None:
        return JsonResponse({"error": "Invalid JSON body."}, status=400)
    actor = _actor(body)
    aptem_id = _int_or_none(body.get("aptem_id"))
    raw_key = str(body.get("activity_key") or "").strip()
    if not aptem_id:
        return JsonResponse({"error": "aptem_id is required"}, status=400)
    try:
        activity_key = str(uuid.UUID(raw_key))
    except ValueError:
        return JsonResponse({"error": "activity_key must be a uuid"}, status=400)

    try:
        with connections[CONN].cursor() as cur:
            ensure_plan_tables(cur)
            located = _activity_group_and_month(cur, activity_key)
            if not located:
                return JsonResponse({"error": "Plan activity not found."}, status=404)
            group_id, calendar_month = located

            if request.method == "DELETE":
                cur.execute(
                    'delete from "Manual_audit".plan_learner_progress where aptem_id = %s and activity_key = %s',
                    [aptem_id, activity_key],
                )
                return JsonResponse({"ok": True, "cleared": True})

            if request.method != "POST":
                return JsonResponse({"error": "Method not allowed."}, status=405)
            if aptem_id not in _active_membership_set(cur, group_id, [aptem_id]):
                return JsonResponse(
                    {"error": "Learner is not an active member of this plan group."},
                    status=404,
                )
            try:
                patch = _validate_progress_patch(body.get("patch") or {})
            except ValueError as error:
                return JsonResponse({"error": str(error)}, status=400)
            _upsert_progress(cur, aptem_id, activity_key, group_id, patch, actor)
            warnings = _signed_warnings(cur, [aptem_id], [calendar_month])
    except (KeyError, DatabaseError) as error:
        return JsonResponse({"error": "Could not save the progress.", "details": str(error)}, status=503)
    return JsonResponse({"ok": True, "signed_warnings": warnings})


@csrf_exempt
def plan_progress_bulk(request: HttpRequest) -> JsonResponse:
    """POST {activity_key, patch, aptem_ids:[...]} — one column-wide bulk write."""
    if request.method != "POST":
        return JsonResponse({"error": "Method not allowed."}, status=405)
    body = _body(request)
    if body is None:
        return JsonResponse({"error": "Invalid JSON body."}, status=400)
    actor = _actor(body)
    raw_key = str(body.get("activity_key") or "").strip()
    try:
        activity_key = str(uuid.UUID(raw_key))
    except ValueError:
        return JsonResponse({"error": "activity_key must be a uuid"}, status=400)
    aptem_ids = [item for item in (_int_or_none(v) for v in body.get("aptem_ids") or []) if item]
    if not aptem_ids:
        return JsonResponse({"error": "aptem_ids list is required"}, status=400)
    try:
        patch = _validate_progress_patch(body.get("patch") or {})
    except ValueError as error:
        return JsonResponse({"error": str(error)}, status=400)

    try:
        with transaction.atomic(using=CONN):
            with connections[CONN].cursor() as cur:
                ensure_plan_tables(cur)
                located = _activity_group_and_month(cur, activity_key)
                if not located:
                    return JsonResponse({"error": "Plan activity not found."}, status=404)
                group_id, calendar_month = located
                members = _active_membership_set(cur, group_id, aptem_ids)
                skipped = sorted(set(aptem_ids) - members)
                for aptem_id in dict.fromkeys(aptem_ids):
                    if aptem_id in members:
                        _upsert_progress(cur, aptem_id, activity_key, group_id, patch, actor)
                warnings = _signed_warnings(cur, sorted(members), [calendar_month])
                log_plan_event(cur, "activity", activity_key, "progress_bulk", new={
                    "aptem_ids": sorted(members), "skipped_non_members": skipped,
                    "patch": {k: str(v) for k, v in patch.items()},
                }, actor=actor)
    except (KeyError, DatabaseError) as error:
        return JsonResponse({"error": "Could not save the bulk progress.", "details": str(error)}, status=503)
    return JsonResponse({
        "ok": True, "updated": len(members),
        "skipped_non_members": skipped, "signed_warnings": warnings,
    })


@require_GET
def plan_matrix(request: HttpRequest, group_id: int) -> JsonResponse:
    """One month's matrix: members x activities, confirmed progress
    LEFT-JOINed with read-time suggestions from the mirror (never persisted,
    so a re-sync can never leave stale suggestion rows behind)."""
    month_index = _int_or_none(request.GET.get("month_index"))
    if not month_index:
        return JsonResponse({"error": "month_index is required"}, status=400)

    try:
        with connections[CONN].cursor() as cur:
            ensure_plan_tables(cur)
            if not _group_row(cur, group_id):
                return JsonResponse({"error": "Plan group not found."}, status=404)

            cur.execute(
                '''
                select a.activity_key, a.week_slot, a.position, a.category, a.title,
                       a.material_ref, a.planned_hours, a.planned_date, a.ksbs,
                       coalesce(x.exempted, '{}')
                from "Manual_audit".plan_activities a
                left join (
                    select activity_key, array_agg(aptem_id) as exempted
                    from "Manual_audit".plan_activity_exemptions group by activity_key
                ) x on x.activity_key = a.activity_key
                where a.group_id = %s and a.month_index = %s and a.included
                order by a.week_slot, a.position, a.created_at
                ''',
                [group_id, month_index],
            )
            activity_rows = cur.fetchall()
            activities = [
                {
                    "activity_key": str(row[0]),
                    "week_slot": row[1],
                    "position": row[2],
                    "category": (
                        normalize_lms_category(row[3], row[4])
                        if str(row[5] or "").startswith("lms:") else row[3]
                    ),
                    "title": row[4],
                    "material_ref": row[5],
                    "planned_hours": float(row[6]) if row[6] is not None else 0.0,
                    "planned_date": row[7].isoformat() if row[7] else None,
                    "exempted": list(row[9] or []),
                }
                for row in activity_rows
            ]

            cur.execute(
                '''
                select pm.aptem_id, pm.learner_name, l.learner_id
                from "Manual_audit".plan_group_members pm
                left join "Manual_audit".learners l on l.aptem_id = pm.aptem_id
                where pm.group_id = %s and pm.left_at is null
                order by lower(coalesce(pm.learner_name, '')), pm.aptem_id
                ''',
                [group_id],
            )
            member_rows = cur.fetchall()
            members = [
                {"aptem_id": row[0], "name": row[1], "lms_linked": row[2] is not None}
                for row in member_rows
            ]
            member_ids = [row[0] for row in member_rows]

            keys = [item["activity_key"] for item in activities]
            cells = {}
            if keys and member_ids:
                cur.execute(
                    '''
                    select aptem_id, activity_key, status, completion_date, actual_hours,
                           attendance_status, quiz_attempted, quiz_passed, reading_viewed,
                           note, rejected, suggestion_accepted
                    from "Manual_audit".plan_learner_progress
                    where activity_key = any(%s::uuid[]) and aptem_id = any(%s)
                      and archived_at is null
                    ''',
                    [keys, member_ids],
                )
                for row in cur.fetchall():
                    cells.setdefault(f"{row[0]}:{row[1]}", {})["progress"] = {
                        "status": row[2],
                        "completion_date": row[3].isoformat() if row[3] else None,
                        "actual_hours": float(row[4]) if row[4] is not None else None,
                        "attendance_status": row[5],
                        "quiz_attempted": row[6],
                        "quiz_passed": row[7],
                        "reading_viewed": row[8],
                        "note": row[9],
                        "rejected": bool(row[10]),
                        "suggestion_accepted": bool(row[11]),
                    }

                # LMS material suggestions (video / reading+quiz / audio).
                lms_by_id = {}
                for item in activities:
                    ref = item["material_ref"] or ""
                    if ref.startswith("lms:"):
                        try:
                            lms_by_id.setdefault(int(ref[4:]), []).append(item["activity_key"])
                        except ValueError:
                            pass
                if lms_by_id:
                    # A learner can hold several activity_results rows for one
                    # material (multiple LMS groups, quiz retakes) — aggregate
                    # with bool_or so the suggestion is deterministic and the
                    # best attempt wins, never an arbitrary row.
                    cur.execute(
                        '''
                        select l.aptem_id, r.activity_id,
                               bool_or(lower(coalesce(r.status, '')) = 'completed') as status_completed,
                               bool_or(coalesce(r.video_completed, false)) as video_completed,
                               bool_or(coalesce(r.reading_viewed, false)) as reading_viewed,
                               bool_or(coalesce(r.quiz_attempted, false)) as quiz_attempted,
                               bool_or(coalesce(r.quiz_passed, false)) as quiz_passed,
                               max(ah.actual_hours) as actual_hours,
                               max(ah.activity_date) as activity_date
                        from "Manual_audit".activity_results r
                        join "Manual_audit".learners l on l.learner_id = r.learner_id
                        left join "Manual_audit".activity_actual_hours ah
                          on ah.learner_id = r.learner_id and ah.ref = r.activity_id::text
                         and ah.kind in ('reading_quiz', 'video', 'audio')
                        where l.aptem_id = any(%s) and r.activity_id = any(%s)
                        group by l.aptem_id, r.activity_id
                        ''',
                        [member_ids, list(lms_by_id)],
                    )
                    for row in cur.fetchall():
                        (aptem_id, lms_id, status_completed, video_completed,
                         reading_viewed, quiz_attempted, quiz_passed,
                         actual_hours, activity_date) = row
                        suggestion = {
                            "kind": "lms",
                            "completed": bool(status_completed or video_completed or quiz_passed),
                            "reading_viewed": reading_viewed,
                            "quiz_attempted": quiz_attempted,
                            "quiz_passed": quiz_passed,
                            "actual_hours": float(actual_hours) if actual_hours is not None else None,
                            "date": activity_date.isoformat() if activity_date else None,
                        }
                        for key in lms_by_id[lms_id]:
                            cells.setdefault(f"{aptem_id}:{key}", {})["suggestion"] = suggestion

                # Attendance suggestions matched on the immutable session ref.
                session_refs = {
                    item["material_ref"]: item["activity_key"]
                    for item in activities
                    if (item["material_ref"] or "").startswith("session:")
                }
                if session_refs:
                    # sum() (not max) so a multi-lecture session suggests the
                    # SAME hours the mirror suppression/subtraction removes —
                    # otherwise accepting the suggestion loses real hours.
                    cur.execute(
                        f'''
                        select la.aptem_id,
                               'session:' || {_SLUG_SQL.format(column='la.module')}
                                   || ':' || to_char(la.attendance_date, 'YYYY-MM-DD') as ref,
                               max(coalesce(la.attendance_value, 0)) as attended,
                               sum(la.activity_hours) as hours,
                               max(la.attendance_status) as status
                        from "Manual_audit".learner_attendance la
                        where la.aptem_id = any(%s)
                        group by la.aptem_id, ref
                        ''',
                        [member_ids],
                    )
                    for aptem_id, ref, attended, hours, status in cur.fetchall():
                        key = session_refs.get(ref)
                        if not key:
                            continue
                        cells.setdefault(f"{aptem_id}:{key}", {})["suggestion"] = {
                            "kind": "attendance",
                            "attended": bool(attended),
                            "actual_hours": float(hours) if hours is not None else None,
                            "status": status,
                        }

                # Assignment suggestions via the per-learner ref snapshots.
                name_keys = {
                    (item["material_ref"] or "")[4:]: item["activity_key"]
                    for item in activities
                    if (item["material_ref"] or "").startswith("asg:")
                }
                if name_keys:
                    cur.execute(
                        '''
                        select ar.aptem_id, ar.name_key, la.status,
                               to_char(la.assignment_month::date, 'YYYY-MM'), la.actual_hours
                        from "Manual_audit".plan_assignment_refs ar
                        join "Last_audit".learner_assignments la
                          on la.aptem_id = ar.aptem_id and la.component_id = ar.component_id
                        where ar.group_id = %s and ar.name_key = any(%s)
                          and ar.aptem_id = any(%s)
                        ''',
                        [group_id, list(name_keys), member_ids],
                    )
                    for aptem_id, name_key, status, month, actual_hours in cur.fetchall():
                        key = name_keys.get(name_key)
                        if not key:
                            continue
                        cells.setdefault(f"{aptem_id}:{key}", {})["suggestion"] = {
                            "kind": "assignment",
                            "status": status,
                            "completed": str(status or "").strip().lower() == "completed",
                            "assignment_month": month,
                            "actual_hours": float(actual_hours) if actual_hours is not None else None,
                        }
    except (KeyError, DatabaseError) as error:
        return JsonResponse({"error": "Could not build the matrix.", "details": str(error)}, status=503)
    return JsonResponse({
        "group_id": group_id,
        "month_index": month_index,
        "activities": activities,
        "members": members,
        "cells": cells,
    })
