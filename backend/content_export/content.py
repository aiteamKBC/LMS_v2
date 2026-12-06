"""Content export reads existing curriculum only. It creates no source tables."""

import ast
import hashlib
import json
import re
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit, urlunsplit

from django.conf import settings

from .canonical import active, programme_current
from .contract import ExportError, decode_cursor, encode_cursor, revision
from .selectors import source_connection

MAX_COMPONENTS = 5000
MAX_BODY_BYTES = 1024 * 1024
NATIVE_ENGINE = "apprentice-native-v1"
CONTENT_KEYS = frozenset(
    [
        "contentStatus",
        "version",
        "completionRule",
        "completionConfirmationRequired",
        "required",
        "optional",
        "evidenceRequired",
        "downloadAllowed",
        "durationMinutes",
        "durationSeconds",
        "requiredProgressPercentage",
        "shortDescription",
        "readingContent",
        "lessonContent",
        "learningBrief",
        "postWatchTask",
        "lessonMaterialsNotes",
        "transcript",
        "speakerNotes",
        "listeningFocus",
        "reflectionPrompt",
        "reflectionQuestions",
        "reflectionQuestionCount",
        "readingReflectionPrompts",
        "learnerInstruction",
        "mainLearningOutcomes",
        "keyPoints",
        "glossaryTerms",
        "coachingPrompt",
        "assignmentBrief",
        "assignmentTopics",
        "markingRubric",
        "submissionInstructions",
        "learnerTitle",
        "isMonthlyAssignment",
        "dueTiming",
        "linkedQuizId",
        "attemptsAllowed",
        "passMarkPercentage",
        "numberOfQuestions",
        "buildMode",
        "legacySourceType",
        "sourceType",
        "recordingExpected",
        "recordingSeriesId",
        "recordingSessionNumber",
        "sessionDateTimeUtc",
        "teamsStartDateTimeUtc",
        "teamsSessionNumber",
        "sessionTimeZone",
        "teamsLiveSessionId",
        "teamsOccurrenceId",
    ]
)
ASSET_FIELDS = (
    "videoUrl",
    "podcastUrl",
    "presentationUrl",
    "uploadedFileUrl",
    "assignmentFileUrl",
    "resourceUrl",
    "readingUrl",
    "audioUrl",
    "handbookUrl",
    "source_url",
)


@lru_cache(maxsize=1)
def native_engine():
    nodes = {
        "quiz_api/grading.py": {
            "_norm",
            "_split_pair_text",
            "_looks_like_image_source",
            "_parse_image_matching_answer",
            "_pair_display_label",
            "_answer_text_by_id",
            "_grade_question",
            "_coerce_id",
            "IMAGE_MATCHING_KIND",
            "IMAGE_SOURCE_PATTERN",
        },
        "learner_api/quizzes.py": {"_scrub_answer_key"},
        "quiz_api/answer_keys.py": {
            "CHOICE_TYPES",
            "choice_label",
            "choice_key_error",
            "quiz_submission_error",
        },
    }
    parts = []
    # The grading functions live in the shared quiz_api.grading module; the
    # fingerprint must cover them or the exported engine version would not
    # change when grading does.
    for name, expected in nodes.items():
        tree = ast.parse(
            (Path(__file__).resolve().parent.parent / name).read_text(encoding="utf-8")
        )
        for node in tree.body:
            if isinstance(node, ast.FunctionDef) and node.name in expected:
                parts.append((node.name, node))
            elif isinstance(node, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id in expected for t in node.targets
            ):
                parts.append((node.targets[0].id, node))
    if {key for key, _ in parts} != set().union(*nodes.values()):
        raise ExportError("unknown_grader_engine", 503)
    digest = hashlib.sha256(
        "\n".join(
            ast.dump(node, include_attributes=False) for _, node in sorted(parts)
        ).encode()
    ).hexdigest()
    return NATIVE_ENGINE + ":" + digest


