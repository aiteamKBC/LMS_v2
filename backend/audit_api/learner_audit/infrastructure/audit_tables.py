"""The audit tables, their columns, and the learner-match SQL.

Moved from audit_api/views.py unchanged.
"""
from audit_api.learner_audit.domain.value_parsing import _json_safe
from django.db import DatabaseError


AUDIT_SCHEMA = "Audit"
MAIN_TABLE = "Aptem_LMS_matching"
SIGNOFF_TABLE = "monthly_audit_signoffs"
STUDENT_SOURCE_DATA_COLUMN = "Learner_source_data"
TEST_RECORD_FILTER_SQL = """
not (
    coalesce("Learner_name", '') ilike '%%(test)%%'
    or coalesce("Programme_name", '') ilike '%%(test)%%'
    or coalesce("Learner_name", '') ~* '(^|[^a-z])test([^a-z]|$)'
)
"""


def _rows_from_cursor(cur):
    columns = [col[0] for col in cur.description]
    return [
        {column: _json_safe(value) for column, value in zip(columns, row)}
        for row in cur.fetchall()
    ]


def _quote_column(column):
    return '"' + column.replace('"', '""') + '"'


def _first_column(columns, candidates):
    for candidate in candidates:
        if candidate in columns:
            return candidate
    lower_map = {str(column).lower(): column for column in columns}
    for candidate in candidates:
        match = lower_map.get(str(candidate).lower())
        if match:
            return match
    return None


def _audit_table_exists(cur, table_name):
    cur.execute(
        """
        select 1
        from information_schema.tables
        where table_schema = %s and table_name = %s
        limit 1
        """,
        [AUDIT_SCHEMA, table_name],
    )
    return bool(cur.fetchone())


def _audit_table_columns(cur, table_name):
    cur.execute(
        """
        select column_name
        from information_schema.columns
        where table_schema = %s and table_name = %s
        """,
        [AUDIT_SCHEMA, table_name],
    )
    return {row[0] for row in cur.fetchall()}


def _can_use_learner_match(cur):
    if not _audit_table_exists(cur, "learner_match"):
        return False
    columns = _audit_table_columns(cur, "learner_match")
    return "programme_structure" in columns and bool(_first_column(columns, ("aptem_id", "Learner_ID", "learner_id")))


def _require_learner_match(cur):
    if not _can_use_learner_match(cur):
        raise DatabaseError("Audit.learner_match.programme_structure is required for learner audit reports.")


def _learner_match_select_sql(include_structure=True):
    structure_column = "programme_structure" if include_structure else "null::json as programme_structure"
    return f"""
        aptem_id as "Learner_ID",
        learner_name as "Learner_name",
        (programme_structure::jsonb ->> 'programme') as "Programme_name",
        null::numeric as "Completed_OTJH",
        null::integer as aptem_component_count,
        false as has_aptem_data,
        (programme_structure is not null) as has_lms_data,
        null::json as "Aptem_components",
        null::json as "LMS_modules_details",
        ''::text as "LMS_Summary",
        ''::text as "Quiz_summary",
        learner_email,
        lms_id,
        {structure_column}
    """


def _learner_match_test_filter_sql():
    return """
    not (
        coalesce(learner_name, '') ilike '%%(test)%%'
        or coalesce(programme_structure::jsonb ->> 'programme', '') ilike '%%(test)%%'
        or coalesce(learner_name, '') ~* '(^|[^a-z])test([^a-z]|$)'
    )
    """
