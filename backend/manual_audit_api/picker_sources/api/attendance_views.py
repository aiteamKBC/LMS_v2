"""Attendance pickers: month sessions, the bulk attendance grid and attendance modules."""
import psycopg

from django.db import DatabaseError, connections
from django.http import HttpRequest, JsonResponse
from django.views.decorators.http import require_GET
from manual_audit_api.common import CONN
from manual_audit_api.picker_sources.domain.picker_values import _date_label
from manual_audit_api.picker_sources.infrastructure.attendance_source import (
    _attendance_cursor,
    _kbc_attendance_dsn,
)
from manual_audit_api.picker_sources.infrastructure.plan_members import _member_ids
from manual_audit_api.plan_tables import assignment_name_key, ensure_plan_tables


@require_GET
def picker_attendance_sessions(request: HttpRequest) -> JsonResponse:
    """Sessions (date + module) for one calendar month, member-scoped.

    ?group_id=&month=YYYY-MM[&all=1] — default lists only sessions where at
    least one group member has an attendance row; all=1 expands to every
    session that month.
    """
    try:
        group_id = int(request.GET.get("group_id", ""))
    except ValueError:
        return JsonResponse({"error": "group_id is required"}, status=400)
    month = str(request.GET.get("month") or "").strip()
    if len(month) != 7 or month[4] != "-":
        return JsonResponse({"error": "month must be YYYY-MM"}, status=400)
    include_all = str(request.GET.get("all") or "").strip() in {"1", "true", "yes"}

    try:
        with connections[CONN].cursor() as cur:
            ensure_plan_tables(cur)
            members = _member_ids(cur, group_id)
        with _attendance_cursor() as cur:
            # Per-learner sums first: a session can hold several lecture rows
            # per learner, and the plan's hours must equal what the mirror
            # dedup later removes (sum, never max). default_hours = the most
            # common per-learner sum (mode), so one duplicated import row
            # cannot seed an absurd figure.
            cur.execute(
                '''
                with per_learner as (
                    select ka."date"::date as session_date,
                           coalesce(ka.module, '') as module_raw,
                           ka."ID" as aptem_id,
                           sum(coalesce(ka.activity, 0)) as learner_hours,
                           max(coalesce(ka."Attendance", 0)) as attended
                    from public.kbc_attendance ka
                    where to_char(ka."date"::date, 'YYYY-MM') = %s
                    group by 1, 2, ka."ID"
                )
                select session_date, module_raw,
                       count(*) as total_learners,
                       count(*) filter (where aptem_id = any(%s)) as member_learners,
                       count(*) filter (where aptem_id = any(%s) and attended > 0) as members_attended,
                       mode() within group (order by learner_hours) as typical_hours
                from per_learner
                group by session_date, module_raw
                order by session_date, module_raw
                ''',
                [month, members or [0], members or [0]],
            )
            rows = cur.fetchall()
    except (KeyError, DatabaseError) as error:
        return JsonResponse({"error": "Could not load attendance sessions.", "details": str(error)}, status=503)

    items = []
    for session_date, module_raw, total, member_count, attended, typical_hours in rows:
        if not include_all and not member_count:
            continue
        date_text = session_date.isoformat()
        items.append({
            # Immutable session identity — slugged from the RAW module string
            # so it always matches the projection's SQL slug (an unlabelled
            # session slugs to 'unnamed' on both sides). Display text is
            # prettified separately.
            "session_ref": f"session:{assignment_name_key(module_raw)}:{date_text}",
            "date": date_text,
            "module": str(module_raw or "").strip() or "Unlabelled session",
            "total_learners": total,
            "member_learners": member_count,
            "members_attended": attended,
            "default_hours": float(typical_hours) if typical_hours is not None else 2.5,
        })
    return JsonResponse({"items": items, "month": month, "member_count": len(members)})


