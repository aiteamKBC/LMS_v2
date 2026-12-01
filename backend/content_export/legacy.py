"""Read older LMS catalogue materials through their explicit source relationships.

Only authored material fields are selected. Historical learner/completion fields
inside old source payloads must never be exported.
"""

import ast
import hashlib
from functools import lru_cache
from pathlib import Path
from urllib.parse import quote

from django.conf import settings
from django.core.cache import cache

from .content import _json
from .contract import ExportError, revision

PREFIX = "legacy-course:"
ACTIVITY_PREFIX = "legacy-activity:"


def kind(value):
    value = str(value or "").strip().casefold()
    return {
        "audio": "podcast",
        "pdf": "reading",
        "ppt": "powerpoint",
        "pptx": "powerpoint",
        "word": "reading",
        "text": "reading",
        "reading+quiz": "quiz",
        "mcr": "reflection",
        "live": "live_session",
        "recording": "video",
    }.get(value, value or "reading")


@lru_cache(maxsize=1)
def legacy_engine():
    names = {"as_list", "clean_text", "quiz_definition", "grade_quiz"}
    tree = ast.parse(
        (
            Path(__file__).resolve().parent.parent / "learner_api/subject_content.py"
        ).read_text(encoding="utf-8")
    )
    nodes = {
        n.name: n
        for n in tree.body
        if isinstance(n, ast.FunctionDef) and n.name in names
    }
    if set(nodes) != names:
        raise ExportError("unknown_legacy_engine", 503)
    digest = hashlib.sha256(
        "\n".join(
            ast.dump(nodes[name], include_attributes=False) for name in sorted(nodes)
        ).encode()
    ).hexdigest()
    return "apprentice-legacy-v1:" + digest


def catalogue(conn):
    rows = list(
        conn.execute("""SELECT c.id,c.source_system,c.source_course_ref,c.source_course_title,
        count(a.id) AS component_count,count(DISTINCT coalesce(nullif(a.source_section_ref,''),nullif(a.source_section_title,''),'')) AS week_count,
        array_agg(DISTINCT a.source_activity_type) FILTER (WHERE a.id IS NOT NULL) AS types,
        max(c.last_seen_at) AS updated_at FROM curriculum.source_courses c
        LEFT JOIN curriculum.source_activities a ON a.source_course_id=c.id AND a.deleted_at IS NULL
        WHERE c.deleted_at IS NULL AND NOT EXISTS (SELECT 1 FROM curriculum.modules m
          WHERE m.module_catalogue_id=c.curriculum_module_ref OR m.module_catalogue_id=c.free_course_ref)
        GROUP BY c.id ORDER BY c.id LIMIT 1001""")
    )
    if len(rows) > 1000:
        raise ExportError("legacy_catalogue_budget_exceeded", 413)
    return [
        _json(
            {
                "id": PREFIX + str(row["id"]),
                "title": row["source_course_title"],
                "description": "",
                "programme_id": None,
                "programme_name": "",
                "source_type": row["source_system"],
                "source_id": row["source_course_ref"],
                "source_present": True,
                "week_count": row["week_count"],
                "component_count": row["component_count"],
                "component_types": sorted({kind(t) for t in row["types"] or []}),
                "updated_at": row["updated_at"],
                "legacy": True,
            }
        )
        for row in rows
    ]


def course(conn, module_id):
    if not module_id.startswith(PREFIX):
        raise ExportError("module_unavailable", 404)
    result = conn.execute(
        """SELECT id,source_course_title,source_system,source_course_ref
        FROM curriculum.source_courses WHERE id::text=%s AND deleted_at IS NULL""",
        [module_id[len(PREFIX) :]],
    ).fetchone()
    if not result:
        raise ExportError("module_unavailable", 404)
    return result