def canonical_url(value):
    if not isinstance(value, str) or len(value) > 8192:
        return ""
    parts = urlsplit(value.strip())
    if parts.username or parts.password or parts.scheme not in ("", "https"):
        return ""
    if not parts.scheme and not parts.path.startswith(
        "/curriculum_api/curriculum/uploads/"
    ):
        return ""
    from .file_references import legacy_reference

    identity = legacy_reference(value)
    if identity:
        # An Office wrapper is not the file. Keep its trusted attachment identity,
        # while removing the original player's token and other credentials.
        return (
            "https://kentbusinesscollege.org/wp-json/kbc-lms/v1/material/"
            + identity[0] + "/view?" + urlencode({"attachment_id": identity[1]})
        )
    # Signed credentials are never persisted in snapshots. Retain only stable
    # public video identities, not arbitrary provider query strings.
    keys = (
        {"v", "list"}
        if parts.hostname in {"www.youtube.com", "youtube.com", "youtu.be"}
        else {"id"}
        if parts.hostname == "drive.google.com"
        else {"h"}
        if parts.hostname in {"vimeo.com", "player.vimeo.com"}
        else set()
    )
    query = urlencode([(k, v) for k, v in parse_qsl(parts.query) if k in keys])
    if parts.hostname == "w.soundcloud.com":
        target = next((v for k, v in parse_qsl(parts.query) if k == "url"), "")
        nested = urlsplit(target)
        if (
            nested.scheme == "https"
            and nested.hostname
            in {"api.soundcloud.com", "soundcloud.com", "www.soundcloud.com"}
            and not nested.username
            and not nested.password
        ):
            query = urlencode(
                {"url": urlunsplit((nested.scheme, nested.netloc, nested.path, "", ""))}
            )
    return urlunsplit((parts.scheme, parts.netloc, parts.path, query, ""))


def assets_for(values, kind):
    found = []
    seen = set()
    candidates = [(field, values.get(field)) for field in ASSET_FIELDS]
    for field in ("componentFiles", "sourceFiles", "lessonMaterialLinks"):
        entries = values.get(field)
        if not isinstance(entries, list):
            continue
        for index, entry in enumerate(entries[:100]):
            if isinstance(entry, dict):
                for key in ("url", "fileUrl", "sourceUrl", "downloadUrl"):
                    if entry.get(key):
                        candidates.append((f"{field}.{index}.{key}", entry[key]))
                        break
    for field, value in candidates:
        uri = canonical_url(value)
        if uri and uri not in seen:
            seen.add(uri)
            extension = urlsplit(uri).path.rsplit(".", 1)[-1].lower()
            asset_kind = (
                "reading"
                if extension == "pdf"
                else "powerpoint"
                if extension in {"ppt", "pptx"}
                else "document"
                if extension in {"doc", "docx", "xls", "xlsx"}
                else "podcast"
                if extension in {"mp3", "m4a", "wav", "ogg"}
                else "video"
                if extension in {"mp4", "webm", "mov"}
                else kind
            )
            found.append(
                {
                    "id": hashlib.sha256((field + "\0" + uri).encode()).hexdigest()[
                        :24
                    ],
                    "field": field,
                    "kind": asset_kind,
                    "uri": uri,
                }
            )
    return found


def _json(value):
    return json.loads(json.dumps(value, default=str))


