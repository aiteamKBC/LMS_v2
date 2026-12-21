"""Manual ledger read endpoints: summary, cohort totals, groups, activities, attendance options and activity ledger.

Moved from audit_api/manual_ledger_views.py unchanged.
"""
import json
import re

from audit_api.db_source import resolve
from audit_api.last_audit_ledger_views import (
    ACTIVITIES,
    ACTIVITY_RESULTS,
    CONNECTION_ALIAS,
    GROUPS,
    GROUP_LEARNERS,
    LEARNER_ATTENDANCE,
    _activity_category,
    _activity_content_url,
    _as_int,
    _connection,
    _dict_rows,
    _duration_min_sql,
    _is_completed,
    _json_list,
    _session_key,
)
from audit_api.manual_ledger.domain.ledger_rules import (
    _actor,
    _mark_on_report,
    _month_label,
    _month_range,
    _num,
    _planned_monthly,
)
from audit_api.manual_ledger.domain.ledger_values import (
    LEDGER_END_MONTH,
    MONTH_RE,
    SOURCE_CATEGORIES,
)
from audit_api.manual_ledger.infrastructure.activity_participants import (
    _activity_source_participants,
    _attendance_source_participants,
    _companion_reading_part,
    _ledger_participants,
)
from audit_api.manual_ledger.infrastructure.import_candidates import _collect_import_candidates
from audit_api.manual_ledger.infrastructure.ledger_reads import (
    _load_learner,
    _source_attendance_rows,
)
from audit_api.manual_ledger.infrastructure.ledger_tables import (
    GROUP_ACTIVITIES,
    MANUAL_ROWS,
    READING_QUIZ_PAIRS,
    _ensure_manual_tables,
)
from audit_api.learner_audit.infrastructure.monthly_hours import _fetch_monthly_hours
from django.db import DatabaseError, IntegrityError, transaction
from django.http import HttpRequest, JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET


@csrf_exempt
def reading_quiz_pairs(request: HttpRequest) -> JsonResponse:
    """Persist an explicit bundle of two or more activities for one LMS group."""
    if request.method not in {"POST", "DELETE"}:
        return JsonResponse({"error": "Method not allowed."}, status=405)
    try:
        body = json.loads(request.body or b"{}")
        group_id = int(body.get("group_id"))
        raw_activity_ids = body.get("activity_ids")
        if raw_activity_ids is None:
            raw_activity_ids = [body.get("reading_activity_id"), body.get("quiz_activity_id")]
        activity_ids = list(dict.fromkeys(int(value) for value in raw_activity_ids))
    except (TypeError, ValueError, AttributeError):
        return JsonResponse({"error": "group_id and activity_ids must be integers"}, status=400)
    if len(activity_ids) < 2:
        return JsonResponse({"error": "Choose at least two different activities."}, status=400)
    anchor_id, member_ids = activity_ids[0], activity_ids[1:]
    try:
        with transaction.atomic(using=resolve(CONNECTION_ALIAS)), _connection().cursor() as cursor:
            _ensure_manual_tables(cursor)
            # Serialize bundle edits within a group, including overlapping bundles
            # whose conflicts cannot all be expressed by the unique constraints.
            cursor.execute(
                "SELECT group_id FROM curriculum.source_lms_groups WHERE group_id=%s FOR UPDATE",
                [group_id],
            )
            if cursor.fetchone() is None:
                return JsonResponse({"error": "The selected group does not exist."}, status=400)
            cursor.execute(
                """SELECT ga.activity_id, a.quiz_id
                   FROM curriculum.source_lms_group_activities ga
                   LEFT JOIN curriculum.source_lms_activities a ON a.activity_id=ga.activity_id
                   WHERE ga.group_id=%s AND ga.activity_id=ANY(%s)""",
                [group_id, activity_ids],
            )
            owned = dict(cursor.fetchall())
            if anchor_id not in owned:
                return JsonResponse({"error": "The reading activity must belong to the selected group."}, status=400)
            if request.method == "DELETE":
                cursor.execute(
                    f"DELETE FROM {READING_QUIZ_PAIRS} WHERE group_id=%s AND reading_activity_id=%s",
                    [group_id, anchor_id],
                )
                return JsonResponse({"ok": True, "deleted": cursor.rowcount})
            # Some source quizzes are embedded identifiers, not standalone
            # activities. Only the selected reading's explicit quiz is eligible.
            if any(member not in owned and member != owned[anchor_id] for member in member_ids):
                return JsonResponse({"error": "All activities must belong to the selected group or be its reading's embedded quiz."}, status=400)
            cursor.execute(
                f"""
                SELECT reading_activity_id, quiz_activity_id
                FROM {READING_QUIZ_PAIRS}
                WHERE group_id = %s
                  AND (reading_activity_id = ANY(%s) OR quiz_activity_id = ANY(%s))
                """,
                [group_id, activity_ids, activity_ids],
            )
            if cursor.fetchone():
                return JsonResponse({"error": "One or more selected activities already belong to a bundle."}, status=409)
            created = 0
            for member_id in member_ids:
                cursor.execute(
                    f"""
                    INSERT INTO {READING_QUIZ_PAIRS} (group_id, reading_activity_id, quiz_activity_id, created_by)
                    VALUES (%s, %s, %s, %s)
                    ON CONFLICT (group_id, reading_activity_id, quiz_activity_id) DO NOTHING
                    """,
                    [group_id, anchor_id, member_id, _actor(body.get("created_by"))],
                )
                created += cursor.rowcount
    except IntegrityError as error:
        cause = error.__cause__
        sqlstate = getattr(cause, "sqlstate", None) or getattr(cause, "pgcode", None)
        if sqlstate == "23503":
            return JsonResponse({"error": "The selected group or reading activity is no longer available."}, status=400)
        if sqlstate == "23505":
            return JsonResponse({"error": "One or more selected activities already belong to a bundle."}, status=409)
        return JsonResponse({"error": "Could not save the Reading + Quiz link."}, status=503)
    except DatabaseError as error:
        return JsonResponse({"error": "Could not save the Reading + Quiz link."}, status=503)
    return JsonResponse({"ok": True, "created": created, "group_id": group_id,
                         "activity_ids": activity_ids})


