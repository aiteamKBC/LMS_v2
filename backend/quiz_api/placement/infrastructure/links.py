"""Stored quiz placements: course (module) links and component links.

Moved from quiz_api/views.py unchanged.
"""
import json

from curriculum_api import schema_gate as curriculum_schema_gate
from django.db import connection
from quiz_api.placement.domain.placement_values import _settings_link
from quiz_api.placement.infrastructure.curriculum_schema import (
    _curriculum_column_type,
    _curriculum_table_exists,
    _curriculum_table_name,
)


def _ensure_quiz_course_links_table():
    """Verify the quiz->course link table. Read-only; the migration owns it."""
    curriculum_schema_gate.require_tables('quiz_course_links')


def _ensure_quiz_component_links_table():
    """Verify the quiz->component link table. Read-only; the migration owns it."""
    curriculum_schema_gate.require_tables('quiz_component_links')


def _quiz_course_link_ids(quiz_id):
    return [row["moduleCatalogueId"] for row in _quiz_course_link_rows(quiz_id)]


def _quiz_course_link_rows(quiz_id):
    if not _curriculum_table_exists("quiz_course_links"):
        return []
    _ensure_quiz_course_links_table()
    with connection.cursor() as cursor:
        cursor.execute(
            "select module_catalogue_id, coalesce(week_id, '') from curriculum.quiz_course_links where quiz_id = %s order by module_catalogue_id",
            [quiz_id],
        )
        return [
            {
                "moduleCatalogueId": str(row[0] or "").strip(),
                "weekId": str(row[1] or "").strip(),
            }
            for row in cursor.fetchall()
            if str(row[0] or "").strip()
        ]


def _quiz_component_link_ids(quiz_id):
    _ensure_quiz_component_links_table()
    with connection.cursor() as cursor:
        cursor.execute(
            "select component_id from curriculum.quiz_component_links where quiz_id = %s order by component_id",
            [quiz_id],
        )
        return [row[0] for row in cursor.fetchall()]


def _quiz_component_links(table):
    """(component id, linked quiz id, selected group names) for every quiz and
    checkpoint component of a curriculum table, for the quiz list counts.

    With a json/jsonb settings column Postgres extracts the two keys, so the
    rest of each component's settings (which can be large) is never sent to
    or parsed by Python. That parsing made the quiz list slow (GET
    /quiz_api/quizzes/: p95 8.5 s with 50 ms of database time, 1-5 Dec 2026).
    Text columns keep the Python parsing.
    """
    table_sql = _curriculum_table_name(table)
    data_type = _curriculum_column_type(table, "settings_json")
    is_quiz = "lower(coalesce(type, '')) in ('quiz', 'checkpoint')"
    with connection.cursor() as cursor:
        if data_type in ("json", "jsonb"):
            # Only JSON objects can hold a link, exactly as before: Django's
            # cursor returns json/jsonb as text, and a JSON string or array
            # never parsed to a dict.
            cursor.execute(
                f"""
                select id, coalesce(settings_json->>'linkedQuizId', ''),
                       settings_json->'selectedGroupNames'
                from {table_sql}
                where {is_quiz} and {data_type}_typeof(settings_json) = 'object'
                """
            )
            for component_id, linked_quiz_id, raw_groups in cursor.fetchall():
                if isinstance(raw_groups, str):
                    try:
                        raw_groups = json.loads(raw_groups)
                    except json.JSONDecodeError:
                        raw_groups = None
                yield component_id, str(linked_quiz_id or "").strip(), raw_groups
            return
        cursor.execute(f"select id, settings_json from {table_sql} where {is_quiz}")
        for component_id, settings_json in cursor.fetchall():
            link = _settings_link(settings_json)
            if link is not None:
                yield (component_id, *link)
