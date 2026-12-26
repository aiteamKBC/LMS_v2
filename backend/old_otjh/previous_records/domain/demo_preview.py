"""Opt-in, presentation-only preview values for missing hours and KSBs (?demo=1)."""
import hashlib
import re

from old_otjh.previous_records.domain.row_values import ksb_codes


def _demo_lms_rows(rows, learner, month, *, formula_note='FORMULA PREVIEW ONLY — calculated value',
                   fill_attendance_missing=False, fill_all_missing_actual=False):
    """Overlay deterministic presentation values without touching source data.

    This is deliberately opt-in (``?demo=1``) and presentation-only.  It is
    useful when reviewing the completed-row layout before the real hours/KSB
    reconciliation has been approved.  Existing non-empty values always win;
    only missing values are filled with the documented deterministic formula.
    """
    pool = ('K1', 'K2', 'S1', 'S2', 'B1', 'B2')
    result = []
    for row in rows:
        source_ref = row.get('source_ref') or f"row:{row.get('id')}"
        digest = hashlib.sha256(f"{learner.get('aptem_id')}|{month}|{source_ref}".encode()).digest()
        offset = (-15, -10, -5, 0, 5, 10, 15)[digest[0] % 7]
        category = str(row.get('category') or '').strip().lower()
        try:
            minutes = float(row.get('duration_minutes') or 29)
        except (TypeError, ValueError):
            minutes = 29
        timestamp_label = str(row.get('timestamp_label') or '').strip()
        if re.fullmatch(r'\d{2}:\d{2}:\d{2}-\d{2}:\d{2}:\d{2}', timestamp_label):
            from datetime import datetime
            start, end = timestamp_label.split('-', 1)
            try:
                elapsed = (datetime.strptime(end, '%H:%M:%S') -
                           datetime.strptime(start, '%H:%M:%S')).total_seconds()
                minutes = max(1, round(elapsed / 60))
            except ValueError:
                minutes = max(1, round(minutes + offset))
        elif category in ('reading+quiz', 'reading_quiz', 'reading'):
            # 29-minute Reading/Quiz reference on the permitted 5-minute grid.
            minutes = max(5, min(40, round((29 + offset) / 5) * 5))
        else:
            minutes = max(1, round(minutes + offset))
        formula_hours = round(minutes / 60, 4)
        pending = bool(row.get('actual_pending')) or row.get('actual_hours') is None
        projected = str(row.get('source_ref') or '').startswith('la:')
        planned_missing = row.get('planned_hours') is None or (projected and not row.get('planned_hours'))
        actual_missing = (pending or
                          (row.get('actual_hours') in (0, 0.0, '0', '0.0') and
                           (fill_all_missing_actual or row.get('accepted', True)) and
                           (fill_attendance_missing or category != 'attendance')))
        ksb_codes_value = row.get('ksb_codes') or ksb_codes(row.get('component_ksbs'))
        if not ksb_codes_value:
            start = digest[1] % len(pool)
            ksb_codes_value = [pool[(start + index) % len(pool)] for index in range(6)]
        # Preview values are visibly synthetic and always positive; they never
        # overwrite a real source value or participate in signing/finalisation.
        row = {**row, 'demo_only': True, 'ksb_codes': ksb_codes_value}
        if planned_missing:
            row['planned_hours'] = formula_hours
        if actual_missing:
            row['actual_hours'] = formula_hours
            row['actual_pending'] = False
        if actual_missing or planned_missing or not row.get('completion_note'):
            row['completion_note'] = f'{formula_note} ({offset:+d} min).'
        result.append(row)
    return result