@require_GET
def summary(request: HttpRequest) -> JsonResponse:
    """Original planned hours vs employee-arranged sums, per month."""
    try:
        aptem_id = _as_int(request.GET.get("aptem_id"), minimum=1)
    except (TypeError, ValueError):
        return JsonResponse({"error": "aptem_id (int) is required"}, status=400)
    if aptem_id is None:
        return JsonResponse({"error": "aptem_id (int) is required"}, status=400)
    try:
        with _connection().cursor() as cursor:
            learner = _load_learner(cursor, aptem_id)
            if not learner:
                return JsonResponse({"error": f"no Aptem learner {aptem_id}"}, status=404)
            _ensure_manual_tables(cursor)
            cursor.execute(
                f"""
                SELECT month,
                       COALESCE(sum(planned_hours), 0) AS planned,
                       COALESCE(sum(actual_hours) FILTER (WHERE accepted), 0) AS actual,
                       COALESCE(sum(actual_hours) FILTER (WHERE NOT accepted), 0) AS not_accepted,
                       count(*) AS row_count
                FROM {MANUAL_ROWS}
                WHERE aptem_id = %s AND deleted_at IS NULL
                GROUP BY month
                """,
                [aptem_id],
            )
            arranged = {row["month"]: row for row in _dict_rows(cursor)}
    except DatabaseError as error:
        return JsonResponse(
            {"error": "Could not read the manual ledger.", "details": str(error)},
            status=503,
        )

    planned_monthly = _planned_monthly(learner)
    # The actual hours the learner's own programme record already holds for each
    # month. Reference only — it is never written into the report; employees use
    # it to see how their arranged claim compares with what the source recorded.
    try:
        recorded_monthly = _fetch_monthly_hours(aptem_id).get("completed") or {}
    except Exception:
        recorded_monthly = {}
    # Continuous month list: the learner's first known month (the start-date
    # month, since the plan begins there) through the fixed ledger end. Months
    # with manual rows outside that window stay visible so no data hides.
    known = set(planned_monthly) | set(arranged)
    programme_start_date = learner.get("programme_start_date")
    if programme_start_date:
        known.add(str(programme_start_date)[:7])
    window_starts = [month for month in known if month <= LEDGER_END_MONTH]
    month_list = (
        _month_range(min(window_starts), LEDGER_END_MONTH)
        if window_starts else [LEDGER_END_MONTH]
    )
    month_list += sorted(month for month in arranged if month > LEDGER_END_MONTH)
    months = []
    # Running totals across the month list: each month carries itself plus every
    # month before it, so an employee can read progress-to-date at a glance.
    recorded_running = 0.0
    arranged_running = 0.0
    for month in month_list:
        row = arranged.get(month)
        recorded_month = recorded_monthly.get(month)
        if recorded_month is not None:
            recorded_running = round(recorded_running + float(recorded_month), 2)
        arranged_running = round(arranged_running + (_num(row["actual"]) if row else 0.0), 2)
        months.append({
            "month": month,
            "label": _month_label(month),
            "original_planned": planned_monthly.get(month),
            # What the source recorded as actual for this month (display only).
            "recorded_actual": recorded_month,
            # …and the same figure accumulated from the first month to this one.
            "recorded_actual_cumulative": recorded_running,
            "arranged_actual_cumulative": arranged_running,
            "arranged_planned": _num(row["planned"]) if row else 0.0,
            # Claimed = accepted rows only; rejected hours are reported apart.
            "arranged_actual": _num(row["actual"]) if row else 0.0,
            "arranged_not_accepted": _num(row["not_accepted"]) if row else 0.0,
            "row_count": int(row["row_count"]) if row else 0,
        })
    return JsonResponse({
        "source": "Learner.learner_journal_rows",
        "ledger_end_month": LEDGER_END_MONTH,
        "aptem_id": aptem_id,
        "learner_id": int(learner["learner_id"]) if learner.get("learner_id") is not None else None,
        "learner_name": learner.get("learner_name"),
        "learner_email": learner.get("learner_email"),
        "programme_name": learner.get("programme_name"),
        "programme_status": learner.get("programme_status"),
        "coach_name": learner.get("coach_name"),
        "coach_email": learner.get("coach_email"),
        "planned_hours_total": _num(learner.get("planned_hours_total")),
        "months": months,
        "arranged_planned_total": round(sum(m["arranged_planned"] for m in months), 2),
        "arranged_actual_total": round(sum(m["arranged_actual"] for m in months), 2),
        # Whole-programme total of the source's own recorded actual hours.
        "recorded_actual_total": round(sum(
            float(m["recorded_actual"]) for m in months if m["recorded_actual"] is not None
        ), 2),
    })


