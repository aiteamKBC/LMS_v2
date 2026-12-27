"""Dedicated read-only connection; never calls schema/bootstrap/learner helpers."""

import json
from contextlib import contextmanager

import psycopg
from django.conf import settings
from psycopg.adapt import AdaptersMap
from psycopg.rows import dict_row
from psycopg.types.json import JsonbLoader, JsonLoader

from .contract import ExportError, revision


@contextmanager
def source_connection():
    db = settings.DATABASES["default"]
    if db["ENGINE"] != "django.db.backends.postgresql":
        raise ExportError("source_database_unavailable", 503)
    # PgBouncer rejects startup statement_timeout. Use the direct endpoint and
    # an independent transaction so request middleware cannot weaken read-only.
    host = (
        db["HOST"].replace("-pooler", "")
        if db["HOST"].endswith(".neon.tech")
        else db["HOST"]
    )
    # learner_api.ready() installs global text loaders for Django JSONField.
    # This standalone SQL adapter needs parsed objects, in its own context only.
    context = AdaptersMap(psycopg.adapters)
    context.register_loader("json", JsonLoader)
    context.register_loader("jsonb", JsonbLoader)
    with psycopg.connect(
        host=host,
        port=db.get("PORT") or 5432,
        dbname=db["NAME"],
        user=db["USER"],
        password=db["PASSWORD"],
        sslmode=db.get("OPTIONS", {}).get("sslmode", "require"),
        connect_timeout=10,
        row_factory=dict_row,
        context=context,
        options="-c default_transaction_read_only=on -c statement_timeout=10000",
    ) as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        yield conn


MODULE_FIELDS = """module_catalogue_id, programme_id, cohort_id, group_id, title,
    start_date, end_date, schedule_mode, deleted_at, is_programme_deleted"""


def inventory(config):
    """Three bounded statements; fingerprints cover child edits and hard deletes.

    Inventory is deliberately a discovery contract, not a full learning export.
    It transfers no component settings, media URLs, quiz answers or student rows.
    """
    with source_connection() as conn:
        modules = list(
            conn.execute(
                f"SELECT {MODULE_FIELDS} FROM curriculum.modules WHERE module_catalogue_id=ANY(%s) ORDER BY module_catalogue_id",
                [list(config.modules)],
            )
        )
        weeks = {
            r["module_catalogue_id"]: r
            for r in conn.execute(
                """
            SELECT module_catalogue_id, count(*) FILTER (WHERE deleted_at IS NULL
                AND is_programme_deleted IS NOT TRUE AND lower(trim(coalesce(library_state,''))) <> 'library') AS count,
                md5(string_agg(md5(to_jsonb(w)::text), '' ORDER BY id)) AS fingerprint
            FROM curriculum.weeks w WHERE module_catalogue_id=ANY(%s) GROUP BY module_catalogue_id
            """,
                [list(config.modules)],
            )
        }
        components = {
            r["module_catalogue_id"]: r
            for r in conn.execute(
                """
            SELECT module_catalogue_id, count(*) FILTER (WHERE deleted_at IS NULL
                AND is_programme_deleted IS NOT TRUE AND lower(trim(coalesce(library_state,''))) <> 'library') AS count,
                coalesce(array_agg(DISTINCT type ORDER BY type) FILTER (WHERE deleted_at IS NULL
                AND is_programme_deleted IS NOT TRUE AND lower(trim(coalesce(library_state,''))) <> 'library'), '{}') AS types,
                md5(string_agg(md5(to_jsonb(c)::text), '' ORDER BY id)) AS fingerprint
            FROM curriculum.components c WHERE module_catalogue_id=ANY(%s) GROUP BY module_catalogue_id
            """,
                [list(config.modules)],
            )
        }
        quizzes = {
            r["module_catalogue_id"]: r["fingerprint"]
            for r in conn.execute(
                """
            WITH linked AS (SELECT DISTINCT module_catalogue_id, settings_json->>'linkedQuizId' AS quiz_id
                FROM curriculum.components WHERE module_catalogue_id=ANY(%s)
                AND deleted_at IS NULL AND is_programme_deleted IS NOT TRUE AND type='quiz')
            SELECT l.module_catalogue_id, md5(string_agg(md5(to_jsonb(q)::text || coalesce((
                SELECT md5(string_agg(md5(to_jsonb(qq)::text || coalesce((
                    SELECT md5(string_agg(md5(to_jsonb(a)::text),'' ORDER BY a.id))
                    FROM curriculum.quiz_answers a WHERE a.question_id=qq.id),'')),'' ORDER BY qq.id))
                FROM curriculum.quiz_questions qq WHERE qq.quiz_id=q.id),'')),'' ORDER BY q.id)) AS fingerprint
            FROM linked l JOIN curriculum.quizzes q ON q.id::text=l.quiz_id GROUP BY l.module_catalogue_id
            """,
                [list(config.modules)],
            )
        }
        schedules = {
            r["module_catalogue_id"]: r["fingerprint"]
            for r in conn.execute(
                """
            SELECT s.module_catalogue_id, md5(string_agg(md5(jsonb_build_object('id',s.id,
                'start',s.start_datetime,'timezone',s.timezone,'duration',s.duration_minutes,'status',s.status,
                'occurrences',coalesce((SELECT md5(string_agg(jsonb_build_object('id',o.id,
                    'number',o.session_number,'start',o.scheduled_start,'end',o.scheduled_end,'status',o.status)::text,
                    '' ORDER BY o.id)) FROM curriculum.live_session_occurrences o WHERE o.live_session_id=s.id),''))::text),'' ORDER BY s.id)) AS fingerprint
            FROM curriculum.live_sessions s WHERE s.module_catalogue_id=ANY(%s) GROUP BY s.module_catalogue_id
            """,
                [list(config.modules)],
            )
        }
    items = []
    from .content import native_engine

    engine = native_engine()
    for module in modules:
        key = module["module_catalogue_id"]
        week = weeks.get(key, {})
        component = components.get(key, {})
        payload = json.loads(json.dumps(module, default=str))
        payload.pop("module_catalogue_id")
        deleted = bool(
            payload.pop("deleted_at") or payload.pop("is_programme_deleted", False)
        )
        payload.pop("is_programme_deleted", None)
        payload.update(
            week_count=week.get("count", 0),
            component_count=component.get("count", 0),
            component_types=component.get("types", []),
        )
        fingerprint = revision(
            [
                payload,
                week.get("fingerprint"),
                component.get("fingerprint"),
                quizzes.get(key),
                schedules.get(key),
                engine,
                "asset-identity-v3",
            ]
        )
        items.append(
            {
                "external_id": key,
                "entity_type": "module",
                "op": "delete" if deleted else "upsert",
                "revision": fingerprint,
                "payload": None if deleted else payload,
            }
        )
    present = {item["external_id"] for item in items}
    items.extend(
        {
            "external_id": key,
            "entity_type": "module",
            "op": "delete",
            "revision": "missing",
            "payload": None,
        }
        for key in config.modules
        if key not in present
    )
    return sorted(items, key=lambda item: item["external_id"])
