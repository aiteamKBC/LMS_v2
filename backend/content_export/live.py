"""Read the one authoritative content database without learner or authoring writes.

Catalogue responses contain presentation/reference metadata only. Lesson/quiz
definitions are read on demand; consumers need not maintain a curriculum clone.
"""

import hashlib
import json
import os
import re
import time
from datetime import UTC, datetime
from html.parser import HTMLParser
from urllib.parse import urlsplit

import psycopg
from django.core.cache import cache
from django.views.decorators.cache import never_cache
from redis.exceptions import RedisError

from .canonical import (
    CALENDAR_COLUMNS,
    active,
    attach_calendar_policy,
    ksb_mappings,
    programme_current,
    standard_source,
)
from .content import (
    CONTENT_KEYS,
    _json,
    assets_for,
    canonical_url,
    native_engine,
    sign_asset,
)
from .contract import ExportConfig, ExportError, decode_cursor, encode_cursor, revision
from .selectors import source_connection
from .views import response

MAX_OUTLINE_COMPONENTS = 10000
POLICY_KEYS = frozenset(
    {
        "required",
        "optional",
        "completionRule",
        "completionConfirmationRequired",
        "durationMinutes",
        "durationSeconds",
        "requiredProgressPercentage",
        "linkedQuizId",
        "attemptsAllowed",
        "passMarkPercentage",
        "evidenceRequired",
        "recordingSeriesId",
        "recordingSessionNumber",
        "teamsLiveSessionId",
        "teamsOccurrenceId",
        "sessionDateTimeUtc",
        "sessionTimeZone",
        "recordingExpected",
        "dueTiming",
    }
)
BODY_KEYS = frozenset(
    {
        "readingContent",
        "lessonContent",
        "learningBrief",
        "shortDescription",
        "transcript",
        "speakerNotes",
        "assignmentBrief",
        "assignmentContent",
        "reflectionPrompt",
        "postWatchTask",
        "_component_description",
    }
)
LEARNER_KEYS = CONTENT_KEYS | frozenset(
    {
        "focusSections",
        "requiredReading",
        "reflectionQuestions",
        "qAndA",
        "markersAndQuestions",
        "completionRuleCount",
        "completionFeedback",
        "podcastReflectionQuestion",
        "learnerInstruction",
        "assignmentContent",
    }
)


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
        rows = list(
            conn.execute(
                f"""
            WITH ws AS (
                SELECT module_catalogue_id,count(*) AS n FROM curriculum.weeks
                w WHERE {active('w')} GROUP BY module_catalogue_id
            ), cs AS (
                SELECT module_catalogue_id,count(*) AS n,array_agg(DISTINCT type::text ORDER BY type::text) AS types
                FROM curriculum.components c WHERE {active('c')} GROUP BY module_catalogue_id
            ), ss AS (
                SELECT s.module_catalogue_id,count(DISTINCT s.id) AS session_count,
                count(o.id) FILTER (WHERE o.scheduled_end>CURRENT_TIMESTAMP) AS future_occurrence_count
                FROM curriculum.live_sessions s LEFT JOIN curriculum.live_session_occurrences o
                ON o.live_session_id=s.id AND lower(o.status) NOT IN ('cancelled','canceled','deleted','superseded','failed')
                WHERE lower(s.status) NOT IN ('cancelled','canceled','deleted','superseded','failed')
                GROUP BY s.module_catalogue_id
            ) SELECT m.module_catalogue_id AS id,m.title,m.description,''::text AS module_overview,
                m.programme_id,coalesce(p.name,'') AS programme_name,
                p.level AS programme_level,m.cohort_id,coalesce(co.cohort_name,'') AS cohort_name,
                m.group_id,coalesce(g.group_name,'') AS group_name,
                m.source_type,m.source_id,m.start_date,m.end_date,m.schedule_mode,m.cover_image_url,m.teams_shared_source_module_id,
                coalesce(t.name,'') AS tutor_name,m.is_for_sale,m.price,m.currency,m.updated_at,
                NOT ({active('m')}) AS module_inactive,
                (p.programme_id IS NOT NULL AND NOT ({active('p')})) AS programme_inactive,
                coalesce(ws.n,0) AS week_count,coalesce(cs.n,0) AS component_count,
                coalesce(cs.types,ARRAY[]::text[]) AS component_types,
                coalesce(ss.session_count,0) AS session_count,
                coalesce(ss.future_occurrence_count,0) AS future_occurrence_count
            FROM curriculum.modules m LEFT JOIN curriculum.programmes p USING(programme_id)
            LEFT JOIN curriculum.cohorts co ON co.cohort_id=m.cohort_id
            LEFT JOIN curriculum.groups g ON g.group_id=m.group_id
            LEFT JOIN curriculum.tutors t ON t.id=m.tutor_id
            LEFT JOIN ws USING(module_catalogue_id) LEFT JOIN cs USING(module_catalogue_id)
            LEFT JOIN ss ON ss.module_catalogue_id=coalesce(nullif(m.teams_shared_source_module_id,''),m.module_catalogue_id)
            {scope} ORDER BY m.module_catalogue_id LIMIT 10001
        """,
                params,
            )
        )
        if all_enabled():
            from .legacy import catalogue as legacy_catalogue

            legacy_rows = legacy_catalogue(conn)
        else:
            legacy_rows = []
    if len(rows) > 10000:
        raise ExportError("catalogue_budget_exceeded", 413)
    result = []
    for row in rows:
        row["source_present"] = not bool(
            row.pop("module_inactive") or row.pop("programme_inactive")
        )
        row["description"] = str(row.get("description") or "")[:20000]
        row["module_overview"] = str(row.get("module_overview") or "")[:20000]
        row["cover_image_url"] = canonical_url(row.get("cover_image_url"))
        result.append(_json(row))
    result.extend(legacy_rows)
    if len(result) > 10000:
        raise ExportError("catalogue_budget_exceeded", 413)
    from .catalogue_summary import enrich

    return sorted(enrich(result), key=lambda row: row["id"])