def activities(conn, module_id, component_id=None):
    parent = course(conn, module_id)
    params = [parent["id"]]
    extra = ""
    if component_id is not None:
        if not component_id.startswith(ACTIVITY_PREFIX):
            raise ExportError("component_unavailable", 404)
        extra = " AND a.id::text=%s"
        params.append(component_id[len(ACTIVITY_PREFIX) :])
    rows = list(
        conn.execute(
            """SELECT a.id,a.source_activity_kind,a.source_activity_title,a.source_activity_type,
        a.source_section_ref,a.source_section_title,a.source_position,a.source_payload,
        a.source_material_id,a.last_seen_at,m.title AS material_title,m.content_type AS material_type,
        m.source_url,m.video_iframe_url,m.reading_iframe_url,m.audio_iframe_url,m.payload AS material_payload,
        m.blob_container,m.blob_name,m.backup_status,m.source_metadata->>'azure_storage_account' AS blob_account,
        m.configured_duration_seconds FROM curriculum.source_activities a
        LEFT JOIN curriculum.source_materials m ON m.material_id=a.source_material_id
            AND m.source_system=a.source_system AND m.deleted_at IS NULL
        WHERE a.source_course_id=%s AND a.deleted_at IS NULL"""
            + extra
            + " ORDER BY a.source_position NULLS LAST,a.id LIMIT 10001",
            params,
        )
    )
    if len(rows) > 10000:
        raise ExportError("module_budget_exceeded", 413)
    if component_id is not None and not rows:
        raise ExportError("component_unavailable", 404)
    return parent, rows


def week(row, module_id):
    key = str(row.get("source_section_ref") or row.get("source_section_title") or "")
    return (
        "legacy-week:"
        + hashlib.sha256((module_id + "\0" + key).encode()).hexdigest()[:24]
    )


def material_values(row):
    payload = row.get("material_payload") or {}
    if not isinstance(payload, dict):
        payload = {}
    source = row.get("source_payload") or {}
    source = source if isinstance(source, dict) else {}
    values = {}
    for target, fields in {
        "readingContent": ("reading_text_body", "text_body", "html_body"),
        "videoUrl": ("video_iframe_url",),
        "resourceUrl": ("reading_iframe_url",),
        "audioUrl": ("audio_iframe_url",),
    }.items():
        value = next(
            (
                row.get(f) or payload.get(f) or source.get(f)
                for f in fields
                if isinstance(row.get(f) or payload.get(f) or source.get(f), str)
                and (row.get(f) or payload.get(f) or source.get(f))
            ),
            None,
        )
        if value:
            values[target] = value
    if not any(
        values.get(key) for key in ("videoUrl", "resourceUrl", "audioUrl")
    ) and isinstance(payload.get("iframe_url"), str):
        values["resourceUrl"] = payload["iframe_url"]
    if (
        row.get("backup_status") == "available"
        and row.get("blob_container")
        and row.get("blob_name")
    ):
        account = row.get("blob_account") or getattr(
            settings, "AZURE_STORAGE_ACCOUNT", ""
        )
        if account:
            values["uploadedFileUrl"] = (
                "https://"
                + account
                + ".blob.core.windows.net/"
                + quote(row["blob_container"], safe="")
                + "/"
                + quote(row["blob_name"], safe="/")
            )
    values["durationSeconds"] = row.get("configured_duration_seconds") or 0
    values["requiredProgressPercentage"] = 0
    return values


