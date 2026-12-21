"""The audit-copy activity create/delete overlay table and its learner lookup.

Moved from audit_api/learner_match_ledger_views.py unchanged.
"""
from audit_api.db_source import resolve
from audit_api.match_ledger.infrastructure.ledger_source import CONN
from django.db import connections


def _ensure_activity_overlay_table(cur):
    cur.execute(
        '''
        create table if not exists "Audit".activity_overrides (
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
    cur.execute('''alter table "Audit".activity_overrides add column if not exists source_payload jsonb''')
    # Upgrade an early overlay table whose operation check pre-dated date
    # replacement. The DO block is a no-op after the constraint is current.
    cur.execute(
        '''
        do $$
        begin
            if exists (
                select 1 from pg_constraint
                where conname = 'activity_overrides_operation_check'
                  and pg_get_constraintdef(oid) not like '%replaced%'
            ) then
                alter table "Audit".activity_overrides drop constraint activity_overrides_operation_check;
                alter table "Audit".activity_overrides add constraint activity_overrides_operation_check
                    check (operation in ('created', 'deleted', 'replaced'));
            end if;
        end $$
        '''
    )


def _overlay_learner(aptem_id):
    """Resolve a writable audit learner without the legacy PCP-only filter.

    The journal reads the expanded live multi-programme cohort, while
    ``_load_rows`` intentionally remains restricted to the original Project
    Controls report.  Overlay writes therefore validate directly against the
    shared ``Audit.learner_match`` source by Aptem ID.  This keeps the legacy
    report endpoints unchanged while allowing create/date-replace/delete for
    every learner that the expanded audit workspace can surface.
    """
    with connections[resolve(CONN)].cursor() as cur:
        cur.execute(
            '''
            select learner_name
            from "Audit".learner_match
            where aptem_id = %s
            limit 1
            ''',
            [aptem_id],
        )
        row = cur.fetchone()
    if not row:
        return None
    return {"aptem_id": aptem_id, "name": row[0] or f"Learner {aptem_id}"}