def catalogue_page(config, limit=100, cursor="", known_revision=""):
    rows = catalogue(config)
    fingerprint = revision(rows)
    if known_revision and not re.fullmatch(r"[a-f0-9]{64}", known_revision):
        raise ExportError("invalid_revision", 400)
    if not cursor and known_revision == fingerprint:
        return {
            "schema_version": "2",
            "source_id": config.source_id,
            "storage": "source",
            "revision": fingerprint,
            "count": len(rows),
            "items": [],
            "complete": True,
            "next_cursor": None,
            "unchanged": True,
        }
    state = decode_cursor(config, cursor, "live-catalogue") if cursor else None
    if state and (
        state.get("revision") != fingerprint or state.get("all") != all_enabled()
    ):
        raise ExportError("snapshot_changed", 409)
    after = state.get("after", "") if state else ""
    remaining = [row for row in rows if row["id"] > after]
    page = remaining[:limit]
    complete = len(remaining) <= limit
    return {
        "schema_version": "2",
        "source_id": config.source_id,
        "storage": "source",
        "revision": fingerprint,
        "count": len(rows),
        "items": page,
        "complete": complete,
        "next_cursor": None
        if complete
        else encode_cursor(
            config,
            {
                "revision": fingerprint,
                "after": page[-1]["id"],
                "all": all_enabled(),
            },
            "live-catalogue",
        ),
    }


def module_row(conn, module_id):
    row = conn.execute(
        f"""SELECT m.module_catalogue_id AS id,m.title,m.description,m.programme_id,
        coalesce(p.name,'') AS programme_name,m.cohort_id,m.group_id,m.start_date,m.end_date,m.schedule_mode,
        m.teams_shared_source_module_id,{CALENDAR_COLUMNS},
        {standard_source('p')} AS ksb_profile_source_id
        FROM curriculum.modules m LEFT JOIN curriculum.programmes p USING(programme_id)
        LEFT JOIN curriculum.cohorts co ON co.cohort_id=m.cohort_id
        WHERE m.module_catalogue_id=%s AND {programme_current()}""",
        [module_id],
    ).fetchone()
    if not row:
        raise ExportError("module_unavailable", 404)
    return attach_calendar_policy(conn, row)


