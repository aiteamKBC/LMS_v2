"""Programmes a quiz can be placed in: authoring catalogue and training-plan lookups.

Moved from quiz_api/views.py unchanged; logs on the views channel as before.
"""
import logging

from curriculum_api.canonical_read_sql import current_status_sql
from django.db import DatabaseError, connection
from quiz_api.placement.domain.placement_values import (
    _is_int_like,
    _is_placeholder_training_value,
    _program_candidates,
)
from quiz_api.placement.infrastructure.curriculum_schema import (
    _curriculum_column_exists,
    _curriculum_table_exists,
    _curriculum_table_name,
)

logger = logging.getLogger('quiz_api.views')


def _match_programme_catalogue_id(programme, module, title, supplied_id=None):
    supplied_text = str(supplied_id or "").strip()
    if supplied_text and not _is_int_like(supplied_text):
        return supplied_text

    modules_table = "modules"
    if not modules_table or not _curriculum_column_exists(modules_table, "programme_id"):
        return supplied_text or programme or ""

    candidates = _program_candidates(programme)
    if supplied_text and _is_int_like(supplied_text):
        legacy_name = _training_plan_programme_for_id(supplied_text)
        if legacy_name:
            candidates.extend(_program_candidates(legacy_name))
    candidates = list(dict.fromkeys(candidates))
    module_text = module or ""
    title_text = title or ""

    try:
        with connection.cursor() as cursor:
            programme_clauses = []
            params = []
            for candidate in candidates:
                programme_clauses.append(
                    "(lower(m.programme_id) = lower(%s) "
                    "or lower(p.name) = lower(%s) "
                    "or lower(%s) like lower(p.name) || ' %%')"
                )
                params.extend([candidate, candidate, candidate])

            where_programme = f"and ({' or '.join(programme_clauses)})" if programme_clauses else ""
            title_order_sql = (
                """
                case
                  when lower(m.title) = lower(%s) then 0
                  when lower(%s) like ('%%' || lower(m.title) || '%%') then 1
                  when lower(%s) like ('%%' || lower(m.title) || '%%') then 2
                  else 3
                end,
                length(m.title) desc,
                """
                if _curriculum_column_exists(modules_table, "title")
                else ""
            )
            timestamp_order_sql = ""
            if _curriculum_column_exists(modules_table, "updated_at"):
                timestamp_order_sql += "m.updated_at desc nulls last,"
            if _curriculum_column_exists(modules_table, "created_at"):
                timestamp_order_sql += "m.created_at desc nulls last,"
            cursor.execute(
                f"""
                select m.programme_id
                from {_curriculum_table_name(modules_table)} m
                join curriculum.programmes p on p.programme_id = m.programme_id
                where coalesce(trim(m.programme_id), '') <> ''
                  and {current_status_sql('m')}
                  {where_programme}
                order by
                  {title_order_sql}
                  {timestamp_order_sql}
                  m.programme_id
                limit 1
                """,
                [*params, *([module_text, module_text, title_text] if title_order_sql else [])],
            )
            row = cursor.fetchone()
            return row[0] if row else (supplied_text or "")
    except DatabaseError:
        logger.exception("quiz_api _match_programme_catalogue_id: database read failed")
        raise


def _training_plan_programme_for_id(plan_id):
    """Legacy programme name for a numeric Training_plan id; "" once that table is gone."""
    if not plan_id or not _is_int_like(plan_id):
        return ""
    if not _curriculum_table_exists("Training_plan"):
        return ""
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                'select "Program" from curriculum."Training_plan" where id = %s limit 1',
                [plan_id],
            )
            row = cursor.fetchone()
            return row[0] if row else ""
    except Exception:
        return ""


def _authoring_programmes():
    modules_table = "modules"
    if not modules_table or not _curriculum_column_exists(modules_table, "programme_id"):
        return []

    try:
        with connection.cursor() as cursor:
            cursor.execute(
                f"""
                select
                  m.programme_id,
                  p.name as programme_name,
                  count(*) as rows_count
                from {_curriculum_table_name(modules_table)} m
                join curriculum.programmes p on p.programme_id = m.programme_id
                where coalesce(trim(m.programme_id), '') <> ''
                  and {current_status_sql('m')}
                group by m.programme_id, p.name
                order by p.name, m.programme_id
                """
            )
            programmes = []
            for programme_id, programme_name, rows_count in cursor.fetchall():
                name = programme_name or programme_id
                if _is_placeholder_training_value(name):
                    continue
                programmes.append({
                    "id": programme_id,
                    "name": name,
                    "trainingPlanRows": rows_count,
                    "moduleCount": rows_count,
                })
            return programmes
    except DatabaseError:
        logger.exception("quiz_api _authoring_programmes: database read failed")
        raise


def _authoring_programme_map(programme_ids):
    ids = [str(programme_id or "").strip() for programme_id in programme_ids if str(programme_id or "").strip()]
    if not ids:
        return {}

    modules_table = "modules"
    if not modules_table or not _curriculum_column_exists(modules_table, "programme_id"):
        return {}

    try:
        with connection.cursor() as cursor:
            placeholders = ", ".join(["%s"] * len(ids))
            cursor.execute(
                f"""
                select p.programme_id, p.name as programme_name
                from curriculum.programmes p
                where p.programme_id in ({placeholders})
                """,
                ids,
            )
            return {programme_id: (programme_name or programme_id) for programme_id, programme_name in cursor.fetchall()}
    except DatabaseError:
        logger.exception("quiz_api _authoring_programme_map: database read failed")
        raise


def _training_plan_programmes():
    """Programmes offered to the question bank, from the authoring modules."""
    return _authoring_programmes()