def quiz_definition(row, *, resolve=False):
    from learner_api.subject_content import (
        ContentUnavailable,
        material_schema,
    )
    from learner_api.subject_content import (
        quiz_definition as original_definition,
    )

    payload = row.get("material_payload") or {}
    source = row.get("source_payload") or {}
    payload = payload if isinstance(payload, dict) else {}
    source = source if isinstance(source, dict) else {}
    raw = (
        payload.get("quiz")
        if isinstance(payload.get("quiz"), dict)
        else {
            "quiz_id": payload.get("quiz_id") or source.get("quiz_id"),
            "quiz_body": payload.get("quiz_body") or source.get("quiz_body"),
            "questions": payload.get("quiz_questions") or source.get("quiz_questions"),
            "maximum_score": payload.get("quiz_maximum_score")
            or source.get("quiz_maximum_score"),
            "passing_score": payload.get("quiz_passing_score")
            or source.get("quiz_passing_score"),
            "solutions": payload.get("quiz_solutions") or source.get("quiz_solutions"),
        }
    )
    definition = original_definition(raw)
    identity = str(row.get("source_material_id") or ("activity:" + str(row["id"])))
    key = (
        "evidrise-legacy-quiz:"
        + hashlib.sha256(
            (
                str(getattr(settings, "KBC_LMS_SCHEMA_URL", ""))
                + ":"
                + identity
                + ":"
                + legacy_engine()
            ).encode()
        ).hexdigest()
    )
    if not definition or not definition["ready"]:
        definition = cache.get(key) or definition
    if (
        resolve
        and (not definition or not definition["ready"])
        and str(row.get("source_material_id") or "").isdigit()
    ):
        try:
            schema = material_schema(int(row["source_material_id"]))
            definition = original_definition(schema.get("quiz"))
            if definition and definition["ready"]:
                cache.set(key, definition, timeout=300)
        except ContentUnavailable:
            pass
    if not definition or not definition["ready"]:
        return None
    questions = []
    for index, q in enumerate(definition["questions"], 1):
        questions.append(
            {
                "id": index,
                "text": q["text"],
                "type": {
                    "multi_choice": "multiple_choice",
                    "true_or_false": "true_false",
                }.get(q["type"], q["type"]),
                "points": 1,
                "sortOrder": index,
                "imageUrl": "",
                "explanation": "",
                "answers": [
                    {
                        "id": i,
                        "text": a["text"],
                        "isCorrect": a["id"] in q["solution_ids"],
                        "sortOrder": i,
                    }
                    for i, a in enumerate(q["options"], 1)
                ],
            }
        )
    return {
        "id": definition["id"],
        "engine": legacy_engine(),
        "questions": questions,
        "original_quiz": definition,
        "passing_grade": definition["passing_percent"],
        "duration": 0,
        "time_unit": "seconds",
        "limit_attempts": False,
        "retake_after_pass": True,
        "show_correct_answer": False,
        "randomize_answers": False,
        "randomize_questions": False,
    }


def component(row, module_id, *, outline=False):
    from .live import learner_assets, quiz_image_assets

    values = material_values(row)
    activity_type = kind(row.get("source_activity_type") or row.get("material_type"))
    result = {
        "id": ACTIVITY_PREFIX + str(row["id"]),
        "module_catalogue_id": module_id,
        "week_id": week(row, module_id),
        "type": activity_type,
        "title": row.get("source_activity_title")
        or row.get("material_title")
        or "Learning activity",
        "display_order": row.get("source_position") or 0,
        "engine": "legacy",
        "settings": values,
        "assets": learner_assets(values, activity_type),
        "has_body": bool(values.get("readingContent")),
        "source_revision": revision(_json([row["id"], row["last_seen_at"], values])),
    }
    if activity_type == "quiz":
        quiz = quiz_definition(row, resolve=not outline)
        result["settings"]["linkedQuizId"] = str(quiz["id"]) if quiz else ""
        result["quiz_summary"] = (
            {"question_count": len(quiz["questions"]), "limit_attempts": False}
            if quiz
            else None
        )
        if not outline:
            result["quiz"] = quiz
            result["assets"] += quiz_image_assets(quiz)
            if quiz and quiz["original_quiz"].get("body"):
                result["settings"]["shortDescription"] = quiz["original_quiz"]["body"]
    if outline:
        result["settings"] = {
            key: value
            for key, value in values.items()
            if key in {"durationSeconds", "requiredProgressPercentage", "linkedQuizId"}
        }
    return result


def outline(conn, module_id):
    parent, rows = activities(conn, module_id)
    weeks = {}
    for row in rows:
        key = week(row, module_id)
        weeks.setdefault(
            key,
            {
                "id": key,
                "module_catalogue_id": module_id,
                "title": row.get("source_section_title") or "Course materials",
                "display_order": len(weeks),
            },
        )
    return _json(
        {
            "module": {"id": module_id, "title": parent["source_course_title"]},
            "weeks": list(weeks.values()),
            "components": [component(row, module_id, outline=True) for row in rows],
            "quizzes": [],
            "sessions": [],
            "occurrences": [],
        }
    )


def activity(conn, module_id, component_id):
    _, rows = activities(conn, module_id, component_id)
    return _json(component(rows[0], module_id))
