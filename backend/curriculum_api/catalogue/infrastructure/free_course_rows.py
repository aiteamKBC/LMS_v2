"""Canonical read access for the separated Free Course curriculum.

Free Course ownership exists only in these relations::

    free_courses -> free_course_weeks -> free_programme_components

The optional ``legacy_copied_from_week_id`` is provenance.  It is never used
to join to, or infer ownership from, the normal ``curriculum.weeks`` table.
Archived weeks/components remain stored for history but are excluded from all
current catalogue reads, including the learner's batched projection.
"""
from __future__ import annotations
from ..domain.free_course_identity import week_api_identity

import os
from django.db import DatabaseError, connection

from ... import schema_gate


FREE_COURSES_TABLE = "free_courses"
FREE_COURSE_WEEKS_TABLE = "free_course_weeks"
FREE_COMPONENTS_TABLE = "free_programme_components"

COURSE_COLUMNS = (
    "id", "course_name", "description", "display_order", "component_count",
    "total_otjh", "created_at", "updated_at", "cover_image_url", "week_count",
    "course_type", "is_for_sale", "price", "currency", "status",
)
# curriculum.free_courses.total_otjh was dropped: a course's hours are the sum
# of its weeks' total_otjh (each week's own sum of component expected_otjh).
# courses() still returns it, derived, so readers keep the same field.
DERIVED_COURSE_COLUMNS = ("total_otjh",)
WEEK_COLUMNS = (
    "id", "course_id", "display_order", "component_count", "total_otjh",
    "created_at", "updated_at", "week_number", "title", "summary",
    "learning_outcomes", "status", "holiday_note_enabled", "holiday_note",
    "legacy_copied_from_week_id",
)
COMPONENT_COLUMNS = (
    "id", "free_module_id", "programme_id", "type", "title", "description",
    "expected_otjh", "points", "reflection_required",
    "workplace_evidence_required", "tutor_validation_required", "display_order",
    "settings_json", "created_at", "updated_at",
)

TABLE_COLUMNS = {
    FREE_COURSES_TABLE: COURSE_COLUMNS,
    FREE_COURSE_WEEKS_TABLE: WEEK_COLUMNS,
    FREE_COMPONENTS_TABLE: COMPONENT_COLUMNS,
}


def _quote_ident(value):
    return '"' + str(value).replace('"', '""') + '"'


def _table_name(table):
    if connection.vendor == "postgresql":
        return f'{_quote_ident(schema_gate.CURRICULUM_SCHEMA)}.{_quote_ident(table)}'
    return _quote_ident(table)


def _rows(cursor):
    columns = [item[0] for item in cursor.description or ()]
    return [dict(zip(columns, row)) for row in cursor.fetchall()]


def _select(table, *, columns=None, clauses=(), params=(), order_by=()):
    """Select real columns from one canonical Free Course table.

    ``clauses`` and ``order_by`` are fixed internal fragments supplied only by
    the narrow selectors below.  Callers provide values separately in
    ``params``; no request value becomes SQL text.
    """
    if table not in TABLE_COLUMNS:
        raise ValueError(f"Unsupported Free Course table: {table}")
    available = set(TABLE_COLUMNS[table])
    selected = tuple(columns or TABLE_COLUMNS[table])
    unknown = [column for column in selected if column not in available]
    if unknown:
        raise ValueError(
            f"Unsupported columns for {table}: {', '.join(sorted(unknown))}"
        )

    schema_gate.require_tables(table)
    sql = (
        f"select {_select_list(table, selected)} "
        f"from {_table_name(table)}"
    )
    if table in (FREE_COURSE_WEEKS_TABLE, FREE_COMPONENTS_TABLE):
        clauses = [*clauses, '"deleted_at" is null']
    if clauses:
        sql += " where " + " and ".join(clauses)
    if order_by:
        sql += " order by " + ", ".join(_quote_ident(column) for column in order_by)
    with connection.cursor() as cursor:
        cursor.execute(sql, list(params))
        return _rows(cursor)


def linked_settings_sql(table_ref):
    """settings_json with linkedQuizId taken from the typed placement table.

    curriculum.quiz_free_component_links is the source of truth for which quiz
    a Free Course component carries; the JSON key is kept for compatibility
    only. An active placement sets the key, no active placement removes it, and
    non-object settings pass through unchanged so integrity checks still see them.
    """
    return (
        "(select case when jsonb_typeof(v.s) is distinct from 'object' then v.s "
        "when l.quiz_id is null then v.s - 'linkedQuizId' "
        "else jsonb_set(v.s, '{linkedQuizId}', to_jsonb(l.quiz_id::text)) end "
        f"from (select {table_ref}.\"settings_json\" as s) v "
        "left join curriculum.quiz_free_component_links l "
        f"on l.component_id = {table_ref}.\"id\" and l.unlinked_at is null)"
    )


def _select_list(table, columns):
    parts = []
    for column in columns:
        if (table == FREE_COMPONENTS_TABLE and column == "settings_json"
                and connection.vendor == "postgresql"):
            parts.append(f'{linked_settings_sql(_table_name(table))} as "settings_json"')
        else:
            parts.append(_quote_ident(column))
    return ", ".join(parts)


def _in_filter(column, values):
    values = list(dict.fromkeys(str(value) for value in values if value is not None and str(value)))
    if not values:
        return None, []
    placeholders = ", ".join(["%s"] * len(values))
    return f"{_quote_ident(column)} in ({placeholders})", values