def components(conn, module_id, component_id=None):
    extra = " AND c.id=%s" if component_id is not None else ""
    params = [module_id, component_id] if component_id is not None else [module_id]
    rows = list(
        conn.execute(
            f"""SELECT c.id,c.module_catalogue_id,c.week_id,c.type,c.title,c.description,
        c.display_order,c.reflection_required,c."Reflection_Question" AS reflection_question,
        {ksb_mappings('c')} AS ksb_mappings,
        c.workplace_evidence_required,c.tutor_validation_required,
        c.coach_validation_required,c.expected_otjh,
        c.settings_json,c.updated_at FROM curriculum.components c JOIN curriculum.weeks w
        ON w.id=c.week_id AND w.module_catalogue_id=c.module_catalogue_id
        WHERE c.module_catalogue_id=%s AND {active('c')} AND {active('w')}"""
            + extra
            + " ORDER BY c.week_id,c.display_order,c.id LIMIT 10001",
            params,
        )
    )
    if len(rows) > MAX_OUTLINE_COMPONENTS:
        raise ExportError("module_budget_exceeded", 413)
    return rows


def native_quiz(conn, quiz_id):
    if not re.fullmatch(r"[0-9]+", str(quiz_id or "")):
        return None
    quiz = conn.execute(
        """SELECT id,title,status,duration,time_unit,passing_grade,
        randomize_questions,randomize_answers,show_correct_answer,retake_after_pass,
        limit_attempts,retake_points_cut FROM curriculum.quizzes WHERE id=%s""",
        [int(quiz_id)],
    ).fetchone()
    if not quiz:
        return None
    questions = list(
        conn.execute(
            """SELECT id,question_text,question_type,points,sort_order,
        explanation,image_url FROM curriculum.quiz_questions WHERE quiz_id=%s AND is_archived IS NOT TRUE
        ORDER BY sort_order,id LIMIT 2001""",
            [int(quiz_id)],
        )
    )
    if len(questions) > 2000:
        raise ExportError("quiz_budget_exceeded", 413)
    answers = (
        list(
            conn.execute(
                """SELECT id,question_id,answer_text,is_correct,sort_order
        FROM curriculum.quiz_answers WHERE question_id=ANY(%s) ORDER BY question_id,sort_order,id LIMIT 10001""",
                [[row["id"] for row in questions]],
            )
        )
        if questions
        else []
    )
    if len(answers) > 10000:
        raise ExportError("quiz_budget_exceeded", 413)
    by_question = {}
    for row in answers:
        by_question.setdefault(row["question_id"], []).append(
            {
                "id": row["id"],
                "text": row["answer_text"],
                "isCorrect": row["is_correct"],
                "sortOrder": row["sort_order"],
            }
        )
    quiz["questions"] = [
        {
            "id": q["id"],
            "text": q["question_text"],
            "type": q["question_type"],
            "points": q["points"],
            "sortOrder": q["sort_order"],
            "explanation": q["explanation"],
            "imageUrl": canonical_url(q["image_url"]),
            "answers": by_question.get(q["id"], []),
        }
        for q in questions
    ]
    quiz["engine"] = native_engine()
    quiz["source_revision"] = revision(_json(quiz))
    return _json(quiz)


def render_component(row, *, outline=False):
    values = row.pop("settings_json") or {}
    row["source_revision"] = revision(_json([row, values]))
    row["settings"] = {
        key: value
        for key, value in values.items()
        if key in (POLICY_KEYS if outline else LEARNER_KEYS)
    }
    if not outline and row.get("reflection_question"):
        row["settings"]["reflectionPrompt"] = row["reflection_question"]
    row["assets"] = learner_assets(
        {**values, "_component_description": row.get("description") or ""}, row["type"]
    )
    # Import provenance does not change the native grader. Only the actual quiz
    # definition determines the engine, rather than legacySourceType alone.
    row["engine"] = "native"
    row["has_body"] = bool(
        row.get("description") or any(values.get(key) for key in BODY_KEYS)
    )
    if outline:
        row.pop("description", None)
        row.pop("reflection_question", None)
        row.pop("ksb_mappings", None)
    return _json(row)


