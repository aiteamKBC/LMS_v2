"""The per-learner hours override table.

Moved from manual_audit_api/match_ledger_views.py unchanged.
"""
from manual_audit_api.common import db_is_read_only


def _ensure_learner_hours_table(cur):
    if db_is_read_only(cur):
        return
    cur.execute(
        '''
        create table if not exists "Manual_audit".learner_hours_overrides (
            aptem_id bigint not null,
            period text not null default '',
            planned_hours numeric,
            actual_hours numeric,
            not_accepted_hours numeric,
            updated_by text,
            updated_at timestamp with time zone not null default now(),
            primary key (aptem_id, period)
        )
        '''
    )
    # Existing deployments predate the not-accepted column.
    cur.execute(
        'alter table "Manual_audit".learner_hours_overrides '
        'add column if not exists not_accepted_hours numeric'
    )
