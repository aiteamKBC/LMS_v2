"""Propose actual and/or planned hours for one learner-month as pending revisions;
nothing is written to the journal rows here.
"""
from __future__ import annotations

from decimal import Decimal

from audit_api.activity_journal.domain.journal_values import (
    ELIGIBLE_CATEGORIES,
    FIELD_ACTUAL,
    FIELD_BOTH,
    FIELD_PLANNED,
    MAX_JOURNAL_HOURS,
    MODE_FIXED,
    MODE_SPREAD,
    PLANNED_BASIS_LMS_SHARE,
    _fingerprint,
    _reference_seconds,
    _same,
    is_reading_only,
    planned_allocation,
    planned_share,
    row_offset_minutes,
    validate_fields,
    validate_offset_minutes,
    validate_offset_mode,
)
from audit_api.activity_journal.infrastructure.journal_reads import (
    JOURNAL_REVISION,
    learner_hour_context,
    lms_components,
    lms_planned_hours,
    require_writable_month,
    scope_rows,
)
from audit_api.actual_hours import rules


def calculate(cursor, *, learner_id: int, aptem_id: int, month: str, actor,
              offset_minutes: int = 0, offset_mode: str = MODE_SPREAD,
              fields: str = FIELD_BOTH) -> dict:
    """Propose hours for one learner-month.

    ``fields`` chooses what this run works out: ``actual``, ``planned`` or
    ``both``. The two are independent — calculating one never discards a pending
    proposal for the other; the row's pending proposal is re-issued carrying
    both, and the previous one is kept as ``superseded`` history.
    """
    fields = validate_fields(fields)
    offset_mode = validate_offset_mode(offset_mode)
    offset_minutes = validate_offset_minutes(offset_minutes)
    wants_actual = fields in (FIELD_BOTH, FIELD_ACTUAL)
    wants_planned = fields in (FIELD_BOTH, FIELD_PLANNED)

    require_writable_month(cursor, learner_id, month)
    rows = scope_rows(cursor, learner_id, month)
    summary = {
        "fields": fields,
        "offset_mode": offset_mode,
        "offset_minutes": offset_minutes if offset_mode == MODE_FIXED else None,
        "offsets_used": {},
        "rows_in_month": len(rows),
        "eligible": 0,
        "proposals_created": 0,
        "already_pending": 0,
        "already_matching": 0,
        "superseded": 0,
        "skipped": 0,
        "skipped_reasons": {},
        "excluded_categories": 0,
        "actual_set": 0,
        "planned_set": 0,
        "planned_note": "",
    }

    hour_context = learner_hour_context(cursor, aptem_id)
    summary["learner_planned_hours"] = (
        str(hour_context["planned_hours"])
        if hour_context and hour_context["planned_hours"] is not None else None
    )
    summary["learner_target_hours"] = (
        str(hour_context["target_hours"])
        if hour_context and hour_context["target_hours"] is not None else None
    )
    summary["learner_completed_hours"] = (
        str(hour_context["completed_hours"])
        if hour_context and hour_context["completed_hours"] is not None else None
    )
    component_allocation_available = bool(
        hour_context and hour_context["component_allocation_available"]
    )
    summary["component_allocation_available"] = component_allocation_available

    # Allocate only preserved component evidence. The canonical learner total
    # is shown separately and is never divided into fabricated components.
    if wants_planned and component_allocation_available:
        lms_total, lms_component_count = lms_planned_hours(cursor, aptem_id, month)
        component_names = lms_components(cursor, aptem_id, month)
    else:
        lms_total, lms_component_count, component_names = Decimal("0"), 0, []
    reading_only_ids = [row["id"] for row in rows if is_reading_only(row)]
    planned_each = (planned_share(lms_total, len(reading_only_ids))
                    if component_allocation_available else None)
    planned_by_row = (planned_allocation(lms_total, reading_only_ids)
                      if wants_planned and component_allocation_available else {})
    summary["lms_planned_hours"] = str(lms_total) if component_allocation_available else None
    summary["lms_components"] = lms_component_count
    summary["lms_component_names"] = component_names
    summary["reading_only_rows"] = len(reading_only_ids)
    summary["planned_each"] = str(planned_each) if planned_each is not None else None
    if wants_planned:
        if not component_allocation_available:
            summary["planned_note"] = (
                "Component-level planned-hour allocation is unavailable; "
                "learner totals remain authoritative and were not distributed."
            )
        elif planned_each is None:
            if not lms_component_count:
                summary["planned_note"] = "Aptem has no LMS component for this month."
            elif not reading_only_ids:
                summary["planned_note"] = "This month has no reading-only activities."
        elif planned_each > MAX_JOURNAL_HOURS:
            summary["planned_note"] = (f"{planned_each}h per row is above the 50-hour column "
                                       f"limit — planned hours were left alone.")
            planned_by_row = {}

    for row in rows:
        if row["category"] not in ELIGIBLE_CATEGORIES:
            summary["excluded_categories"] += 1
            continue
        summary["eligible"] += 1

        # --- the actual-hours side ---------------------------------------
        proposed_hours = seconds = basis = row_offset = None
        if wants_actual:
            row_offset = row_offset_minutes(row, offset_mode, offset_minutes)
            seconds, basis, reason = _reference_seconds(row, row_offset)
            if seconds is None:
                summary["skipped"] += 1
                summary["skipped_reasons"][reason] = summary["skipped_reasons"].get(reason, 0) + 1
                if not wants_planned:
                    continue
            else:
                proposed_hours = rules.seconds_to_hours(seconds)
                if proposed_hours > MAX_JOURNAL_HOURS:
                    summary["skipped"] += 1
                    summary["skipped_reasons"]["over the 50-hour column limit"] = \
                        summary["skipped_reasons"].get("over the 50-hour column limit", 0) + 1
                    proposed_hours = seconds = basis = None
                    if not wants_planned:
                        continue
            current_actual = row.get("actual_hours")
            if proposed_hours is not None and current_actual is not None \
                    and Decimal(str(current_actual)) == proposed_hours:
                proposed_hours = seconds = basis = None      # already correct

        # --- the planned-hours side ---------------------------------------
        row_planned = planned_by_row.get(row["id"]) if wants_planned else None
        current_planned = row.get("planned_hours")
        if row_planned is not None and current_planned is not None \
                and Decimal(str(current_planned)) == row_planned:
            row_planned = None                                # already correct

        # --- merge with whatever is already pending on this row ------------
        cursor.execute(
            f"""select revision_id, proposed_actual_hours,
                       round(proposed_actual_hours * 3600)::integer as proposed_seconds, basis,
                       offset_minutes, offset_mode, proposed_planned_hours
                  from {JOURNAL_REVISION}
                 where row_id = %s and learner_id = %s and status = 'pending' for update""",
            [row["id"], learner_id],
        )
        existing = cursor.fetchone()

        merged_actual, merged_seconds, merged_basis = proposed_hours, seconds, basis
        merged_offset, merged_mode = row_offset, offset_mode
        merged_planned = row_planned
        if existing:
            if merged_actual is None and not wants_actual:
                merged_actual, merged_seconds, merged_basis = existing[1], existing[2], existing[3]
                merged_offset, merged_mode = existing[4], existing[5]
            elif merged_actual is None and wants_actual and existing[1] is not None:
                # This run found nothing to change; keep what is pending.
                merged_actual, merged_seconds, merged_basis = existing[1], existing[2], existing[3]
                merged_offset, merged_mode = existing[4], existing[5]
            if merged_planned is None and not wants_planned:
                merged_planned = existing[6]
            elif merged_planned is None and wants_planned and existing[6] is not None \
                    and not planned_by_row:
                merged_planned = existing[6]

        if merged_actual is None and merged_planned is None:
            if existing is None:
                summary["already_matching"] += 1
            else:
                summary["already_pending"] += 1
            continue

        if existing:
            same_actual = _same(existing[1], merged_actual)
            same_planned = _same(existing[6], merged_planned)
            if same_actual and same_planned:
                summary["already_pending"] += 1
                continue
            cursor.execute(
                f"""update {JOURNAL_REVISION}
                       set status = 'superseded', updated_at = now()
                     where revision_id = %s and status = 'pending'""",
                [existing[0]],
            )
            summary["superseded"] += 1

        cursor.execute(
            f"""
            insert into {JOURNAL_REVISION}
                (row_id, learner_id, selected_month, category, previous_actual_hours,
                 proposed_actual_hours, basis, reference_seconds,
                 offset_minutes, offset_mode, previous_planned_hours,
                 proposed_planned_hours, planned_basis, status, proposed_by,
                 proposed_by_source, base_fingerprint, rule_version)
            values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                    'pending', %s, %s, %s, %s)
            on conflict do nothing
            """,
            [row["id"], learner_id, month, row["category"], row.get("actual_hours"),
             merged_actual, merged_basis, merged_seconds,
             merged_offset if merged_offset is not None else 0,
             merged_mode or offset_mode,
             current_planned, merged_planned,
             PLANNED_BASIS_LMS_SHARE if merged_planned is not None else None,
             actor.key, actor.source,
             _fingerprint(row, merged_seconds, merged_offset), rules.RULE_VERSION],
        )
        if cursor.rowcount:
            summary["proposals_created"] += 1
            # Count only what THIS run worked out. A value carried over from a
            # pending proposal is re-issued, not calculated again.
            if wants_actual and proposed_hours is not None:
                summary["actual_set"] += 1
            if wants_planned and row_planned is not None:
                summary["planned_set"] += 1
            if merged_offset is not None and merged_actual is not None:
                key = f"{merged_offset:+d}"
                summary["offsets_used"][key] = summary["offsets_used"].get(key, 0) + 1
        else:
            summary["already_pending"] += 1
    return summary
