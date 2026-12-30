"""Manual ledger read endpoint: one learner-month's activity ledger.

Moved from audit_api/manual_ledger/api/ledger_views.py unchanged.
"""
import re

from audit_api.last_audit_ledger_views import (
    ACTIVITIES,
    LEARNER_ATTENDANCE,
    _activity_category,
    _activity_content_url,
    _connection,
    _dict_rows,
    _duration_min_sql,
    _json_list,
    _session_key,
)
from audit_api.manual_ledger.domain.ledger_rules import _mark_on_report, _num
from audit_api.manual_ledger.infrastructure.activity_participants import (
    _activity_source_participants,
    _attendance_source_participants,
    _companion_reading_part,
    _ledger_participants,
)
from audit_api.manual_ledger.infrastructure.ledger_tables import _ensure_manual_tables
from django.db import DatabaseError
from django.http import HttpRequest, JsonResponse
from django.views.decorators.http import require_GET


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
