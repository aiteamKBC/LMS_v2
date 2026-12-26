"""Work out what a learner activity shows: who may see and change it, the native
Input/Timer seconds a learner chose, the months whose hours are protected, the recorded
hour rows, the facts of each activity and its earlier progress.
"""
from config.working_hours import UK
from datetime import datetime
from math import isfinite

from curriculum_api.activity_status.domain.activity_values import component_reference, digest
from curriculum_api.activity_status.infrastructure.activity_store import query, table
from learner_api.active_users import _manual_claimed_seconds, _selected_timer_seconds
from learner_api.canonical_learning import allocations, counts_as_completed, input_activity_date
from learner_api.current_learning import source_payload_metadata
from learner_api.retake_timing import native_choices
from login.permissions import _accesses_of


def allowed(account, owner, module, grants=None):
    grants = _accesses_of(account) if grants is None else grants
    if grants & {'super-admin', 'curriculum'}:
        return True
    email = str(account.email or '').strip().casefold()
    return bool(email and (
        'coach' in grants and email == str(owner.get('coach_email') or '').strip().casefold()
        or 'tutor' in grants and email == str(module.get('tutor_email') or '').strip().casefold()
    ))


def selected_native_seconds(row):
    """Use an explicitly saved Input/Timer choice, as learner progress does."""
    source = str(row.get('time_tracking_source') or '').lower()
    seconds = _selected_timer_seconds(row)
    if seconds is None and (source.endswith(':input') or 'manual_input' in source) and 'import' not in source:
        seconds = _manual_claimed_seconds(row)
    return seconds if seconds is not None and isfinite(seconds) and seconds >= 0 else None


def protected_native_months(records, protected_months_for=None):
    ids = sorted({int(row['learner_id']) for row in records
                  if row.get('learner_id') is not None and row.get('actual_seconds') is None
                  and not row.get('source_system') and row.get('accepted') is True
                  and row.get('component_link_source') in {'direct', 'quiz_ref'}
                  and row.get('kind') != 'activity_event'
                  and row.get('submitted_at') and selected_native_seconds(row) is not None})
    if not ids:
        return {}
    if protected_months_for is not None:
        return protected_months_for(ids)
    from learner_api.attendance_otjh import protected_months
    return protected_months(ids, query, table)


def recorded_hour_rows(records, *, protected=None):
    """Read stored allocations, selected native time, or verified fallback time.

    Stored seconds, including zero, take priority. A native retry cannot add
    hours to a retained allocation or staff correction for the same activity.
    Keep the original rows untouched for optimistic locking and audit snapshots.
    """
    def activity_key(row):
        return (row.get('learner_id'), component_reference(row)
                or (f"quiz:{row['quiz_ref']}" if row.get('quiz_ref') else f"entry:{row['id']}"))

    allocated = {activity_key(row) for row in records if row.get('actual_seconds') is not None
                 and (row.get('accepted') is True or row.get('actual_basis') == 'staff:module-progress')}
    retained = {(row.get('learner_id'), source_payload_metadata(row.get('source_payload')).get('original_source_ref'))
                for row in records if row.get('source_system')}
    def frozen(row):
        months = (protected or {}).get(int(row.get('learner_id') or 0), {})
        if not months:
            return False
        return row.get('reporting_month') in months or any(part.get('reporting_month') in months for part in allocations(row))

    frozen_keys = {activity_key(row) for row in records if frozen(row)}
    result, pending, candidates = [], {}, []
    for row in records:
        if (row.get('actual_seconds') is not None or row.get('source_system')
                or row.get('component_link_source') not in {'direct', 'quiz_ref'}
                or row.get('accepted') is not True or row.get('kind') == 'activity_event'
                or not row.get('submitted_at')):
            result.append(row)
            continue
        key = activity_key(row)
        if key in allocated or (row.get('learner_id'), f"progress:{row['id']}") in retained:
            continue
        projected = dict(row)
        seconds = None if key in frozen_keys else selected_native_seconds(row)
        source = 'learner_progress_entries.claimed_seconds'
        if seconds is None:
            source = 'learner_progress_entries.verified_seconds'
            try:
                seconds = float(row.get('verified_seconds'))
            except (TypeError, ValueError, OverflowError):
                seconds = None
        if seconds is not None and isfinite(seconds) and seconds >= 0:
            projected.update(actual_seconds=seconds, _hours_source=source)
        if key not in frozen_keys:
            candidates.append(projected)
        previous = pending.get(key)
        if previous is None or (projected.get('actual_seconds') is not None, projected.get('actual_seconds') or 0) > (
                previous.get('actual_seconds') is not None, previous.get('actual_seconds') or 0):
            pending[key] = projected
    return native_choices(result + list(pending.values()), candidates)