def load_content(config, module_id):
    if module_id not in config.modules:
        raise ExportError("outside_scope", 403)
    with source_connection() as conn:
        module = conn.execute(
            f"""SELECT m.module_catalogue_id AS id,m.title,m.description,
            m.programme_id,m.cohort_id,m.group_id,m.start_date,m.end_date,m.schedule_mode
            FROM curriculum.modules m LEFT JOIN curriculum.programmes p USING(programme_id)
            WHERE m.module_catalogue_id=%s AND {programme_current()}""",
            [module_id],
        ).fetchone()
        if not module:
            raise ExportError("module_unavailable", 404)
        weeks = list(
            conn.execute(
                f"""SELECT id, module_catalogue_id, week_number, title,
            summary, learning_outcomes, display_order, holiday_note_enabled, holiday_note
            FROM curriculum.weeks w WHERE module_catalogue_id=%s AND {active('w')} ORDER BY display_order,id LIMIT 501""",
                [module_id],
            )
        )
        components = list(
            conn.execute(
                f"""SELECT c.id,c.module_catalogue_id,c.week_id,c.type,c.title,
            c.description,c.display_order,c.reflection_required,c.workplace_evidence_required,
            tutor_validation_required,c.settings_json FROM curriculum.components c
            JOIN curriculum.weeks w ON w.id=c.week_id AND w.module_catalogue_id=c.module_catalogue_id
            WHERE c.module_catalogue_id=%s AND {active('c')} AND {active('w')}
            ORDER BY c.week_id,c.display_order,c.id LIMIT %s""",
                [module_id, MAX_COMPONENTS + 1],
            )
        )
        if len(weeks) > 500 or len(components) > MAX_COMPONENTS:
            raise ExportError("module_budget_exceeded", 413)
        week_ids = {w["id"] for w in weeks}
        if any(c["week_id"] not in week_ids for c in components):
            raise ExportError("orphan_component", 409)
        quiz_ids = sorted(
            {
                str((c["settings_json"] or {}).get("linkedQuizId"))
                for c in components
                if c["type"] == "quiz"
                and re.fullmatch(
                    r"[0-9]+", str((c["settings_json"] or {}).get("linkedQuizId", ""))
                )
            }
        )
        quizzes = (
            list(
                conn.execute(
                    """SELECT id,title,status,duration,time_unit,passing_grade,
            randomize_questions,randomize_answers,show_correct_answer,retake_after_pass,
            limit_attempts,retake_points_cut FROM curriculum.quizzes WHERE id=ANY(%s) ORDER BY id""",
                    [[int(x) for x in quiz_ids]],
                )
            )
            if quiz_ids
            else []
        )
        questions = (
            list(
                conn.execute(
                    """SELECT id,quiz_id,question_text,question_type,points,
            sort_order,explanation,image_url FROM curriculum.quiz_questions WHERE quiz_id=ANY(%s)
            AND is_archived IS NOT TRUE ORDER BY quiz_id,sort_order,id LIMIT 10001""",
                    [[int(x) for x in quiz_ids]],
                )
            )
            if quiz_ids
            else []
        )
        if len(questions) > 10000:
            raise ExportError("quiz_budget_exceeded", 413)
        answers = (
            list(
                conn.execute(
                    """SELECT id,question_id,answer_text,is_correct,sort_order
            FROM curriculum.quiz_answers WHERE question_id=ANY(%s) ORDER BY question_id,sort_order,id LIMIT 50001""",
                    [[q["id"] for q in questions]],
                )
            )
            if questions
            else []
        )
        if len(answers) > 50000:
            raise ExportError("quiz_budget_exceeded", 413)
        sessions = list(
            conn.execute(
                """SELECT id,module_catalogue_id,start_datetime,timezone,
            duration_minutes,status FROM curriculum.live_sessions WHERE module_catalogue_id=%s
            ORDER BY id LIMIT 1001""",
                [module_id],
            )
        )
        if len(sessions) > 1000:
            raise ExportError("schedule_budget_exceeded", 413)
        occurrences = (
            list(
                conn.execute(
                    """SELECT id,live_session_id,session_number,scheduled_start,
            scheduled_end,status FROM curriculum.live_session_occurrences WHERE live_session_id=ANY(%s)
            ORDER BY live_session_id,session_number,id LIMIT 10001""",
                    [[s["id"] for s in sessions]],
                )
            )
            if sessions
            else []
        )
        if len(occurrences) > 10000:
            raise ExportError("schedule_budget_exceeded", 413)
    by_question = {}
    for answer in answers:
        by_question.setdefault(answer["question_id"], []).append(
            {
                "id": answer["id"],
                "text": answer["answer_text"],
                "isCorrect": answer["is_correct"],
                "sortOrder": answer["sort_order"],
            }
        )
    by_quiz = {}
    for question in questions:
        by_quiz.setdefault(question["quiz_id"], []).append(
            {
                "id": question["id"],
                "text": question["question_text"],
                "type": question["question_type"],
                "points": question["points"],
                "sortOrder": question["sort_order"],
                "explanation": question["explanation"],
                "imageUrl": canonical_url(question["image_url"]),
                "answers": by_question.get(question["id"], []),
            }
        )
    for quiz in quizzes:
        quiz["engine"] = native_engine()
        quiz["questions"] = by_quiz.get(quiz["id"], [])
    for component in components:
        values = component.pop("settings_json") or {}
        component["settings"] = {k: v for k, v in values.items() if k in CONTENT_KEYS}
        component["assets"] = assets_for(values, component["type"])
        component["engine"] = (
            "native" if not values.get("legacySourceType") else "legacy"
        )
    return _json(
        {
            "module": module,
            "weeks": weeks,
            "components": components,
            "quizzes": quizzes,
            "sessions": sessions,
            "occurrences": occurrences,
        }
    )