@require_GET
def picker_attendance_grid(request: HttpRequest) -> JsonResponse:
    """The bulk-attendance grid for one month: learners x session days.

    ?group_id=&month=YYYY-MM[&all=1] — mirrors the student portal's /bulk
    sheet: every day (date + module) is a column, every learner a row, each
    cell attended/absent. Default scope = the group's members (all of them,
    even without attendance rows) over the sessions any member appears in;
    all=1 expands to every session and every learner of the month.
    """
    try:
        group_id = int(request.GET.get("group_id", ""))
    except ValueError:
        return JsonResponse({"error": "group_id is required"}, status=400)
    month = str(request.GET.get("month") or "").strip()
    # month=all -> every recorded session (the member scope keeps it small:
    # for a learner-plan that means THEIR whole attendance history).
    every_month = month.lower() in {"", "all"}
    if not every_month and (len(month) != 7 or month[4] != "-"):
        return JsonResponse({"error": "month must be YYYY-MM or all"}, status=400)
    include_all = str(request.GET.get("all") or "").strip() in {"1", "true", "yes"}

    try:
        with connections[CONN].cursor() as cur:
            ensure_plan_tables(cur)
            cur.execute(
                '''
                select pm.aptem_id, pm.learner_name
                from "Manual_audit".plan_group_members pm
                where pm.group_id = %s and pm.left_at is null
                order by lower(coalesce(pm.learner_name, '')), pm.aptem_id
                ''',
                [group_id],
            )
            member_rows = cur.fetchall()
            member_ids = {row[0] for row in member_rows}
        with _attendance_cursor() as cur:
            # One row per (learner, session): hours summed, attendance rolled
            # up. Names come from the live table itself (max() picks one).
            month_filter = "" if every_month else '''where to_char(ka."date"::date, 'YYYY-MM') = %s'''
            cur.execute(
                f'''
                select ka."date"::date as session_date,
                       coalesce(ka.module, '') as module_raw,
                       ka."ID" as aptem_id,
                       max(ka."FullName") as learner_name,
                       sum(coalesce(ka.activity, 0)) as hours,
                       max(coalesce(ka."Attendance", 0)) as attended,
                       max(ka.attendance_status) as status,
                       string_agg(distinct nullif(btrim(ka.lecture_name), ''), ' · ') as lectures
                from public.kbc_attendance ka
                {month_filter}
                group by 1, 2, ka."ID"
                order by 1, 2
                ''',
                [] if every_month else [month],
            )
            rows = cur.fetchall()
    except (KeyError, DatabaseError) as error:
        return JsonResponse({"error": "Could not load the attendance grid.", "details": str(error)}, status=503)

    days = {}
    cells = {}
    extra_learners = {}
    for session_date, module_raw, aptem_id, learner_name, hours, attended, status, lectures in rows:
        date_text = session_date.isoformat()
        ref = f"session:{assignment_name_key(module_raw)}:{date_text}"
        day = days.setdefault(ref, {
            "session_ref": ref,
            "date": date_text,
            "module": str(module_raw or "").strip() or "Unlabelled session",
            "member_attended": 0,
            "member_rows": 0,
            "total_learners": 0,
            "hours_values": [],
            "lecture_set": set(),
        })
        day["total_learners"] += 1
        is_member = aptem_id in member_ids
        if is_member:
            day["member_rows"] += 1
            if attended:
                day["member_attended"] += 1
        if hours is not None:
            day["hours_values"].append(float(hours))
        for lecture in (lectures or "").split(" · "):
            if lecture.strip():
                day["lecture_set"].add(lecture.strip())
        if is_member or include_all:
            cells[f"{aptem_id}:{ref}"] = {
                "attended": bool(attended),
                "hours": float(hours) if hours is not None else None,
                "status": status,
            }
            if not is_member:
                extra_learners[aptem_id] = learner_name
    # A day belongs to the grid when a member appears in it — or always with all=1.
    visible_days = [
        day for day in days.values()
        if include_all or day["member_rows"] > 0
    ]
    for day in visible_days:
        values = day.pop("hours_values")
        # Most common per-learner sum = the planning default for the day.
        day["default_hours"] = (
            max(set(values), key=values.count) if values else 2.5
        )
        # What was actually taught that day (kbc_attendance.lecture_name).
        day["lecture"] = " · ".join(sorted(day.pop("lecture_set"))) or None
    visible_days.sort(key=lambda item: (item["date"], item["module"]))

    learners = [
        {"aptem_id": aptem_id, "name": name, "is_member": True}
        for aptem_id, name in member_rows
    ]
    if include_all:
        learners.extend(
            {"aptem_id": aptem_id, "name": name, "is_member": False}
            for aptem_id, name in sorted(extra_learners.items(), key=lambda kv: str(kv[1] or ""))
        )
    return JsonResponse({
        "month": month,
        "days": visible_days,
        "learners": learners,
        "cells": cells,
    })


@require_GET
def picker_attendance_modules(request: HttpRequest) -> JsonResponse:
    """Distinct attendance modules (?module= lists that module's lectures).

    Feeds the inline activity-row name picker, cohort-wide, straight from the
    MAIN attendance table — AiTeamKBC's public.kbc_attendance via KBCDATABASE
    — because the Last_audit/Manual_audit mirrors lag it and are scoped to
    already-linked learners. Blank/NULL modules are bucketed as '(No module)'
    (the same coalesce runs in both queries so the value a client sends back
    always round-trips); blank lecture names never appear.
    """
    module = str(request.GET.get("module") or "").strip()[:300]
    dsn = _kbc_attendance_dsn()
    if not dsn:
        return JsonResponse({"error": "KBCDATABASE is not configured."}, status=503)
    try:
        with psycopg.connect(dsn) as connection:
            with connection.cursor() as cur:
                if not module:
                    cur.execute(
                        '''
                        select coalesce(nullif(btrim(module), ''), '(No module)') as module,
                               count(distinct nullif(btrim(lecture_name), '')) as lecture_count,
                               max(date) as last_date
                        from public.kbc_attendance
                        group by 1
                        order by 1
                        '''
                    )
                    return JsonResponse({
                        "items": [
                            {
                                "module": row[0],
                                "lecture_count": row[1],
                                "last_date": _date_label(row[2]),
                            }
                            for row in cur.fetchall()
                        ]
                    })
                cur.execute(
                    '''
                    select btrim(lecture_name) as lecture,
                           count(distinct "ID") as learner_count,
                           max(date) as last_date
                    from public.kbc_attendance
                    where coalesce(btrim(lecture_name), '') <> ''
                      and coalesce(nullif(btrim(module), ''), '(No module)') = %s
                    group by 1
                    order by 1
                    ''',
                    [module],
                )
                rows = cur.fetchall()
    except psycopg.Error as error:
        return JsonResponse({"error": "Could not load attendance modules.", "details": str(error)}, status=503)
    return JsonResponse({
        "items": [
            {
                "lecture": row[0],
                "learner_count": row[1],
                "last_date": _date_label(row[2]),
            }
            for row in rows
        ]
    })
