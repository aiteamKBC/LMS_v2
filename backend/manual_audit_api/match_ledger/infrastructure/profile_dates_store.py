"""The per-learner profile-date override table, applied to a learner's delivery dates.

Moved from manual_audit_api/match_ledger_views.py unchanged.
"""
from manual_audit_api.common import db_is_read_only
from manual_audit_api.match_ledger.domain.profile_dates import _PROFILE_DATE_FIELDS


def _ensure_profile_dates_table(cur):
    if db_is_read_only(cur):
        return
    cur.execute(
        '''
        create table if not exists "Manual_audit".learner_profile_date_overrides (
            aptem_id bigint primary key,
            start_date date,
            first_evidence_date date,
            planned_end_date date,
            updated_by text,
            updated_at timestamp with time zone not null default now()
        )
        '''
    )


def _apply_profile_date_overrides(cur, aptem_id, learning_delivery):
    """Overlay any auditor-corrected dates onto the learning_delivery dict."""
    _ensure_profile_dates_table(cur)
    cur.execute(
        '''
        select start_date, first_evidence_date, planned_end_date
        from "Manual_audit".learner_profile_date_overrides where aptem_id = %s
        ''',
        [aptem_id],
    )
    row = cur.fetchone()
    if not row:
        return
    for field, value in zip(_PROFILE_DATE_FIELDS, row):
        if value is not None:
            learning_delivery[field] = value.isoformat()
            learning_delivery[f"{field}_overridden"] = True
