"""Read the one authoritative content database without learner or authoring writes.

Catalogue responses contain presentation/reference metadata only. Lesson/quiz
definitions are read on demand; consumers need not maintain a curriculum clone.
"""

import json
import os
import re
import time
from dataclasses import replace
from datetime import UTC, datetime

import psycopg
from django.core.cache import cache
from django.views.decorators.cache import never_cache
from redis.exceptions import RedisError

from .content import ACTIVE, CONTENT_KEYS, _json, assets_for, canonical_url, media_grant, native_engine
from .contract import ExportConfig, ExportError, decode_cursor, encode_cursor, revision
from .selectors import source_connection
from .views import response

MAX_OUTLINE_COMPONENTS = 10000
POLICY_KEYS = frozenset({
    "required", "optional", "completionRule", "completionConfirmationRequired",
    "durationMinutes", "durationSeconds", "requiredProgressPercentage", "linkedQuizId",
    "attemptsAllowed", "passMarkPercentage", "evidenceRequired", "recordingSeriesId",
    "recordingSessionNumber", "teamsLiveSessionId", "teamsOccurrenceId",
    "sessionDateTimeUtc", "sessionTimeZone", "recordingExpected", "dueTiming",
})
BODY_KEYS = frozenset({
    "readingContent", "lessonContent", "learningBrief", "shortDescription", "transcript",
    "speakerNotes", "assignmentBrief", "reflectionPrompt", "postWatchTask",
})
LEARNER_KEYS = CONTENT_KEYS | frozenset({
    "focusSections", "requiredReading", "reflectionQuestions", "qAndA", "markersAndQuestions",
    "completionRuleCount", "completionFeedback", "podcastReflectionQuestion", "learnerInstruction",
})


def all_enabled():
    return os.environ.get("EVIDRISE_EXPORT_ALL_MODULES", "0") == "1"


def allowed(config, module_id):
    if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", module_id or ""):
        raise ExportError("invalid_module", 400)
    if not all_enabled() and module_id not in config.modules:
        raise ExportError("outside_scope", 403)


def catalogue(config):
    scope = "" if all_enabled() else "WHERE m.module_catalogue_id=ANY(%s)"
    params = [] if all_enabled() else [list(config.modules)]
    with source_connection() as conn:
        rows = list(conn.execute(f"""
            WITH ws AS (
                SELECT module_catalogue_id,count(*) AS n FROM curriculum.weeks
                WHERE {ACTIVE} GROUP BY module_catalogue_id
            ), cs AS (
                SELECT module_catalogue_id,count(*) AS n,array_agg(DISTINCT type::text ORDER BY type::text) AS types
                FROM curriculum.components WHERE {ACTIVE} GROUP BY module_catalogue_id
            ) SELECT m.module_catalogue_id AS id,m.title,m.description,m.module_overview,
                m.programme_id,coalesce(nullif(m.programme_name,''),p.name,'') AS programme_name,
                p.level AS programme_level,m.cohort_id,m.cohort_name,m.group_id,m.group_name,
                m.source_type,m.source_id,m.start_date,m.end_date,m.schedule_mode,m.cover_image_url,
                m.tutor_name,m.is_for_sale,m.price,m.currency,m.updated_at,
                m.deleted_at,m.is_programme_deleted,coalesce(p.is_archived,false) AS programme_archived,
                coalesce(ws.n,0) AS week_count,coalesce(cs.n,0) AS component_count,
                coalesce(cs.types,ARRAY[]::text[]) AS component_types
            FROM curriculum.modules m LEFT JOIN curriculum.programmes p USING(programme_id)
            LEFT JOIN ws USING(module_catalogue_id) LEFT JOIN cs USING(module_catalogue_id)
            {scope} ORDER BY m.module_catalogue_id LIMIT 10001
        """, params))
    if len(rows) > 10000:
        raise ExportError("catalogue_budget_exceeded", 413)
    result = []
    for row in rows:
        row["source_present"] = not bool(row.pop("deleted_at") or row.pop("is_programme_deleted") or row.pop("programme_archived"))
        row["description"] = str(row.get("description") or "")[:20000]
        row["module_overview"] = str(row.get("module_overview") or "")[:20000]
        row["cover_image_url"] = canonical_url(row.get("cover_image_url"))
        result.append(_json(row))
    return result


def catalogue_page(config, limit=100, cursor=""):
    rows = catalogue(config)
    fingerprint = revision(rows)
    state = decode_cursor(config, cursor, "live-catalogue") if cursor else None
    if state and (state.get("revision") != fingerprint or state.get("all") != all_enabled()):
        raise ExportError("snapshot_changed", 409)
    after = state.get("after", "") if state else ""
    remaining = [row for row in rows if row["id"] > after]
    page = remaining[:limit]
    complete = len(remaining) <= limit
    return {
        "schema_version": "2", "source_id": config.source_id, "storage": "source",
        "revision": fingerprint, "count": len(rows), "items": page, "complete": complete,
        "next_cursor": None if complete else encode_cursor(config, {
            "revision": fingerprint, "after": page[-1]["id"], "all": all_enabled(),
        }, "live-catalogue"),
    }


