"""Read KBC attendance rows for one learner or many.

Moved from audit_api/views.py unchanged.
"""
import psycopg
from collections import defaultdict
from psycopg.rows import dict_row

from audit_api.learner_audit.domain.item_normalisation import _normalize_attendance_item
from audit_api.learner_audit.domain.value_parsing import _json_safe, _text
from audit_api.learner_audit.infrastructure.source_connections import (
    _kbc_attendance_connection_string,
)


def _kbc_attendance_table(cur):
    table_name = "kbc_attendance"
    cur.execute(
        """
        select 1
        from information_schema.tables
        where table_schema = 'public' and table_name = %s
        limit 1
        """,
        (table_name,),
    )
    return table_name if cur.fetchone() else ""


def _kbc_attendance_columns(cur, table_name):
    cur.execute(
        """
        select column_name
        from information_schema.columns
        where table_schema = 'public' and table_name = %s
        """,
        (table_name,),
    )
    return {row["column_name"] for row in cur.fetchall()}


def _fetch_kbc_attendance_items(aptem_id):
    if aptem_id in (None, ""):
        return []
    connection_string = _kbc_attendance_connection_string()
    if not connection_string:
        return []
    try:
        with psycopg.connect(connection_string, row_factory=dict_row) as conn:
            with conn.cursor() as cur:
                table_name = _kbc_attendance_table(cur)
                if not table_name:
                    return []
                columns = _kbc_attendance_columns(cur, table_name)
                id_filters = []
                params = []
                if "ID" in columns:
                    id_filters.append('"ID"::text = %s')
                    params.append(str(aptem_id))
                if "aptem_id" in columns:
                    id_filters.append('aptem_id::text = %s')
                    params.append(str(aptem_id))
                if not id_filters:
                    return []
                cur.execute(
                    f"""
                    select *
                    from public.{table_name}
                    where {" or ".join(id_filters)}
                    order by {"date" if "date" in columns else '"ID"'} nulls last
                    """,
                    tuple(params),
                )
                return [
                    _normalize_attendance_item(_json_safe(dict(row)), index)
                    for index, row in enumerate(cur.fetchall())
                ]
    except Exception:
        return []


def _fetch_kbc_attendance_items_for_ids(aptem_ids):
    ids = sorted({str(aptem_id) for aptem_id in aptem_ids if aptem_id not in (None, "")})
    if not ids:
        return {}
    connection_string = _kbc_attendance_connection_string()
    if not connection_string:
        return {}
    try:
        with psycopg.connect(connection_string, row_factory=dict_row) as conn:
            with conn.cursor() as cur:
                table_name = _kbc_attendance_table(cur)
                if not table_name:
                    return {}
                columns = _kbc_attendance_columns(cur, table_name)
                id_expr = None
                if "ID" in columns:
                    id_expr = '"ID"::text'
                elif "aptem_id" in columns:
                    id_expr = "aptem_id::text"
                if not id_expr:
                    return {}
                cur.execute(
                    f"""
                    select *
                    from public.{table_name}
                    where {id_expr} = any(%s)
                    order by {id_expr}, {"date" if "date" in columns else id_expr} nulls last
                    """,
                    (ids,),
                )
                grouped = defaultdict(list)
                for index, row in enumerate(cur.fetchall()):
                    safe_row = _json_safe(dict(row))
                    learner_key = _text(safe_row.get("ID") or safe_row.get("aptem_id"))
                    if learner_key:
                        grouped[learner_key].append(_normalize_attendance_item(safe_row, index))
                return grouped
    except Exception:
        return {}