@require_GET
def cohort_totals(request: HttpRequest) -> JsonResponse:
    """Every learner's arranged ledger totals — the SAME accepted-actual sum
    each learner's monthly report shows — so the cohort table and the journal
    can never disagree. Whole cohort in one grouped query, with the per-month
    breakdown the search page's month filter needs.

    Deliberately uncached: employees edit these rows all day, and a stale
    Actual column is worse than a slower one (the query is ~100ms)."""
    try:
        with _connection().cursor() as cursor:
            _ensure_manual_tables(cursor)
            cursor.execute(
                f"""
                SELECT aptem_id, month,
                       COALESCE(sum(planned_hours), 0) AS planned,
                       COALESCE(sum(actual_hours) FILTER (WHERE accepted), 0) AS actual,
                       COALESCE(sum(actual_hours) FILTER (WHERE NOT accepted), 0) AS not_accepted,
                       count(*) AS row_count
                FROM {MANUAL_ROWS}
                WHERE deleted_at IS NULL
                GROUP BY aptem_id, month
                """
            )
            rows = _dict_rows(cursor)
    except DatabaseError as error:
        return JsonResponse(
            {"error": "Could not read the arranged ledger totals.", "details": str(error)},
            status=503,
        )

    by_learner = {}
    for row in rows:
        aptem_id = int(row["aptem_id"])
        entry = by_learner.setdefault(aptem_id, {
            "aptem_id": aptem_id,
            "planned": 0.0, "actual": 0.0, "not_accepted": 0.0, "row_count": 0,
            "months": {},
        })
        month_totals = {
            "planned": _num(row["planned"]),
            "actual": _num(row["actual"]),
            "not_accepted": _num(row["not_accepted"]),
            "row_count": int(row["row_count"]),
        }
        entry["months"][row["month"]] = month_totals
        for field in ("planned", "actual", "not_accepted", "row_count"):
            entry[field] += month_totals[field]
    for entry in by_learner.values():
        for field in ("planned", "actual", "not_accepted"):
            entry[field] = round(entry[field], 2)
    return JsonResponse({
        "source": "Learner.learner_journal_rows",
        "count": len(by_learner),
        "items": list(by_learner.values()),
    })


