"""The auditor annotation table (KSBs and planned hours per activity).

Moved from manual_audit_api/match_ledger_views.py unchanged.
"""
from manual_audit_api.common import db_is_read_only


def _ensure_annotation_table(cur):
    if db_is_read_only(cur):
        return
    cur.execute(
        '''
        create table if not exists "Manual_audit".activity_annotations (
            component_id text primary key,
            planned_hours numeric,
            mapped_ksbs text,
            updated_by text,
            updated_at timestamp with time zone default now()
        )
        '''
    )


def _annotation_payload(row):
    if not row:
        return {"planned_hours": None, "mapped_ksbs": None, "updated_by": None, "updated_at": None}
    component_id, planned_hours, mapped_ksbs, updated_by, updated_at = row
    return {
        "component_id": component_id,
        "planned_hours": float(planned_hours) if planned_hours is not None else None,
        "mapped_ksbs": mapped_ksbs,
        "updated_by": updated_by,
        "updated_at": updated_at.isoformat() if updated_at else None,
    }
