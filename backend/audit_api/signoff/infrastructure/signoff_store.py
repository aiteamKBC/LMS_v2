"""Create the sign-off table once and attach stored sign-offs to an audit.

Moved from audit_api/views.py unchanged.
"""
from audit_api.learner_audit.infrastructure.audit_tables import (
    AUDIT_SCHEMA,
    SIGNOFF_TABLE,
    _rows_from_cursor,
)
from audit_api.signoff.domain.signoff_values import _signoff_row


# Set once this process has provisioned the sign-off table. The dedup DELETE
# below is a one-time migration, not a recurring repair: the table declares
# `unique (learner_id, programme_key, report_month, signer_role)`, so once it
# exists a duplicate cannot be inserted and that delete can never match a row.
# It was running -- as a full self-join over the table -- on every audit read.
_SIGNOFF_TABLE_READY = False


def _ensure_signoff_table(cur):
    """Provision the sign-off table, once per process.

    The flag is set only after every statement below succeeds, so a partial
    failure leaves it clear and the next caller retries. A schema changed by
    hand underneath a running process is not picked up until it restarts.
    """
    global _SIGNOFF_TABLE_READY
    if _SIGNOFF_TABLE_READY:
        return
    cur.execute(
        f"""
        create table if not exists "{AUDIT_SCHEMA}"."{SIGNOFF_TABLE}" (
            id bigserial primary key,
            learner_id text not null,
            programme_key text not null,
            report_month text not null,
            signer_role text not null check (signer_role in ('learner', 'coach')),
            signer_name text,
            review_confirmed boolean default false,
            signature_data text,
            signed_at timestamp with time zone,
            snapshot_hash text,
            audit_version text,
            created_at timestamp with time zone default now(),
            updated_at timestamp with time zone default now(),
            unique (learner_id, programme_key, report_month, signer_role)
        )
        """
    )
    cur.execute(
        f"""
        delete from "{AUDIT_SCHEMA}"."{SIGNOFF_TABLE}" existing
        using "{AUDIT_SCHEMA}"."{SIGNOFF_TABLE}" duplicate
        where existing.learner_id = duplicate.learner_id
          and existing.programme_key = duplicate.programme_key
          and existing.report_month = duplicate.report_month
          and existing.signer_role = duplicate.signer_role
          and existing.ctid < duplicate.ctid
        """
    )
    cur.execute(
        f"""
        drop index if exists "{AUDIT_SCHEMA}"."{SIGNOFF_TABLE}_learner_id_uidx"
        """
    )
    cur.execute(
        f"""
        create unique index if not exists "{SIGNOFF_TABLE}_scope_uidx"
        on "{AUDIT_SCHEMA}"."{SIGNOFF_TABLE}"
        (learner_id, programme_key, report_month, signer_role)
        """
    )
    _SIGNOFF_TABLE_READY = True


def _attach_signoffs(cur, payload):
    _ensure_signoff_table(cur)
    learner_id = str(payload["learner"]["id"] or "")
    programme_key = payload["learner"]["programme_key"]
    month_keys = [month["month_key"] for month in payload["months"]]
    if not month_keys:
        return
    cur.execute(
        f"""
        select *
        from "{AUDIT_SCHEMA}"."{SIGNOFF_TABLE}"
        where learner_id = %s and programme_key = %s and report_month = any(%s)
        """,
        [learner_id, programme_key, month_keys],
    )
    rows = _rows_from_cursor(cur)
    by_scope = {(row["report_month"], row["signer_role"]): row for row in rows}
    for month in payload["months"]:
        month["signoffs"] = {
            "learner": _signoff_row(by_scope.get((month["month_key"], "learner")), payload["snapshot_hash"]),
            "coach": _signoff_row(by_scope.get((month["month_key"], "coach")), payload["snapshot_hash"]),
        }
    payload["signoffs"] = {month["month_key"]: month["signoffs"] for month in payload["months"]}