@require_GET
def groups(request: HttpRequest) -> JsonResponse:
    """The learner's LMS groups (modules) with per-category activity counts."""
    try:
        aptem_id = _as_int(request.GET.get("aptem_id"), minimum=1)
    except (TypeError, ValueError):
        return JsonResponse({"error": "aptem_id (int) is required"}, status=400)
    if aptem_id is None:
        return JsonResponse({"error": "aptem_id (int) is required"}, status=400)
    try:
        with _connection().cursor() as cursor:
            learner = _load_learner(cursor, aptem_id)
            if not learner:
                return JsonResponse({"error": f"no Aptem learner {aptem_id}"}, status=404)
            if learner.get("learner_id") is None:
                return JsonResponse({"aptem_id": aptem_id, "lms_matched": False, "groups": []})
            cursor.execute(
                f"""
                SELECT g.group_id, g.group_name,
                       count(a.activity_id) FILTER (
                           WHERE lower(a.activity_type) = 'video'
                       ) AS video,
                       count(a.activity_id) FILTER (WHERE lower(a.activity_type) = 'audio') AS audio,
                       count(a.activity_id) FILTER (
                           WHERE lower(a.activity_type) = 'reading+quiz'
                       ) AS reading_quiz
                FROM {GROUP_LEARNERS} gl
                JOIN {GROUPS} g ON g.group_id = gl.group_id
                LEFT JOIN {GROUP_ACTIVITIES} ga ON ga.group_id = g.group_id
                LEFT JOIN {ACTIVITIES} a ON a.activity_id = ga.activity_id
                WHERE gl.learner_id = %s
                GROUP BY g.group_id, g.group_name
                ORDER BY g.group_name
                """,
                [learner["learner_id"]],
            )
            rows = _dict_rows(cursor)
    except DatabaseError as error:
        return JsonResponse(
            {"error": "Could not read Last_audit groups.", "details": str(error)},
            status=503,
        )
    return JsonResponse({
        "aptem_id": aptem_id,
        "lms_matched": True,
        "groups": [{
            "group_id": int(row["group_id"]),
            "group_name": row["group_name"],
            "counts": {
                "video": int(row["video"]),
                "audio": int(row["audio"]),
                "reading+quiz": int(row["reading_quiz"]),
            },
        } for row in rows],
    })