def module_row(conn, module_id):
    row = conn.execute("""SELECT module_catalogue_id AS id,title,description,programme_id,
        programme_name,cohort_id,group_id,start_date,end_date,schedule_mode,
        teams_shared_source_module_id,calendar_policy FROM curriculum.modules m
        WHERE module_catalogue_id=%s AND deleted_at IS NULL AND is_programme_deleted IS NOT TRUE
        AND NOT EXISTS (SELECT 1 FROM curriculum.programmes p WHERE p.programme_id=m.programme_id
            AND (p.deleted_at IS NOT NULL OR p.is_archived IS TRUE))""", [module_id]).fetchone()
    if not row:
        raise ExportError("module_unavailable", 404)
    return row


def components(conn, module_id, component_id=None):
    extra = " AND c.id=%s" if component_id is not None else ""
    params = [module_id, component_id] if component_id is not None else [module_id]
    rows = list(conn.execute("""SELECT c.id,c.module_catalogue_id,c.week_id,c.type,c.title,c.description,
        c.display_order,c.reflection_required,c.workplace_evidence_required,c.tutor_validation_required,
        c.settings_json,c.updated_at FROM curriculum.components c JOIN curriculum.weeks w
        ON w.id=c.week_id AND w.module_catalogue_id=c.module_catalogue_id
        WHERE c.module_catalogue_id=%s AND c.deleted_at IS NULL AND c.is_programme_deleted IS NOT TRUE
        AND w.deleted_at IS NULL AND w.is_programme_deleted IS NOT TRUE
        AND lower(trim(coalesce(c.library_state,'')))<>'library'
        AND lower(trim(coalesce(w.library_state,'')))<>'library'""" + extra +
        " ORDER BY c.week_id,c.display_order,c.id LIMIT 10001", params))
    if len(rows) > MAX_OUTLINE_COMPONENTS:
        raise ExportError("module_budget_exceeded", 413)
    return rows


def native_quiz(conn, quiz_id):
    if not re.fullmatch(r"[0-9]+", str(quiz_id or "")):
        return None
    quiz = conn.execute("""SELECT id,title,status,duration,time_unit,passing_grade,
        randomize_questions,randomize_answers,show_correct_answer,retake_after_pass,
        limit_attempts,retake_points_cut FROM curriculum.quizzes WHERE id=%s""", [int(quiz_id)]).fetchone()
    if not quiz:
        return None
    questions = list(conn.execute("""SELECT id,question_text,question_type,points,sort_order,
        explanation,image_url FROM curriculum.quiz_questions WHERE quiz_id=%s AND is_archived IS NOT TRUE
        ORDER BY sort_order,id LIMIT 2001""", [int(quiz_id)]))
    if len(questions) > 2000:
        raise ExportError("quiz_budget_exceeded", 413)
    answers = list(conn.execute("""SELECT id,question_id,answer_text,is_correct,sort_order
        FROM curriculum.quiz_answers WHERE question_id=ANY(%s) ORDER BY question_id,sort_order,id LIMIT 10001""",
        [[row["id"] for row in questions]])) if questions else []
    if len(answers) > 10000:
        raise ExportError("quiz_budget_exceeded", 413)
    by_question = {}
    for row in answers:
        by_question.setdefault(row["question_id"], []).append({
            "id": row["id"], "text": row["answer_text"], "isCorrect": row["is_correct"], "sortOrder": row["sort_order"],
        })
    quiz["questions"] = [{
        "id": q["id"], "text": q["question_text"], "type": q["question_type"], "points": q["points"],
        "sortOrder": q["sort_order"], "explanation": q["explanation"], "imageUrl": canonical_url(q["image_url"]),
        "answers": by_question.get(q["id"], []),
    } for q in questions]
    quiz["engine"] = native_engine()
    quiz["source_revision"] = revision(_json(quiz))
    return _json(quiz)


def render_component(row, *, outline=False):
    values = row.pop("settings_json") or {}
    row["source_revision"] = revision(_json([row, values]))
    row["settings"] = {key:value for key,value in values.items() if key in (POLICY_KEYS if outline else LEARNER_KEYS)}
    row["assets"] = assets_for(values, row["type"])
    # Import provenance does not change the native grader. Only the actual quiz
    # definition determines the engine, rather than legacySourceType alone.
    row["engine"] = "native"
    row["has_body"] = bool(row.get("description") or any(values.get(key) for key in BODY_KEYS))
    if outline:
        row.pop("description", None)
    return _json(row)