class EmbedSources(HTMLParser):
    def __init__(self):
        super().__init__()
        self.urls = []
        self.images = []

    def handle_starttag(self, tag, attrs):
        if tag == "img":
            self.images.extend(
                value for key, value in attrs if key == "src" and isinstance(value, str)
            )
        if tag in {"iframe", "audio", "video", "source"}:
            self.urls.extend(
                value for key, value in attrs if key == "src" and isinstance(value, str)
            )


def learner_assets(values, kind):
    expanded = dict(values)
    if kind == "assignment":
        from learner_api.assignment_topics import topics_from_settings

        resources = [
            resource
            for topic in topics_from_settings(values)
            for resource in topic["resources"]
        ]
        expanded["componentFiles"] = [*(values.get("componentFiles") or []), *resources]
    parser = EmbedSources()
    parser.feed(str(values.get("embedCode") or "")[:100000])
    for value in parser.urls[:10]:
        # Parsing markup does not execute it. Only validated URL identities are used.
        if not isinstance(expanded.get("lessonMaterialLinks"), list):
            expanded["lessonMaterialLinks"] = []
        expanded["lessonMaterialLinks"] = [
            *expanded["lessonMaterialLinks"],
            {"url": value},
        ]
    result = assets_for(expanded, kind)
    images = EmbedSources()
    for key in BODY_KEYS:
        if isinstance(values.get(key), str):
            images.feed(values[key][: 8 * 1024 * 1024])
    for uri in dict.fromkeys(canonical_url(value) for value in images.images):
        if uri:
            result.append(
                {
                    "id": hashlib.sha256(("inline-image\0" + uri).encode()).hexdigest()[
                        :24
                    ],
                    "field": "inline-image",
                    "kind": "image",
                    "uri": uri,
                }
            )
    for asset in result:
        if asset["kind"] == "image":
            continue
        parts = urlsplit(asset["uri"])
        host = parts.hostname or ""
        if host == "drive.google.com":
            asset["kind"] = "drive_embed"
        elif host == "open.spotify.com":
            asset["kind"] = "spotify_embed"
        elif host == "w.soundcloud.com":
            asset["kind"] = "soundcloud_embed"
        elif host in {"vimeo.com", "player.vimeo.com"}:
            asset["kind"] = "vimeo_embed"
        elif parts.scheme == "https" and not (
            host.endswith(".blob.core.windows.net")
            or host in {"www.youtube.com", "youtube.com", "youtu.be"}
            or (
                host in {"lms.kentbusinesscollege.org", "lms.kentbusinesscollege.net"}
                and parts.path.startswith("/curriculum_api/curriculum/uploads/")
            )
            or (
                host in {"kentbusinesscollege.org", "www.kentbusinesscollege.org"}
                and parts.path.startswith("/wp-content/uploads/")
            )
        ):
            asset["kind"] = "external_link"
    return result


def outline(config, module_id):
    allowed(config, module_id)
    from . import legacy
    from .reflection_policy import engine as reflection_engine

    if module_id.startswith(legacy.PREFIX):
        with source_connection() as conn:
            payload = legacy.outline(conn, module_id)
        return envelope(config, module_id, payload)
    with source_connection() as conn:
        module = module_row(conn, module_id)
        weeks = list(
            conn.execute(
                f"""SELECT id,module_catalogue_id,week_number,title,summary,
            learning_outcomes,display_order,holiday_note_enabled,holiday_note FROM curriculum.weeks
            w WHERE module_catalogue_id=%s AND {active('w')} ORDER BY display_order,id LIMIT 1001""",
                [module_id],
            )
        )
        rows = [
            render_component(row, outline=True) for row in components(conn, module_id)
        ]
        quiz_ids = [
            int(c["settings"]["linkedQuizId"])
            for c in rows
            if c["type"] == "quiz"
            and str(c["settings"].get("linkedQuizId", "")).isdigit()
        ]
        quiz_info = (
            {
                str(q["id"]): q
                for q in conn.execute(
                    """SELECT q.id,q.limit_attempts,
            count(qq.id) AS question_count FROM curriculum.quizzes q LEFT JOIN curriculum.quiz_questions qq
            ON qq.quiz_id=q.id AND qq.is_archived IS NOT TRUE WHERE q.id=ANY(%s)
            GROUP BY q.id""",
                    [quiz_ids],
                )
            }
            if quiz_ids
            else {}
        )
        for row in rows:
            if row["type"] == "quiz":
                row["quiz_summary"] = quiz_info.get(
                    str(row["settings"].get("linkedQuizId"))
                )
        sessions, occurrences = schedule(conn, module)
    payload = _json(
        {
            "module": module,
            "weeks": weeks,
            "components": rows,
            "reflection_engine": reflection_engine(),
            "quizzes": [],
            "sessions": sessions,
            "occurrences": occurrences,
        }
    )
    return envelope(config, module_id, payload)