def content_page(config, module_id, page_size=25, cursor=""):
    if not 1 <= page_size <= 100:
        raise ExportError("invalid_page_size")
    state = decode_cursor(config, cursor, "content") if cursor else None
    if state and state.get("module_id") != module_id:
        raise ExportError("invalid_cursor")
    bundle = load_content(config, module_id)
    fingerprint = revision(bundle)
    if state and state.get("revision") != fingerprint:
        raise ExportError("snapshot_changed", 409)
    records = [
        {"entity_type": "module", "external_id": module_id, "payload": bundle["module"]}
    ]
    for kind in ("weeks", "components", "quizzes", "sessions", "occurrences"):
        records += [
            {
                "entity_type": kind[:-1] if kind != "quizzes" else "quiz",
                "external_id": str(row["id"]),
                "payload": row,
            }
            for row in bundle[kind]
        ]
    after = state.get("after", 0) if state else 0
    as_of = state["as_of"] if state else datetime.now(UTC).isoformat()
    page = []
    size = 0
    for item in records[after : after + page_size]:
        item_size = len(json.dumps(item).encode())
        if item_size > MAX_BODY_BYTES:
            raise ExportError("entity_budget_exceeded", 413)
        if page and size + item_size > MAX_BODY_BYTES:
            break
        page.append(item)
        size += item_size
    offset = after + len(page)
    complete = offset == len(records)
    return {
        "schema_version": "1",
        "source_id": config.source_id,
        "module_id": module_id,
        "snapshot_id": fingerprint,
        "source_as_of": as_of,
        "items": page,
        "complete": complete,
        "next_cursor": None
        if complete
        else encode_cursor(
            config,
            {
                "module_id": module_id,
                "revision": fingerprint,
                "after": offset,
                "as_of": as_of,
            },
            "content",
        ),
        "record_count": len(records),
    }


def component_assets(config, module_id, component_id):
    if module_id not in config.modules:
        raise ExportError("outside_scope", 403)
    with source_connection() as conn:
        component = conn.execute(
            f"""SELECT c.type,c.settings_json FROM curriculum.components c
            JOIN curriculum.modules m ON m.module_catalogue_id=c.module_catalogue_id
            JOIN curriculum.weeks w ON w.id=c.week_id AND w.module_catalogue_id=m.module_catalogue_id
            LEFT JOIN curriculum.programmes p USING(programme_id)
            WHERE c.id=%s AND c.module_catalogue_id=%s AND {programme_current()}
            AND {active('c')} AND {active('w')}""",
            [component_id, module_id],
        ).fetchone()
    if not component:
        raise ExportError("asset_not_found", 404)
    return assets_for(component["settings_json"] or {}, component["type"])