@require_GET
def group_activities(request: HttpRequest) -> JsonResponse:
    """The WHOLE group's activities in one category, with this learner's
    completion label. Deliberately group-wide: the learner's own
    activity_results listing is unreliable, so employees pick from the module
    catalogue instead."""
    try:
        aptem_id = _as_int(request.GET.get("aptem_id"), minimum=1)
        group_id = _as_int(request.GET.get("group_id"), minimum=1)
    except (TypeError, ValueError):
        return JsonResponse({"error": "aptem_id and group_id must be integers"}, status=400)
    category = (request.GET.get("category") or "").strip().lower()
    if aptem_id is None or group_id is None:
        return JsonResponse({"error": "aptem_id and group_id are required"}, status=400)
    if category not in SOURCE_CATEGORIES:
        return JsonResponse(
            {"error": f"category must be one of: {', '.join(sorted(SOURCE_CATEGORIES))}"},
            status=400,
        )
    search = (request.GET.get("search") or "").strip()
    try:
        with _connection().cursor() as cursor:
            learner = _load_learner(cursor, aptem_id)
            if not learner:
                return JsonResponse({"error": f"no Aptem learner {aptem_id}"}, status=404)
            # Employees may not know the learner's real modules — never serve a
            # catalogue for a group this learner is not actually linked to.
            cursor.execute(
                f"SELECT 1 FROM {GROUP_LEARNERS} WHERE learner_id = %s AND group_id = %s",
                [learner.get("learner_id"), group_id],
            )
            if not cursor.fetchone():
                return JsonResponse(
                    {"error": "This learner is not a member of that group."}, status=404,
                )
            conditions = [
                "ga.group_id = %s",
                "lower(a.activity_type) IN ('video', 'audio', 'reading+quiz')",
            ]
            params = [group_id, learner.get("learner_id")]
            if search:
                conditions.append("a.title ILIKE %s")
                params.append(f"%{search}%")
            # DISTINCT ON collapses duplicate result rows (a learner can hold
            # results for the same activity under several groups).
            cursor.execute(
                f"""
                SELECT DISTINCT ON (a.activity_id)
                       a.activity_id, a.title, a.activity_date, a.activity_type,
                       a.quiz_id, a.quiz_questions, a.reading_type,
                       a.reading_iframe_url, a.reading_text_body,
                       {_duration_min_sql('a')} AS configured_duration_min,
                       ga.position,
                       r.learner_id AS result_learner_id, r.status,
                       r.video_completed, r.reading_viewed, r.quiz_passed
                FROM {GROUP_ACTIVITIES} ga
                JOIN {ACTIVITIES} a ON a.activity_id = ga.activity_id
                LEFT JOIN {ACTIVITY_RESULTS} r
                       ON r.activity_id = a.activity_id AND r.learner_id = %s
                WHERE {' AND '.join(conditions)}
                ORDER BY a.activity_id, r.learner_id NULLS LAST
                """,
                # learner_id placeholder sits inside the JOIN, before WHERE params
                [params[1], params[0], *params[2:]],
            )
            rows = sorted(
                (
                    row for row in _dict_rows(cursor)
                    if _activity_category(row) == category
                ),
                key=lambda row: (row.get("position") or 0, row["activity_id"]),
            )
    except DatabaseError as error:
        return JsonResponse(
            {"error": "Could not read Last_audit group activities.", "details": str(error)},
            status=503,
        )

    activities = []
    for row in rows:
        if row.get("result_learner_id") is None:
            state = "no_record"
        else:
            state = "completed" if _is_completed(row) else "not_completed"
        activity_date = row.get("activity_date")
        activities.append({
            "activity_id": int(row["activity_id"]),
            "source_ref": f"la:{group_id}:{int(row['activity_id'])}",
            "title": row.get("title") or f"Activity {row['activity_id']}",
            "activity_date": activity_date.isoformat() if activity_date else None,
            # The configured media length — the employee's anchor when deciding
            # the actual hours to award.
            "duration_minutes": _num(row.get("configured_duration_min")),
            "completion": {"state": state},
        })
    return JsonResponse({
        "aptem_id": aptem_id,
        "group_id": group_id,
        "category": category,
        "count": len(activities),
        "activities": activities,
    })


@require_GET
def attendance_options(request: HttpRequest) -> JsonResponse:
    """Every attendance row for the learner — attended AND absent — so the
    employee can add either and still see what the register recorded."""
    try:
        aptem_id = _as_int(request.GET.get("aptem_id"), minimum=1)
    except (TypeError, ValueError):
        return JsonResponse({"error": "aptem_id (int) is required"}, status=400)
    if aptem_id is None:
        return JsonResponse({"error": "aptem_id (int) is required"}, status=400)

    rows = None
    source = "kbc_attendance"
    try:
        rows = _source_attendance_rows(aptem_id)
    except Exception:
        rows = None  # transient source failure (flaky DNS) — fall back below
    if rows is None:
        # Mirror fallback keeps the flow usable when the source is unreachable.
        source = "Last_audit-mirror"
        try:
            with _connection().cursor() as cursor:
                cursor.execute(
                    f"""
                    SELECT source_key, attendance_date, attendance_value,
                           attendance_status, module, lecture_name, activity_hours
                    FROM {LEARNER_ATTENDANCE}
                    WHERE aptem_id = %s
                    ORDER BY attendance_date DESC NULLS LAST, source_key
                    """,
                    [aptem_id],
                )
                rows = _dict_rows(cursor)
        except DatabaseError as error:
            return JsonResponse(
                {"error": "Could not read attendance.", "details": str(error)},
                status=503,
            )
    options = []
    for row in rows:
        attended = row.get("attendance_value") == 1 or str(
            row.get("attendance_status") or ""
        ).lower() in {"present", "attended", "attend"}
        attendance_date = row.get("attendance_date")
        options.append({
            "source_key": row["source_key"],
            "source_ref": f"att:{row['source_key']}",
            "attendance_date": attendance_date.isoformat() if attendance_date else None,
            "lecture_name": row.get("lecture_name"),
            "module": row.get("module"),
            "attended": attended,
            "attendance_status": row.get("attendance_status") or ("Present" if attended else "Absent"),
            "activity_hours": _num(row.get("activity_hours")),
        })
    return JsonResponse({
        "aptem_id": aptem_id,
        "source": source,
        "count": len(options),
        "options": options,
    })