def facts(records, override=None, *, hour_rows=None, completion_rows=None):
    # Hours come only from persisted fields in learner_progress_entries.
    # Multiple durable allocations still require manual review before editing.
    current = recorded_hour_rows(records) if hour_rows is None else hour_rows
    original_by_id = {row['id']: row for row in records}
    eligible = [row for row in current if row.get('accepted') is True]
    selected = max(eligible or current, key=lambda row: (
        row.get('actual_seconds') is not None, row.get('actual_seconds') or 0,
        str(row.get('submitted_at') or ''), row['id'],
    ), default=None)
    override = override or {}
    original = original_by_id.get(selected['id'], {}) if selected else {}
    input_date = input_activity_date(original)
    declaration = source_payload_metadata(original.get('source_payload')).get('staff_time_entry') or {}
    mode = 'input' if input_date or original.get('reporting_timestamp_label') == 'Input' else 'timestamp'
    recorded_start = original.get('reporting_started_at')
    if isinstance(recorded_start, str):
        recorded_start = datetime.fromisoformat(recorded_start.replace('Z', '+00:00'))
    activity_date = input_date or (recorded_start.astimezone(UK).date().isoformat() if recorded_start else None)
    return {
        'revision': override.get('revision', 0), 'snapshotHash': digest(records),
        'displayStatus': override.get('display_status'),
        'statusSource': 'manual' if override else 'calculated',
        'actualOtjh': selected['actual_seconds'] / 3600 if selected and selected.get('actual_seconds') is not None else (0 if not records else None),
        # Missing allocations do not erase hours already persisted in the ledger.
        # Keep their count separate; never substitute authored/planned time.
        'acceptedOtjh': sum((row.get('actual_seconds') or 0) / 3600 for row in eligible),
        'unallocatedAcceptedRecords': sum(row.get('actual_seconds') is None for row in eligible),
        'hoursSource': selected.get('_hours_source', 'learner_progress_entries.actual_seconds') if selected else 'learner_progress_entries.actual_seconds',
        'startedAt': original.get('reporting_started_at') if mode == 'timestamp' else None,
        'endedAt': original.get('reporting_ended_at') if mode == 'timestamp' else None,
        'timeEntryMode': mode, 'activityDate': activity_date,
        'attendanceMode': declaration.get('attendance_mode'),
        'lectureDate': declaration.get('lecture_date'),
        'progressId': selected['id'] if selected else None,
        'accepted': selected.get('accepted') if selected else None,
        'multipleRecordedAllocations': sum(row.get('actual_seconds') is not None for row in records) > 1,
        'calculatedStatus': 'completed' if any(counts_as_completed(row) for row in (records if completion_rows is None else completion_rows))
        else 'in_progress' if (records if completion_rows is None else completion_rows) else 'not_started',
    }


def earlier_progress(rows, linked_keys, *, hour_rows=None):
    """Module-tagged rows for components the module no longer has.

    A row whose canonical activity is already recorded against a current
    component is the same work and is not counted twice.
    """
    rows = [row for row in rows if not (row.get('canonical_activity_key') and row['canonical_activity_key'] in linked_keys)]
    kept_ids = {row['id'] for row in rows}
    projected = recorded_hour_rows(rows) if hour_rows is None else hour_rows
    accepted = [row for row in projected if row['id'] in kept_ids and row.get('accepted') is True]
    return {
        'earlierRecords': len(rows),
        'earlierCompleted': sum(1 for row in rows if counts_as_completed(row)),
        'earlierOtjh': sum((row.get('actual_seconds') or 0) / 3600 for row in accepted),
        'unallocatedAcceptedRecords': sum(row.get('actual_seconds') is None for row in accepted),
    }
