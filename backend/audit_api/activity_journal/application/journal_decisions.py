"""Approve or reject pending journal-hour revisions; an approval applies the value to
the row, and the approver must differ from the proposer.
"""
from __future__ import annotations

from audit_api.activity_journal.domain.journal_values import validate_comment
from audit_api.activity_journal.infrastructure.journal_reads import (
    JOURNAL_REVISION,
    MANUAL_ROWS,
    _dict_rows,
    require_writable_month,
    scope_rows,
)
from audit_api.actual_hours.service import ServiceError


def decide(cursor, *, learner_id: int, month: str, actor, approve: bool,
           revision_ids=None, comment=None) -> dict:
    """Approve (apply) or reject the month's pending proposals.

    The approver must differ from the proposer — checked here per revision and
    guaranteed by the table's two-person CHECK constraint.
    """
    if not getattr(actor, "may_decide", False):
        raise ServiceError("This identity may not decide proposals.",
                           status=403, code="identity_not_permitted")

    validate_comment(comment)

    # Match calculation's lock order: parent rows before pending revisions.
    # This also serializes calculate/approve races for the same learner-month.
    require_writable_month(cursor, learner_id, month)
    scope_rows(cursor, learner_id, month)

    conditions = ["learner_id = %s", "selected_month = %s", "status = 'pending'"]
    params: list = [learner_id, month]
    if revision_ids:
        conditions.append("revision_id = any(%s)")
        params.append([int(value) for value in revision_ids])

    cursor.execute(
        f"""select revision_id, row_id, proposed_actual_hours, proposed_planned_hours,
                   proposed_by
            from {JOURNAL_REVISION} where {' and '.join(conditions)}
            order by revision_id for update""",
        params,
    )
    proposals = _dict_rows(cursor)
    if not proposals:
        raise ServiceError("There is nothing pending for this learner and month.",
                           status=409, code="nothing_pending")

    two_person = getattr(actor, "enforces_two_person", True)
    own = [item for item in proposals if item["proposed_by"] == actor.key]
    if two_person and own and len(own) == len(proposals):
        raise ServiceError(
            "These proposals were made by you — a different auditor has to approve them.",
            status=403, code="self_approval",
        )

    applied = skipped_own = 0
    for proposal in proposals:
        if two_person and proposal["proposed_by"] == actor.key:
            skipped_own += 1
            continue
        if approve:
            # A planned value is only written when this proposal carries one;
            # otherwise the row keeps the planned hours it already has.
            cursor.execute(
                f"""update {MANUAL_ROWS}
                       set actual_hours = coalesce(%s, actual_hours),
                           planned_hours = coalesce(%s, planned_hours),
                           updated_by = %s, updated_at = now()
                     where id = %s and learner_id = %s and month = %s and deleted_at is null""",
                [proposal["proposed_actual_hours"], proposal["proposed_planned_hours"],
                 actor.label, proposal["row_id"], learner_id, month],
            )
            if cursor.rowcount != 1:
                raise ServiceError("A journal row changed while approving; nothing was applied.",
                                   status=409, code="stale")
        cursor.execute(
            f"""update {JOURNAL_REVISION}
                   set status = %s, decided_by = %s, decided_by_source = %s,
                       decided_at = now(), updated_at = now()
                 where revision_id = %s and status = 'pending'""",
            ["approved" if approve else "rejected", actor.key, actor.source,
             proposal["revision_id"]],
        )
        applied += 1

    return {
        "ok": True,
        "decided": applied,
        "skipped_own_proposals": skipped_own,
        "status": "approved" if approve else "rejected",
    }