@require_GET
def activity_ledger(request: HttpRequest) -> JsonResponse:
    """One activity's definition plus every employee-arranged row for it.

    ``ref`` is a manual row's ``source_ref`` (``la:…`` / ``att:…``) or
    ``row:<id>`` for source-less assignment rows.  Matching is deliberately
    wider than one manual row: content activities match on ``activity_id``
    across every group, attendance matches on the shared session key (the
    ``source_key`` minus its leading learner id), and assignments — having no
    shared source identity — show just their own row.

    ``source_participants`` lists everyone who actually did the activity at
    the source — the whole register session for attendance, every enrolled
    learner's completion for LMS content — independent of who has it filed on
    a monthly report.
    """
    ref = str(request.GET.get("ref") or "").strip()
    if not ref:
        return JsonResponse({"error": "ref is required"}, status=400)

    try:
        with _connection().cursor() as cursor:
            _ensure_manual_tables(cursor)

            if ref.startswith("row:"):
                try:
                    row_id = int(ref[4:])
                except ValueError:
                    return JsonResponse({"error": "ref must look like row:<id>"}, status=400)
                participants = _ledger_participants(cursor, "m.id = %s", [row_id])
                if not participants:
                    return JsonResponse({"error": f"no manual row {row_id}"}, status=404)
                first = participants[0]
                return JsonResponse({
                    "ref": ref,
                    "category": first["category"],
                    "activity": {
                        "title": first["title"],
                        "activity_date": first["activity_date"],
                        "activity_type": first["category"],
                        "content_url": None,
                        "reading_text_body": None,
                        "quiz": None,
                    },
                    "participants": participants,
                    "source_participants": [],
                })

            if ref.startswith("rq:"):
                # rq:<group_id>:<activity_id>:<activity_id>… — a Reading+Quiz
                # bundle merged in the journal. Serve EVERY part's definition
                # (title + content + quiz) so the ledger shows all merged
                # content instead of nothing.
                try:
                    bundle_ids = [int(part) for part in ref.split(":")[2:]]
                    if not bundle_ids:
                        raise ValueError
                except ValueError:
                    return JsonResponse(
                        {"error": "ref must look like rq:<group>:<id>:<id>…"}, status=400,
                    )
                cursor.execute(
                    f"""
                    SELECT activity_id, activity_type, title, activity_date,
                           video_iframe_url, reading_type, reading_iframe_url,
                           raw #>> '{{audio,iframe_url}}' AS audio_iframe_url,
                           reading_text_body, quiz_id, quiz_body, quiz_questions,
                           quiz_maximum_score, quiz_passing_score,
                           {_duration_min_sql()} AS configured_duration_min
                    FROM {ACTIVITIES} WHERE activity_id = ANY(%s)
                    """,
                    [bundle_ids],
                )
                found = {int(row["activity_id"]): row for row in _dict_rows(cursor)}
                bundle = [found[i] for i in bundle_ids if i in found]
                if not bundle:
                    return JsonResponse(
                        {"error": f"no Last_audit activities for {ref}"}, status=404,
                    )
                participants = _ledger_participants(cursor, "m.source_ref = %s", [ref])
                source_participants = _mark_on_report(
                    _activity_source_participants(cursor, bundle_ids[0]), participants,
                )
                parts_payload = []
                for row in bundle:
                    questions = _json_list(row.get("quiz_questions"))
                    row_has_quiz = row.get("quiz_id") is not None or bool(questions)
                    parts_payload.append({
                        "activity_id": int(row["activity_id"]),
                        "title": row.get("title") or f"Activity {row['activity_id']}",
                        "content_url": _activity_content_url(
                            row.get("video_iframe_url"),
                            row.get("reading_iframe_url"),
                            row.get("reading_type"),
                            row.get("audio_iframe_url"),
                        ),
                        "reading_text_body": row.get("reading_text_body"),
                        "quiz": {
                            "description": row.get("quiz_body"),
                            "questions": questions,
                            "maximum_score": _num(row.get("quiz_maximum_score")),
                            "passing_score": _num(row.get("quiz_passing_score")),
                        } if row_has_quiz else None,
                    })
                first = bundle[0]
                first_date = first.get("activity_date")
                return JsonResponse({
                    "ref": ref,
                    "category": "reading+quiz",
                    "activity": {
                        "activity_id": int(first["activity_id"]),
                        "title": " + ".join(part["title"] for part in parts_payload),
                        "activity_date": first_date.isoformat() if first_date else None,
                        "activity_type": "reading+quiz",
                        "content_url": next(
                            (part["content_url"] for part in parts_payload if part["content_url"]), None,
                        ),
                        "reading_text_body": first.get("reading_text_body"),
                        "configured_duration_minutes": _num(first.get("configured_duration_min")),
                        "quiz": next((part["quiz"] for part in parts_payload if part["quiz"]), None),
                        "parts": parts_payload,
                    },
                    "participants": participants,
                    "source_participants": source_participants,
                })

            if ref.startswith("att:"):
                session_key = _session_key(ref)
                if not session_key:
                    return JsonResponse(
                        {"error": "ref must look like att:<id>_<YYYY-MM-DD>_<lecture>"},
                        status=400,
                    )
                cursor.execute(
                    f"""
                    SELECT attendance_date, lecture_name, module
                    FROM {LEARNER_ATTENDANCE}
                    WHERE substring(source_key from position('_' in source_key) + 1) = %s
                    LIMIT 1
                    """,
                    [session_key],
                )
                session = _dict_rows(cursor)
                participants = _ledger_participants(
                    cursor,
                    "m.category = 'attendance' AND "
                    "substring(substr(m.source_ref, 5) "
                    "from position('_' in substr(m.source_ref, 5)) + 1) = %s",
                    [session_key],
                )
                if not session and not participants:
                    return JsonResponse(
                        {"error": f"No attendance session for '{session_key}'."}, status=404,
                    )
                if session:
                    session = session[0]
                    session_date = session.get("attendance_date")
                    title = session.get("lecture_name") or session.get("module") or "Attendance session"
                    module = session.get("module")
                    date_iso = session_date.isoformat() if session_date else None
                else:
                    # Options now come from the live register, so a manual row
                    # can reference a session the mirror has not synced yet.
                    first = participants[0]
                    title = first["title"]
                    module = None
                    date_iso = first["activity_date"] or (
                        session_key[:10] if re.match(r"^\d{4}-\d{2}-\d{2}", session_key) else None
                    )
                source_participants = _mark_on_report(
                    _attendance_source_participants(cursor, session_key), participants,
                )
                return JsonResponse({
                    "ref": ref,
                    "category": "attendance",
                    "activity": {
                        "title": title,
                        "activity_date": date_iso,
                        "activity_type": "attendance",
                        "module": module,
                        "content_url": None,
                        "reading_text_body": None,
                        "quiz": None,
                    },
                    "participants": participants,
                    "source_participants": source_participants,
                })

            # la:<group_id>:<activity_id> or a bare activity id
            parts = ref.split(":")
            try:
                activity_id = int(parts[2]) if ref.startswith("la:") and len(parts) == 3 else int(ref)
            except ValueError:
                return JsonResponse({"error": "ref is not a recognised activity reference"}, status=400)
            cursor.execute(
                f"""
                SELECT activity_id, activity_type, title, activity_date,
                       video_iframe_url, reading_type, reading_iframe_url,
                       raw #>> '{{audio,iframe_url}}' AS audio_iframe_url,
                       reading_text_body, quiz_id, quiz_body, quiz_questions,
                       quiz_maximum_score, quiz_passing_score,
                       {_duration_min_sql()} AS configured_duration_min
                FROM {ACTIVITIES} WHERE activity_id = %s
                """,
                [activity_id],
            )
            definition = _dict_rows(cursor)
            if not definition:
                return JsonResponse({"error": f"no Last_audit activity {activity_id}"}, status=404)
            definition = definition[0]
            participants = _ledger_participants(cursor, "m.activity_id = %s", [activity_id])
            source_participants = _mark_on_report(
                _activity_source_participants(cursor, activity_id), participants,
            )
            # A quiz-only activity ("P1 Q1: …") also shows its lesson's PDF:
            # the single best reading sibling renders above the quiz.
            companion = None
            has_own_content = bool(
                definition.get("video_iframe_url")
                or definition.get("reading_iframe_url")
                or definition.get("reading_text_body")
                or definition.get("audio_iframe_url")
            )
            has_own_quiz = (
                definition.get("quiz_id") is not None
                or bool(_json_list(definition.get("quiz_questions")))
            )
            if has_own_quiz and not has_own_content:
                ref_group_id = int(parts[1]) if ref.startswith("la:") and len(parts) == 3 else None
                companion = _companion_reading_part(
                    cursor, ref_group_id, activity_id, definition.get("title"),
                )
    except DatabaseError as error:
        return JsonResponse(
            {"error": "Could not read the activity ledger.", "details": str(error)},
            status=503,
        )

    questions = _json_list(definition.get("quiz_questions"))
    has_quiz = definition.get("quiz_id") is not None or bool(questions)
    activity_date = definition.get("activity_date")
    quiz_payload = {
        "description": definition.get("quiz_body"),
        "questions": questions,
        "maximum_score": _num(definition.get("quiz_maximum_score")),
        "passing_score": _num(definition.get("quiz_passing_score")),
    } if has_quiz else None
    activity_payload = {
        "activity_id": int(definition["activity_id"]),
        "title": definition.get("title") or f"Activity {activity_id}",
        "activity_date": activity_date.isoformat() if activity_date else None,
        "activity_type": definition.get("activity_type"),
        "content_url": _activity_content_url(
            definition.get("video_iframe_url"),
            definition.get("reading_iframe_url"),
            definition.get("reading_type"),
            definition.get("audio_iframe_url"),
        ),
        "reading_text_body": definition.get("reading_text_body"),
        "configured_duration_minutes": _num(definition.get("configured_duration_min")),
        "quiz": quiz_payload,
    }
    if companion:
        # The lesson's PDF renders above the quiz via the ledger's parts UI.
        activity_payload["parts"] = [companion, {
            "activity_id": int(definition["activity_id"]),
            "title": definition.get("title") or f"Activity {activity_id}",
            "content_url": None,
            "reading_text_body": None,
            "quiz": quiz_payload,
        }]
    return JsonResponse({
        "ref": ref,
        "category": _activity_category(definition),
        "activity": activity_payload,
        "participants": participants,
        "source_participants": source_participants,
    })