def schedule(conn, module):
    """Read meeting references only. Never export participants or attendance."""
    schedule_id = module.get("teams_shared_source_module_id") or module["id"]
    if schedule_id != module["id"]:
        module_row(conn, schedule_id)
    sessions = list(
        conn.execute(
            """SELECT id,module_catalogue_id,start_datetime,timezone,
        duration_minutes,status,join_url FROM curriculum.live_sessions WHERE module_catalogue_id=%s
        ORDER BY start_datetime,id LIMIT 1001""",
            [schedule_id],
        )
    )
    if len(sessions) > 1000:
        raise ExportError("schedule_budget_exceeded", 413)
    occurrences = (
        list(
            conn.execute(
                """SELECT id,live_session_id,session_number,scheduled_start,
        scheduled_end,status,join_url FROM curriculum.live_session_occurrences
        WHERE live_session_id=ANY(%s) ORDER BY scheduled_start,id LIMIT 10001""",
                [[s["id"] for s in sessions]],
            )
        )
        if sessions
        else []
    )
    if len(occurrences) > 10000:
        raise ExportError("schedule_budget_exceeded", 413)
    for row in sessions + occurrences:
        row["join_url"] = canonical_url(row.get("join_url"))
    return sessions, occurrences


def activity(config, module_id, component_id):
    allowed(config, module_id)
    from . import legacy

    if module_id.startswith(legacy.PREFIX):
        with source_connection() as conn:
            _, rows = legacy.activities(conn, module_id, component_id)
        # A missing original quiz may need the source's existing read-only
        # material service. Never keep the SQL transaction open during that GET.
        return envelope(config, module_id, _json(legacy.component(rows[0], module_id)))
    with source_connection() as conn:
        module = module_row(conn, module_id)
        rows = components(conn, module_id, component_id)
        if not rows:
            raise ExportError("component_unavailable", 404)
        authored_settings = rows[0].get("settings_json") or {}
        row = render_component(rows[0])
        if row["type"] == "assignment":
            from .work import requirements

            row["work_requirements"] = _json(
                requirements(conn, module, row, authored_settings=authored_settings)
            )
        elif row["type"] == "reflection" or any(
            row.get(flag)
            for flag in (
                "reflection_required",
                "workplace_evidence_required",
                "tutor_validation_required",
                "coach_validation_required",
            )
        ):
            from .reflection_policy import requirements as reflection_requirements

            row["reflection_requirements"] = _json(
                reflection_requirements(conn, module, row)
            )
        if row["type"] == "quiz":
            row["quiz"] = native_quiz(conn, row["settings"].get("linkedQuizId"))
            row["assets"] += quiz_image_assets(row["quiz"])
    return envelope(config, module_id, row)


def quiz_image_assets(quiz):
    """Images are verified from this component's quiz, never caller-supplied URLs."""
    found = {}
    for question in (quiz or {}).get("questions", []):
        values = [question.get("imageUrl")]
        images = EmbedSources()
        images.feed(str(question.get("text") or ""))
        if question["type"] in {
            "single_choice",
            "multiple_choice",
            "true_false",
            "ordering",
        }:
            for answer in question["answers"]:
                images.feed(str(answer.get("text") or ""))
        values.extend(images.images)
        if question["type"] == "image_matching":
            for answer in question["answers"]:
                text = str(answer.get("text") or "").strip()
                try:
                    pair = json.loads(text) if text.startswith("{") else None
                except (ValueError, TypeError):
                    pair = None
                values.append(
                    pair.get("imageUrl")
                    if isinstance(pair, dict)
                    else re.split(r"\s*(?:->|=>|=)\s*", text, maxsplit=1)[0]
                )
        for value in values:
            uri = canonical_url(value)
            if uri:
                identity = hashlib.sha256(("quiz-image\0" + uri).encode()).hexdigest()[
                    :24
                ]
                found[identity] = {
                    "id": identity,
                    "field": "quiz-image",
                    "kind": "image",
                    "uri": uri,
                }
    return list(found.values())