def _course_week_hours(course_ids):
    """Each course's hours: the sum of its live weeks' total_otjh, in one query."""
    if not course_ids:
        return {}
    schema_gate.require_tables(FREE_COURSE_WEEKS_TABLE)
    placeholders = ", ".join(["%s"] * len(course_ids))
    with connection.cursor() as cursor:
        cursor.execute(
            f'select "course_id", coalesce(sum("total_otjh"), 0) from {_table_name(FREE_COURSE_WEEKS_TABLE)} '
            f'where "deleted_at" is null and "course_id" in ({placeholders}) group by "course_id"',
            list(course_ids),
        )
        return {str(course_id): total for course_id, total in cursor.fetchall()}


def courses(*, course_ids=None, columns=None):
    clauses, params = [], []
    if course_ids is not None:
        clause, params = _in_filter("id", course_ids)
        if clause is None:
            return []
        clauses.append(clause)
    wanted = tuple(columns or (*COURSE_COLUMNS, *DERIVED_COURSE_COLUMNS))
    derive_hours = "total_otjh" in wanted
    stored = tuple(column for column in wanted if column not in DERIVED_COURSE_COLUMNS)
    if derive_hours and "id" not in stored:
        stored = ("id", *stored)
    rows = _select(
        FREE_COURSES_TABLE,
        columns=stored,
        clauses=clauses,
        params=params,
        order_by=("display_order", "course_name", "id"),
    )
    if derive_hours:
        hours = _course_week_hours([str(row["id"]) for row in rows])
        for row in rows:
            row["total_otjh"] = hours.get(str(row["id"]), 0)
    return rows


def weeks(*, course_ids=None, week_ids=None, columns=None):
    clauses, params = [], []
    for column, values in (("course_id", course_ids), ("id", week_ids)):
        if values is None:
            continue
        clause, values = _in_filter(column, values)
        if clause is None:
            return []
        clauses.append(clause)
        params.extend(values)
    return _select(
        FREE_COURSE_WEEKS_TABLE,
        columns=columns,
        clauses=clauses,
        params=params,
        order_by=("display_order", "week_number", "id"),
    )


def components(*, week_ids=None, programme_id=None, columns=None):
    clauses, params = [], []
    if week_ids is not None:
        clause, values = _in_filter("free_module_id", week_ids)
        if clause is None:
            return []
        clauses.append(clause)
        params.extend(values)
    if programme_id is not None:
        clauses.append(f"{_quote_ident('programme_id')} = %s")
        params.append(str(programme_id))
    return _select(
        FREE_COMPONENTS_TABLE,
        columns=columns,
        clauses=clauses,
        params=params,
        order_by=("display_order", "title", "id"),
    )


def fetch_many(reads):
    """Read canonical tables together without legacy adapters or provisioning.

    Each internal read is (table, where_sql, params, order_sql, columns).
    SQL fragments are fixed by callers; all request values remain parameters.
    PostgreSQL uses the existing batching flag; other backends read sequentially.
    """
    reads = list(reads)
    if not reads:
        return []
    queries = []
    projections = []
    for table, where_sql, params, order_sql, columns in reads:
        if table not in TABLE_COLUMNS:
            raise ValueError(f"Unsupported Free Course table: {table}")
        selected = tuple(columns or TABLE_COLUMNS[table])
        ordering = tuple(part.strip() for part in order_sql.split(',') if part.strip())
        unknown = (set(selected) | set(ordering)) - set(TABLE_COLUMNS[table])
        if unknown:
            raise ValueError(f"Unsupported columns for {table}: {', '.join(sorted(unknown))}")
        derive_course_hours = table == FREE_COURSES_TABLE and "total_otjh" in selected
        stored = (tuple(column for column in selected if column not in DERIVED_COURSE_COLUMNS)
                  if derive_course_hours else selected)
        hidden_course_id = derive_course_hours and "id" not in stored
        if hidden_course_id:
            stored = ("id", *stored)
        query = f"select {_select_list(table, stored)} from {_table_name(table)}"
        clauses = [f"({where_sql})"] if where_sql else []
        if table in (FREE_COURSE_WEEKS_TABLE, FREE_COMPONENTS_TABLE):
            clauses.append('"deleted_at" is null')
        if clauses:
            query += " where " + " and ".join(clauses)
        if ordering:
            query += " order by " + ", ".join(_quote_ident(column) for column in ordering)
        queries.append((query, list(params or [])))
        projections.append((table, derive_course_hours, hidden_course_id))
    schema_gate.require_tables(*(dict.fromkeys(read[0] for read in reads)))
    batched = (len(reads) > 1 and connection.vendor == "postgresql"
               and os.environ.get('CURRICULUM_BATCHED_READS', 'true').lower() not in {'false', '0', 'no'})
    results = []
    with connection.cursor() as cursor:
        if batched:
            cursor.execute('; '.join(query for query, _params in queries),
                           [value for _query, params in queries for value in params])
            while True:
                results.append(_rows(cursor))
                if not cursor.nextset():
                    break
        else:
            for query, params in queries:
                cursor.execute(query, params)
                results.append(_rows(cursor))
    if len(results) != len(reads):
        raise DatabaseError(f"Canonical Free Course reads returned {len(results)} results for {len(reads)} reads.")
    course_ids = {
        str(row["id"])
        for index, (table, derive_course_hours, _hidden_id) in enumerate(projections)
        if table == FREE_COURSES_TABLE and derive_course_hours
        for row in results[index]
    }
    hours = _course_week_hours(sorted(course_ids))
    for index, (table, derive_course_hours, hidden_course_id) in enumerate(projections):
        if table != FREE_COURSES_TABLE or not derive_course_hours:
            continue
        for row in results[index]:
            row["total_otjh"] = hours.get(str(row["id"]), 0)
            if hidden_course_id:
                row.pop("id", None)
    return results