def outline(config, module_id):
    allowed(config, module_id)
    with source_connection() as conn:
        module = module_row(conn, module_id)
        weeks = list(conn.execute(f"""SELECT id,module_catalogue_id,week_number,title,summary,
            learning_outcomes,display_order,holiday_note_enabled,holiday_note FROM curriculum.weeks
            WHERE module_catalogue_id=%s AND {ACTIVE} ORDER BY display_order,id LIMIT 1001""", [module_id]))
        rows = [render_component(row, outline=True) for row in components(conn, module_id)]
        quiz_ids = [int(c["settings"]["linkedQuizId"]) for c in rows if c["type"] == "quiz"
                    and str(c["settings"].get("linkedQuizId", "")).isdigit()]
        quiz_info = {str(q["id"]): q for q in conn.execute("""SELECT q.id,q.limit_attempts,
            count(qq.id) AS question_count FROM curriculum.quizzes q LEFT JOIN curriculum.quiz_questions qq
            ON qq.quiz_id=q.id AND qq.is_archived IS NOT TRUE WHERE q.id=ANY(%s)
            GROUP BY q.id""", [quiz_ids])} if quiz_ids else {}
        for row in rows:
            if row["type"] == "quiz":
                row["quiz_summary"] = quiz_info.get(str(row["settings"].get("linkedQuizId")))
        sessions, occurrences = schedule(conn, module)
    payload = _json({"module":module,"weeks":weeks,"components":rows,"quizzes":[],
                     "sessions":sessions,"occurrences":occurrences})
    return envelope(config, module_id, payload)


def schedule(conn, module):
    """Read meeting references only. Never export participants or attendance."""
    schedule_id = module.get("teams_shared_source_module_id") or module["id"]
    if schedule_id != module["id"]:
        module_row(conn, schedule_id)
    sessions = list(conn.execute("""SELECT id,module_catalogue_id,start_datetime,timezone,
        duration_minutes,status,join_url FROM curriculum.live_sessions WHERE module_catalogue_id=%s
        ORDER BY start_datetime,id LIMIT 1001""", [schedule_id]))
    if len(sessions) > 1000:
        raise ExportError("schedule_budget_exceeded", 413)
    occurrences = list(conn.execute("""SELECT id,live_session_id,session_number,scheduled_start,
        scheduled_end,status,join_url FROM curriculum.live_session_occurrences
        WHERE live_session_id=ANY(%s) ORDER BY scheduled_start,id LIMIT 10001""",
        [[s["id"] for s in sessions]])) if sessions else []
    if len(occurrences) > 10000:
        raise ExportError("schedule_budget_exceeded", 413)
    for row in sessions + occurrences:
        row["join_url"] = canonical_url(row.get("join_url"))
    return sessions, occurrences


def activity(config, module_id, component_id):
    allowed(config, module_id)
    with source_connection() as conn:
        module_row(conn, module_id)
        rows = components(conn, module_id, component_id)
        if not rows:
            raise ExportError("component_unavailable", 404)
        row = render_component(rows[0])
        if row["type"] == "quiz":
            row["quiz"] = native_quiz(conn, row["settings"].get("linkedQuizId"))
    return envelope(config, module_id, row)


def envelope(config, module_id, payload):
    return {"schema_version":"2", "source_id":config.source_id, "storage":"source", "module_id":module_id,
        "source_as_of":datetime.now(UTC).isoformat(), "fingerprint":revision(payload), "payload":payload}


@never_cache
def export(request, operation, module_id=None, component_id=None):
    try:
        config = ExportConfig.from_env(os.environ)
        config.authenticate(request.headers.get("Authorization", ""))
        if request.method != "GET":
            raise ExportError("method_not_allowed", 405)
        if operation not in {"capabilities","catalogue","outline","activity","media"}:
            raise ExportError("not_found", 404)
        if operation == "capabilities":
            return response({"schema_version":"2","source_id":config.source_id,"storage":"source",
                "scope":"all" if all_enabled() else "allowlist","native_engine":native_engine(),
                "max_page_size":100,"writes":False})
        valid = {"catalogue":{"cursor","limit"},"outline":set(),"activity":set(),"media":{"component_id","asset_id"}}[operation]
        if set(request.GET)-valid or any(len(request.GET.getlist(k)) != 1 for k in request.GET):
            raise ExportError("invalid_parameters")
        try:
            admitted = cache.add(f"evidrise-live:{config.scope}:{int(time.time()*5)}", 1, timeout=2)
        except (RedisError,OSError,ValueError):
            raise ExportError("rate_limiter_unavailable", 503) from None
        if not admitted:
            raise ExportError("rate_limited", 429)
        if operation == "catalogue":
            try:
                limit = int(request.GET.get("limit", "100"))
            except ValueError:
                raise ExportError("invalid_page_size") from None
            if not 1 <= limit <= 100:
                raise ExportError("invalid_page_size")
            result = catalogue_page(config,limit,request.GET.get("cursor", ""))
        elif operation == "outline":
            result = outline(config,module_id)
        elif operation == "activity":
            result = activity(config,module_id,component_id)
        else:
            allowed(config,module_id)
            # The v1 resolver still checks the exact component/asset relationship.
            result = media_grant(replace(config,modules=(module_id,)),module_id,
                request.GET.get("component_id", ""),request.GET.get("asset_id", ""))
            result["schema_version"] = "2"
        if len(json.dumps(result).encode()) > 8*1024*1024:
            raise ExportError("response_budget_exceeded",413)
        return response(result)
    except ExportError as error:
        return response({"error":{"code":error.code}},error.status)
    except psycopg.Error:
        return response({"error":{"code":"source_database_unavailable"}},503)