def live_media(config, module_id, component_id, asset_id):
    allowed(config, module_id)
    # Current source state must still link the image to this exact activity.
    row = activity(config, module_id, component_id)["payload"]
    asset = next((a for a in row["assets"] if a["id"] == asset_id), None)
    if asset is None:
        raise ExportError("asset_not_found", 404)
    result = sign_asset(config, asset)
    result["schema_version"] = "2"
    return result


def envelope(config, module_id, payload):
    return {
        "schema_version": "2",
        "source_id": config.source_id,
        "storage": "source",
        "module_id": module_id,
        "source_as_of": datetime.now(UTC).isoformat(),
        "fingerprint": revision(payload),
        "payload": payload,
    }


@never_cache
def export(request, operation, module_id=None, component_id=None):
    try:
        config = ExportConfig.from_env(os.environ)
        config.authenticate(request.headers.get("Authorization", ""))
        if request.method != "GET":
            raise ExportError("method_not_allowed", 405)
        if operation not in {
            "capabilities",
            "catalogue",
            "outline",
            "activity",
            "media",
            "delivery",
            "recording",
            "cover",
        }:
            raise ExportError("not_found", 404)
        if operation == "capabilities":
            from .legacy import legacy_engine
            from .reflection_policy import engine as reflection_engine
            from .work import engine as work_engine

            return response(
                {
                    "schema_version": "2",
                    "source_id": config.source_id,
                    "storage": "source",
                    "scope": "all" if all_enabled() else "allowlist",
                    "native_engine": native_engine(),
                    "legacy_engine": legacy_engine(),
                    "conditional_catalogue": True,
                    "legacy_courses": True,
                    "delivery_references": True,
                    "work_engine": work_engine(),
                    "reflection_engine": reflection_engine(),
                    "max_page_size": 100,
                    "writes": False,
                }
            )
        valid = {
            "catalogue": {"cursor", "limit", "revision"},
            "outline": set(),
            "activity": set(),
            "media": {"component_id", "asset_id"},
            "delivery": set(),
            "recording": {"occurrence_id", "artifact_id"},
            "cover": set(),
        }[operation]
        if set(request.GET) - valid or any(
            len(request.GET.getlist(k)) != 1 for k in request.GET
        ):
            raise ExportError("invalid_parameters")
        try:
            admitted = cache.add(
                f"evidrise-live:{config.scope}:{int(time.time() * 5)}", 1, timeout=2
            )
        except (RedisError, OSError, ValueError):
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
            result = catalogue_page(
                config,
                limit,
                request.GET.get("cursor", ""),
                request.GET.get("revision", ""),
            )
        elif operation == "cover":
            from .covers import cover

            result = cover(config, module_id)
        elif operation == "outline":
            result = outline(config, module_id)
        elif operation == "activity":
            result = activity(config, module_id, component_id)
        elif operation == "delivery":
            from .meetings import delivery

            result = delivery(config, module_id)
        elif operation == "recording":
            from .meetings import media

            result = media(
                config,
                module_id,
                request.GET.get("occurrence_id", ""),
                request.GET.get("artifact_id", ""),
            )
        else:
            allowed(config, module_id)
            result = live_media(
                config,
                module_id,
                request.GET.get("component_id", ""),
                request.GET.get("asset_id", ""),
            )
        if len(json.dumps(result).encode()) > 8 * 1024 * 1024:
            raise ExportError("response_budget_exceeded", 413)
        return response(result)
    except ExportError as error:
        return response({"error": {"code": error.code}}, error.status)
    except psycopg.Error:
        return response({"error": {"code": "source_database_unavailable"}}, 503)
