"""Read assignment rows and their evidence details for one learner or many.

Moved from audit_api/views.py unchanged.
"""
import psycopg
from collections import defaultdict
from psycopg.rows import dict_row

from audit_api.db_source import resolve
from audit_api.learner_audit.domain.item_normalisation import (
    _assignment_item_rows_from_assignment_rows,
    _prepare_assignment_source_row,
)
from audit_api.learner_audit.domain.value_parsing import _json_safe, _parse_json_value, _text
from audit_api.learner_audit.infrastructure.audit_tables import (
    _first_column,
    _quote_column,
    _rows_from_cursor,
)
from audit_api.learner_audit.infrastructure.source_connections import _assignment_connection_string
from django.db import connections


def _fetch_evidence_details_for_ids(learner_ids):
    ids = sorted({_text(learner_id) for learner_id in learner_ids if learner_id not in (None, "")})
    if not ids:
        return {}
    try:
        with connections[resolve("enrolment")].cursor() as cur:
            cur.execute(
                """
                select learner_id::text,
                       evidence_id,
                       source_file_url,
                       file_blob,
                       note_blob,
                       report_blob,
                       assessment_report_url,
                       feedbacks
                from fetching_evidence.evidence_items
                where learner_id::text = any(%s)
                """,
                [ids],
            )
            grouped = defaultdict(dict)
            for row in _rows_from_cursor(cur):
                if isinstance(row.get("feedbacks"), str):
                    row["feedbacks"] = _parse_json_value(row.get("feedbacks"), "fetching_evidence.evidence_items.feedbacks", [])
                evidence_id = _text(row.get("evidence_id"))
                learner_id = _text(row.get("learner_id"))
                if learner_id and evidence_id:
                    grouped[learner_id][evidence_id] = _json_safe(row)
            return grouped
    except Exception:
        return {}


def _enrich_assignment_items_with_evidence_details(learner_id, items, details_by_learner=None):
    details = (details_by_learner or _fetch_evidence_details_for_ids([learner_id])).get(_text(learner_id), {})
    if not details:
        return items
    for item in items:
        evidence = item.get("raw", {}).get("evidence")
        if not isinstance(evidence, list):
            continue
        enriched = []
        for entry in evidence:
            if not isinstance(entry, dict):
                enriched.append(entry)
                continue
            prepared = dict(entry)
            detail = details.get(_text(prepared.get("evidence_id")))
            if detail:
                for key in ("source_file_url", "file_blob", "note_blob", "report_blob", "assessment_report_url", "feedbacks"):
                    if detail.get(key) not in (None, "", []) and prepared.get(key) in (None, "", []):
                        prepared[key] = detail.get(key)
            enriched.append(prepared)
        item["raw"]["evidence"] = _prepare_assignment_source_row({"evidence": enriched})["evidence"]
    return items


def _fetch_assignment_items(learner_id, include_evidence=True):
    """One learner's normalized assignment items. ``include_evidence=False``
    skips the evidence-detail enrichment query for callers that only need
    titles/dates/status/hours (e.g. the journal month auto-import)."""
    if learner_id in (None, ""):
        return []
    connection_string = _assignment_connection_string()
    if not connection_string:
        return _fetch_assignment_items_for_ids([learner_id], include_evidence=include_evidence).get(_text(learner_id), [])
    try:
        with psycopg.connect(connection_string, row_factory=dict_row) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    select column_name
                    from information_schema.columns
                    where table_schema = 'public' and table_name = 'assessment_fetch'
                    """
                )
                columns = {row["column_name"] for row in cur.fetchall()}
                if not columns:
                    return []
                learner_column = _first_column(columns, ("learner_id", "Learner_ID", "aptem_id", "ID"))
                assignment_column = _first_column(columns, ("assignments", "Assignments", "assignment", "evidence"))
                if not learner_column or not assignment_column:
                    return []
                date_column = _first_column(columns, ("submitted_at", "submission_date", "date", "created_at", "fetched_at"))
                order_sql = _quote_column(date_column) if date_column else _quote_column(learner_column)
                cur.execute(
                    f"""
                    select *
                    from public.assessment_fetch
                    where {_quote_column(learner_column)}::text = %s
                    order by {order_sql} nulls last
                    """,
                    [str(learner_id)],
                )
                items = _assignment_item_rows_from_assignment_rows(cur.fetchall())
                if not include_evidence:
                    return items
                return _enrich_assignment_items_with_evidence_details(learner_id, items)
    except Exception:
        return []


def _fetch_assignment_items_for_ids(learner_ids, include_evidence=True):
    ids = sorted({str(learner_id) for learner_id in learner_ids if learner_id not in (None, "")})
    if not ids:
        return {}
    connection_string = _assignment_connection_string()
    details_by_learner = _fetch_evidence_details_for_ids(ids) if include_evidence else {}
    if not connection_string:
        try:
            with connections[resolve("enrolment")].cursor() as cur:
                cur.execute(
                    """
                    select learner_id::text as learner_id, assignments
                    from fetching_evidence.assessment_fetch
                    where learner_id::text = any(%s)
                    order by learner_id::text, fetched_at nulls last
                    """,
                    [ids],
                )
                grouped = defaultdict(list)
                for row in _rows_from_cursor(cur):
                    learner_key = _text(row.get("learner_id"))
                    grouped[learner_key].extend(_assignment_item_rows_from_assignment_rows([row]))
                if include_evidence:
                    for learner_key, items in list(grouped.items()):
                        grouped[learner_key] = _enrich_assignment_items_with_evidence_details(learner_key, items, details_by_learner)
                return grouped
        except Exception:
            return {}
    try:
        with psycopg.connect(connection_string, row_factory=dict_row) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    select column_name
                    from information_schema.columns
                    where table_schema = 'public' and table_name = 'assessment_fetch'
                    """
                )
                columns = {row["column_name"] for row in cur.fetchall()}
                learner_column = _first_column(columns, ("learner_id", "Learner_ID", "aptem_id", "ID"))
                assignment_column = _first_column(columns, ("assignments", "Assignments", "assignment", "evidence"))
                if not learner_column or not assignment_column:
                    return {}
                date_column = _first_column(columns, ("submitted_at", "submission_date", "date", "created_at", "fetched_at"))
                order_sql = _quote_column(date_column) if date_column else _quote_column(learner_column)
                cur.execute(
                    f"""
                    select *
                    from public.assessment_fetch
                    where {_quote_column(learner_column)}::text = any(%s)
                    order by {_quote_column(learner_column)}::text, {order_sql} nulls last
                    """,
                    [ids],
                )
                grouped = defaultdict(list)
                for row in cur.fetchall():
                    safe_row = _json_safe(dict(row))
                    learner_key = _text(safe_row.get(learner_column))
                    if learner_key:
                        grouped[learner_key].extend(_assignment_item_rows_from_assignment_rows([safe_row]))
                if include_evidence:
                    for learner_key, items in list(grouped.items()):
                        grouped[learner_key] = _enrich_assignment_items_with_evidence_details(learner_key, items, details_by_learner)
                return grouped
    except Exception:
        return {}