def media_grant(config, module_id, component_id, asset_id):
    assets = component_assets(config, module_id, component_id)
    asset = next((a for a in assets if a["id"] == asset_id), None)
    if not asset:
        raise ExportError("asset_not_found", 404)
    return sign_asset(config, asset)


def sign_asset(config, asset):
    """Sign a resource only after a caller verifies its source relationship."""
    uri = asset["uri"]
    parts = urlsplit(uri)
    host = parts.hostname or ""
    kind = asset["kind"]
    from .file_references import grant as legacy_grant, legacy_reference

    if legacy_reference(uri):
        result = legacy_grant(uri)
        uri, kind = result["url"], result["kind"]
    elif parts.path.startswith("/curriculum_api/curriculum/uploads/") and host in (
        "",
        "lms.kentbusinesscollege.org",
        "lms.kentbusinesscollege.net",
    ):
        from curriculum_api import upload_storage

        name = unquote(parts.path.split("/uploads/", 1)[1])
        if any(x in {".", ".."} for x in name.split("/")) or "\\" in name:
            raise ExportError("invalid_asset", 400)
        from learner_api.evidence_storage import get_read_sas

        if not upload_storage.azure_enabled():
            raise ExportError("asset_unavailable", 503)
        prefix = "curriculum_component_uploads/"
        blob = name.removeprefix(prefix)
        from .file_recoveries import resolve

        blob = resolve(blob)
        uri = (
            blob
            if blob.startswith("https://")
            else get_read_sas(upload_storage.container_name(), blob, ttl_minutes=5)
        )
    elif host.endswith(".blob.core.windows.net"):
        from learner_api.material_storage import read_url

        account = host.split(".")[0]
        path = unquote(parts.path.lstrip("/")).split("/", 1)
        if len(path) != 2:
            raise ExportError("invalid_asset", 400)
        from types import SimpleNamespace

        signing_settings = SimpleNamespace(
            **{
                key: getattr(settings, key, "")
                for key in (
                    "AZURE_STORAGE_ACCOUNT",
                    "AZURE_STORAGE_KEY",
                    "AZURE_MATERIALS_STORAGE_ACCOUNT",
                    "AZURE_MATERIALS_STORAGE_KEY",
                )
            },
            AZURE_MATERIALS_SAS_TTL_MINUTES=5,
        )
        try:
            uri = read_url(
                {
                    "material_blob_account": account,
                    "material_blob_container": path[0],
                    "material_blob_name": path[1],
                },
                signing_settings,
            )
        except ValueError:
            raise ExportError("asset_unavailable", 503) from None
    elif host in {
        "kentbusinesscollege.org",
        "www.kentbusinesscollege.org",
    } and parts.path.startswith("/wp-content/uploads/"):
        # Public college resources are already approved curriculum assets.
        pass
    elif (
        asset["kind"] == "image"
        and host in {"lms.kentbusinesscollege.org", "lms.kentbusinesscollege.net"}
        and parts.path.startswith("/static/")
    ):
        pass
    elif (
        asset["kind"] == "external_link"
        and parts.scheme == "https"
        and not parts.username
        and not parts.password
    ):
        # A source-authored web reference is opened by the learner, never fetched
        # or signed by this service. It confers no source account/session access.
        pass
    elif host not in {
        "youtube.com",
        "www.youtube.com",
        "youtu.be",
        "vimeo.com",
        "player.vimeo.com",
        "drive.google.com",
        "open.spotify.com",
        "w.soundcloud.com",
    }:
        # Unknown/private providers require an explicit signer; never downgrade
        # them to public, stale signed links or an arbitrary URL fetch.
        raise ExportError("unsupported_media_provider", 422)
    if not uri:
        raise ExportError("asset_unavailable", 503)
    return {
        "schema_version": "1",
        "source_id": config.source_id,
        "url": uri,
        "kind": kind,
        "expires_at": (datetime.now(UTC) + timedelta(minutes=5)).isoformat(),
    }
