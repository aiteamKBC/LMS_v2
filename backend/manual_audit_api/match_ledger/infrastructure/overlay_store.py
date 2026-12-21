"""The activity overlay table and its learner lookup.

Moved from manual_audit_api/match_ledger_views.py unchanged.
"""
from audit_api.learner_exclusions import is_excluded_learner

from django.db import connections
from manual_audit_api.common import CONN, db_is_read_only


def _ensure_activity_overlay_table(cur):
    if db_is_read_only(cur):
        return
    cur.execute(
        '''
        create table if not exists "Manual_audit".activity_overrides (
            aptem_id bigint not null,
            activity_id text not null,
            operation text not null check (operation in ('created', 'deleted', 'replaced')),
            payload jsonb not null,
            source_payload jsonb,
            updated_by text,
            created_at timestamp with time zone not null default now(),
            updated_at timestamp with time zone not null default now(),
            primary key (aptem_id, activity_id)
        )
        '''
    )


def _overlay_learner(aptem_id):
    """Resolve a writable learner from the Manual_audit mirror by Aptem ID."""
    with connections[CONN].cursor() as cur:
        cur.execute(
            '''
            select learner_name
            from "Manual_audit".learners
            where aptem_id = %s
            limit 1
            ''',
            [aptem_id],
        )
        row = cur.fetchone()
    if not row:
        return None
    if is_excluded_learner(aptem_id, row[0]):
        return None
    return {"aptem_id": aptem_id, "name": row[0] or f"Learner {aptem_id}"}
