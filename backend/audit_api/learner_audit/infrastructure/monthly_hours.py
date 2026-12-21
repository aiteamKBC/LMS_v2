"""Read the stored monthly hours for one learner or many.

Moved from audit_api/views.py unchanged.
"""
from audit_api.db_source import resolve
from audit_api.learner_audit.domain.item_normalisation import _parse_monthly_hours_map
from audit_api.learner_audit.domain.value_parsing import _text
from audit_api.learner_audit.infrastructure.audit_tables import (
    _first_column,
    _quote_column,
    _rows_from_cursor,
)
from django.db import DatabaseError, connections


MONTHLY_HOURS_SCHEMA = "fetching_evidence"
MONTHLY_HOURS_TABLE = "learner_hours_monthly"


def _fetch_monthly_hours_for_ids(learner_ids):
    ids = sorted({str(learner_id) for learner_id in learner_ids if learner_id not in (None, "")})
    if not ids:
        return {}
    try:
        with connections[resolve("enrolment")].cursor() as cur:
            cur.execute(
                """
                select column_name
                from information_schema.columns
                where table_schema = %s and table_name = %s
                """,
                [MONTHLY_HOURS_SCHEMA, MONTHLY_HOURS_TABLE],
            )
            columns = {row["column_name"] for row in _rows_from_cursor(cur)}
            learner_column = _first_column(columns, ("learner_id", "Learner_ID", "aptem_id", "ID"))
            if not learner_column or "planned_hours_monthly" not in columns or "completed_hours_monthly" not in columns:
                return {}
            cur.execute(
                f"""
                select {_quote_column(learner_column)}::text as learner_id,
                       planned_hours_monthly,
                       completed_hours_monthly
                from {MONTHLY_HOURS_SCHEMA}.{MONTHLY_HOURS_TABLE}
                where {_quote_column(learner_column)}::text = any(%s)
                """,
                [ids],
            )
            grouped = {}
            for row in _rows_from_cursor(cur):
                learner_key = _text(row.get("learner_id"))
                if not learner_key:
                    continue
                grouped[learner_key] = {
                    "planned": _parse_monthly_hours_map(row.get("planned_hours_monthly")),
                    "completed": _parse_monthly_hours_map(row.get("completed_hours_monthly")),
                }
            return grouped
    except (KeyError, DatabaseError):
        return {}


def _fetch_monthly_hours(learner_id):
    return _fetch_monthly_hours_for_ids([learner_id]).get(str(learner_id), {"planned": {}, "completed": {}})