@require_GET
def import_candidates(request: HttpRequest) -> JsonResponse:
    """Everything retrievable from Last_audit for one learner-month, so the
    journal can stage it as draft rows.

    Attendance comes from the live register (mirror fallback); content
    activities come from the complete catalogues of the LMS groups in which
    the learner is enrolled.  The learner's own ``activity_results`` row is
    left-joined only to supply completion state, so untouched course content
    remains selectable just like the Manual Audit course picker. Hours are not
    imported; assignments remain manual-entry.
    """
    try:
        aptem_id = _as_int(request.GET.get("aptem_id"), minimum=1)
    except (TypeError, ValueError):
        return JsonResponse({"error": "aptem_id (int) is required"}, status=400)
    month = str(request.GET.get("month") or "").strip()
    if aptem_id is None or not MONTH_RE.match(month):
        return JsonResponse({"error": "aptem_id (int) and month (YYYY-MM) are required"}, status=400)

    try:
        with _connection().cursor() as cursor:
            learner = _load_learner(cursor, aptem_id)
            if not learner:
                return JsonResponse({"error": f"no Aptem learner {aptem_id}"}, status=404)
            candidates = _collect_import_candidates(cursor, aptem_id, month, learner)
    except DatabaseError as error:
        return JsonResponse(
            {"error": "Could not read the import candidates.", "details": str(error)},
            status=503,
        )

    return JsonResponse({"aptem_id": aptem_id, "month": month, **candidates})
