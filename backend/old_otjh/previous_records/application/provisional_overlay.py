"""Merge provisional reconstruction values into the month's rows without changing the canonical rows."""
import json

from old_otjh.previous_records.domain.row_values import _has_hours
from old_otjh.previous_records.infrastructure.provisional_reads import provisional_rows


def _apply_provisional_rows(rows, learner, month):
    records = provisional_rows(learner, month)
    if not records:
        return rows
    by_ref = {str(item.get('source_ref')): item for item in records if item.get('source_ref')}
    merged = []
    consumed = set()
    for original in rows:
        row = dict(original)
        source_ref = str(row.get('source_ref') or f"row:{row.get('id')}")
        record = by_ref.get(source_ref)
        payload = record.get('payload') if record else None
        if isinstance(payload, str):
            try:
                payload = json.loads(payload)
            except (TypeError, ValueError):
                payload = None
        raw_fields = record.get('provisional_fields') if record else []
        if isinstance(raw_fields, str):
            try:
                raw_fields = json.loads(raw_fields)
            except (TypeError, ValueError):
                raw_fields = [raw_fields]
        fields = set(raw_fields or [])
        applied = []
        if isinstance(payload, dict):
            if 'planned' in fields and (row.get('planned_hours') is None or not _has_hours(row.get('planned_hours'))):
                row['planned_hours'] = payload.get('planned_hours')
                applied.append('planned')
            if 'actual' in fields and (row.get('actual_pending') or not _has_hours(row.get('actual_hours'))):
                row['actual_hours'] = payload.get('actual_hours')
                row['actual_pending'] = False
                applied.append('actual')
            if 'ksb' in fields and not row.get('ksb_codes'):
                row['ksb_codes'] = payload.get('ksb_codes') or []
                applied.append('ksb')
        if applied:
            row['provisional'] = True
            row['provisional_fields'] = sorted(applied)
            row['provisional_source'] = 'formula_reconstruction'
            row['provisional_formula_rule'] = record.get('formula_rule')
            row['provisional_created_at'] = record.get('created_at')
            consumed.add(source_ref)
        merged.append(row)
    # Keep reconstruction rows whose source activity is no longer present in
    # the live mirror visible for review, without mutating the canonical rows.
    for record in records:
        source_ref = str(record.get('source_ref') or '')
        if source_ref in consumed or any(str(row.get('source_ref') or f"row:{row.get('id')}") == source_ref for row in merged):
            continue
        payload = record.get('payload')
        if isinstance(payload, str):
            try:
                payload = json.loads(payload)
            except (TypeError, ValueError):
                payload = None
        if not isinstance(payload, dict):
            continue
        row = dict(payload)
        row['provisional'] = True
        raw_fields = record.get('provisional_fields') or []
        if isinstance(raw_fields, str):
            try:
                raw_fields = json.loads(raw_fields)
            except (TypeError, ValueError):
                raw_fields = [raw_fields]
        row['provisional_fields'] = sorted(set(raw_fields or []))
        row['provisional_source'] = 'formula_reconstruction'
        row['provisional_formula_rule'] = record.get('formula_rule')
        row['provisional_created_at'] = record.get('created_at')
        merged.append(row)
    return merged
