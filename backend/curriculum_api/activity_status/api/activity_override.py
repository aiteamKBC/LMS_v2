"""Change one learner activity's displayed status: resolve the learner, module and
component from the module roster, then save the override with its audit row and refresh
the curriculum cache.
"""
import json
from config.working_hours import UK
from datetime import datetime, timezone
from old_otjh.service import ServiceError

from curriculum_api import curriculum_names, schema_gate
from curriculum_api.activity_status.application.activity_dates import interval, require_open_month
from curriculum_api.activity_status.application.activity_facts import allowed, facts
from curriculum_api.activity_status.domain.activity_values import encode
from curriculum_api.activity_status.infrastructure.activity_store import (
    TABLES,
    load_records,
    lock,
    query,
    table,
)
from curriculum_api.attendance.infrastructure import learner_activity_attendance as attendance
from django.db import transaction
from learner_api.current_learning import source_payload_metadata


def resolve(account, module_id, learner_id, component_id, *, lock_parents=False):
    from curriculum_api.catalogue.infrastructure import lifecycle_runtime
    from curriculum_api.directory.api import roster_composition
    learners = roster_composition.assigned_learners_for_scope('module', module_id, '')
    if not any(str(row['id']) == str(learner_id) for row in learners):
        raise ServiceError('Learner is not assigned to this module.', 'not_found', 404)
    owners = query(f'SELECT * FROM {table("learners")} WHERE id=%s', [learner_id])
    # allowed() matches a tutor by the module's tutor email, read from the tutor record.
    modules = curriculum_names.attach('modules', query(f'SELECT * FROM {table("modules", "curriculum")} WHERE module_catalogue_id=%s', [module_id]))
    components = query(f'SELECT * FROM {table("components", "curriculum")} WHERE id=%s AND module_catalogue_id=%s'
                       + (lock() if lock_parents else ''), [component_id, module_id])
    if not owners or not modules or not components or any(lifecycle_runtime.curriculum_row_effectively_deleted(row) for row in [modules[0], components[0]]):
        raise ServiceError('Activity not found.', 'not_found', 404)
    owner = owners[0]
    # The route and both display tables identify the canonical learner. Never
    # resolve that identity backwards through a redundant enrolment column.
    if not query(f'SELECT id FROM {table("Login_accounts", "login")} WHERE id=%s', [account.id]):
        raise ServiceError('The acting account no longer exists.', 'actor_not_found', 409)
    if not allowed(account, owner, modules[0]):
        raise ServiceError('You do not own this learner or module.', 'forbidden', 403)
    return owner, modules[0], components[0]


def save(account, module_id, learner_id, component_id, payload):
    schema_gate.require_tables(*TABLES)
    status = payload.get('displayStatus')
    if status not in {'completed', 'not_started'}:
        raise ServiceError('Choose Completed or Not Started.')
    if type(payload.get('expectedRevision')) is not int or not isinstance(payload.get('snapshotHash'), str):
        raise ServiceError('Reload the activity before changing its status.', 'record_changed', 409)
    mode = payload.get('timeEntryMode', 'timestamp')
    reason = f'Staff set displayed status to Completed with {mode} time entry.' if status == 'completed' else 'Staff set displayed status to Not Started; activity hours and progress retained.'
    with transaction.atomic():
        owner, module, component = resolve(account, module_id, learner_id, component_id)
        # Compatibility only: both display tables still require enrolment_id,
        # and the existing time-entry workflow shares the enrolment month lock.
        # Always derive it from the canonical learner, never an old override.
        if not owner.get('enrolment_id'):
            raise ServiceError('Learner identity needs review.', 'identity_review_required', 409)
        # Shared with Monthly Log signing; protects an empty destination month.
        query(f'SELECT id FROM {table("Created_users", "enrolment")} WHERE id=%s{lock()}', [owner['enrolment_id']])
        query(f'SELECT id FROM {table("learners")} WHERE id=%s{lock()}', [learner_id])
        # Reread membership/ownership after the learner lock; prevent a component
        # moving to another module until the override and audit have committed.
        owner, module, component = resolve(account, module_id, learner_id, component_id, lock_parents=True)
        if not owner.get('enrolment_id'):
            raise ServiceError('Learner identity needs review.', 'identity_review_required', 409)
        is_attendance = attendance.is_attendance(component)
        if not is_attendance and 'attendanceMode' in payload:
            raise ServiceError('Attendance choices apply only to a lecture activity.')
        records = query(f'''SELECT * FROM {table('learner_progress_entries')}
            WHERE learner_id=%s AND coalesce(curriculum_component_fk,nullif(trim(curriculum_component_ref),''),nullif(trim(component_ref),''))=%s
              AND deleted_at IS NULL AND coalesce(kind,'') <> 'activity_event' ORDER BY id{lock()}''', [learner_id, component_id])
        rows = query(f'''SELECT * FROM {table(TABLES[0], 'curriculum')}
            WHERE learner_id=%s AND module_id=%s AND component_id=%s{lock()}''', [learner_id, module_id, component_id])
        override = rows[0] if rows else None
        state = facts(records, override)
        if state['revision'] != payload['expectedRevision'] or state['snapshotHash'] != payload['snapshotHash']:
            raise ServiceError('Activity changed. Reload before saving.', 'record_changed', 409)
        before = {'override': override, 'progress': records}
        lecture = None
        if status == 'completed':
            if is_attendance:
                choice = payload.get('attendanceMode')
                if choice not in {'attended', 'recording'}:
                    raise ServiceError('Choose Attended or Watched recording.')
                lecture = attendance.context(component, attendance.occurrences(query, module_id, table))
                if lecture.get('unresolved'):
                    raise ServiceError('The lecture occurrence needs review.', 'source_review_required', 409)
                if not lecture.get('date'):
                    previous_dates = {source_payload_metadata(row.get('source_payload')).get('staff_time_entry', {}).get('lecture_date') for row in records}
                    previous_dates.discard(None)
                    if len(previous_dates) > 1:
                        raise ServiceError('The original lecture date needs review.', 'ambiguous_activity', 409)
                    lecture['date'] = next(iter(previous_dates), None)
                if lecture.get('endsAt') and lecture['endsAt'] > datetime.now(timezone.utc):
                    raise ServiceError('Attendance or recording can be confirmed only after the lecture has ended.')
                if choice == 'attended':
                    lecture_date = lecture.get('date') or payload.get('activityDate')
                    if lecture.get('date') and payload.get('activityDate') != lecture['date']:
                        raise ServiceError('Attendance must use the original lecture date.')
                    payload = {**payload, 'durationSeconds': attendance.ATTENDED_SECONDS,
                               'timeEntryMode': 'input', 'activityDate': lecture_date}
                    payload.pop('startedAt', None)
                    mode = 'input'
                    reason = 'Staff confirmed Attended; 2.5 lecture hours credited.'
                else:
                    reason = f'Staff confirmed Watched recording with {mode} time entry.'
            seconds, start, end, month = interval(payload, owner)
            activity_date = start.astimezone(UK).date().isoformat() if start else payload['activityDate']
            timestamp_label = 'attended' if is_attendance and choice == 'attended' else 'Input' if mode == 'input' else 'Scheduled'
            declaration = {'mode': mode, 'activity_date': activity_date}
            if is_attendance:
                lecture['date'] = lecture.get('date') or activity_date
                lecture.setdefault('lectureId', f'component:{component_id}:{lecture["date"]}')
                lecture.setdefault('sourceRef', f'staff-component:{component_id}:{lecture["date"]}')
                confirmations = attendance.confirmation_rows(query, table, owner, lecture['lectureId'], lock())
                before['attendanceConfirmations'] = confirmations
                if len(confirmations) > 1:
                    raise ServiceError('Multiple attendance confirmations require review.', 'ambiguous_activity', 409)
                if choice == 'recording' and (confirmations or attendance.has_source_presence(query, table, owner, lecture)
                        or any(source_payload_metadata(row.get('source_payload')).get('staff_time_entry', {}).get('attendance_mode') == 'attended' for row in records)):
                    raise ServiceError('Attendance is already credited. Recording hours would count the lecture twice.', 'already_attended', 409)
                if choice == 'recording' and activity_date < lecture['date']:
                    raise ServiceError('Recording learning cannot precede the original lecture date.')
                # A second component or imported allocation must not claim the
                # same occurrence. Staff confirmations are evidence only.
                other_records = query(f'''SELECT id,source_payload,time_tracking_session_ref FROM {table('learner_progress_entries')}
                    WHERE learner_id=%s AND deleted_at IS NULL AND actual_seconds>0 AND accepted IS TRUE
                    AND coalesce(curriculum_component_fk,nullif(trim(curriculum_component_ref),''),nullif(trim(component_ref),'')) IS DISTINCT FROM %s''', [learner_id, component_id])
                if any(row.get('time_tracking_session_ref') == lecture['lectureId'] or
                       source_payload_metadata(row.get('source_payload')).get('original_source_ref') == lecture['sourceRef'] or
                       source_payload_metadata(row.get('source_payload')).get('staff_time_entry', {}).get('lecture_id') == lecture['lectureId']
                       for row in other_records):
                    raise ServiceError('This lecture has another Activity Log allocation; review it before crediting hours.', 'duplicate_attendance', 409)
                declaration.update(attendance_mode=choice, lecture_id=lecture['lectureId'], lecture_date=lecture['date'])
            require_open_month(owner, month)
            from learner_api.working_hours_holidays import component_holiday_ranges
            if any(row['start'] <= activity_date <= row['end'] for row in component_holiday_ranges(component_id)):
                raise ServiceError('The selected date is a holiday.')
            selected = next((row for row in records if row['id'] == state['progressId']), None)
            if any(row.get('component_ref') and row.get('curriculum_component_ref') and row['component_ref'] != row['curriculum_component_ref'] for row in records):
                raise ServiceError('The component identity needs an Activity Log review.', 'ambiguous_activity', 409)
            if selected and selected.get('reporting_month') and selected['reporting_month'] != month:
                raise ServiceError('Changing the Activity Log month requires a separate review.', 'month_change', 409)
            durable = [row for row in records if row.get('actual_seconds') is not None and row.get('accepted') is True]
            if len(durable) > 1:
                raise ServiceError('Multiple recorded allocations require a separate Activity Log review.', 'ambiguous_activity', 409)
            overlap = query(f'''SELECT id FROM {table('learner_progress_entries')}
                WHERE learner_id=%s AND deleted_at IS NULL AND coalesce(curriculum_component_fk,nullif(trim(curriculum_component_ref),''),nullif(trim(component_ref),'')) IS DISTINCT FROM %s
                AND reporting_started_at < %s AND reporting_ended_at > %s LIMIT 1''', [learner_id, component_id, end, start]) if start else []
            if overlap:
                raise ServiceError('This time overlaps another recorded activity.', 'time_overlap', 409)
            if selected:
                original_payload = selected.get('source_payload')
                if isinstance(original_payload, str):
                    original_payload = json.loads(original_payload)
                if original_payload is not None and not isinstance(original_payload, dict):
                    raise ServiceError('The source metadata needs an Activity Log review.', 'source_review_required', 409)
                source_payload = {**(original_payload or {}), 'staff_time_entry': declaration}
                query(f'''UPDATE {table('learner_progress_entries')}
                    SET actual_seconds=%s,actual_basis='staff:module-progress',
                        reporting_started_at=%s,reporting_ended_at=%s,reporting_month=%s,
                        reporting_timestamp_label=%s,source_payload=%s,accepted=CASE WHEN %s THEN true ELSE accepted END,
                        curriculum_component_fk=%s,ssot_updated_at=CURRENT_TIMESTAMP
                    WHERE id=%s AND learner_id=%s AND coalesce(curriculum_component_fk,nullif(trim(curriculum_component_ref),''),nullif(trim(component_ref),''))=%s AND deleted_at IS NULL''',
                    [seconds, start, end, month, timestamp_label, encode(source_payload), is_attendance, component['id'],
                     selected['id'], learner_id, component_id])
            else:
                # Staff-declared hours are labelled, not a quiz attempt/mark or
                # manufactured evidence. No KSB links or reward hooks are fired.
                query(f'''INSERT INTO {table('learner_progress_entries')}
                    (learner_id,enrolment_id,entry_order,kind,module_ref,module_title,week_ref,
                    component_ref,component_title,component_type,expected_otjh,actual_seconds,
                    actual_basis,reporting_started_at,reporting_ended_at,reporting_month,
                    reporting_timestamp_label,source_system,canonical_activity_key,component_link_source,
                    component_link_status,accepted,source_payload,curriculum_component_fk)
                    SELECT %s,%s,coalesce(max(entry_order),0)+1,'staff_hours',%s,%s,%s,%s,%s,%s,%s,%s,
                        'staff:module-progress',%s,%s,%s,%s,'staff',%s,'direct','resolved_to_current_component',true,%s,%s
                    FROM {table('learner_progress_entries')} WHERE learner_id=%s''',
                    [learner_id, owner['enrolment_id'], module_id, module.get('title') or '', component.get('week_id'), component_id,
                     component.get('title') or '', component['type'], component.get('expected_otjh'), seconds, start, end, month,
                     timestamp_label, f'staff:{learner_id}:{module_id}:{component_id}', encode({'staff_time_entry': declaration}),
                     component['id'], learner_id])
            if is_attendance and choice == 'attended':
                attendance.save_confirmation(query, table, owner, component, module, lecture, encode)
        elif any(key in payload for key in ('durationSeconds', 'startedAt', 'activityDate', 'timeEntryMode', 'attendanceMode')):
            raise ServiceError('Not Started changes display status only.')
        revision = state['revision'] + 1
        query(f'''INSERT INTO {table(TABLES[0], 'curriculum')}
            (learner_id,enrolment_id,module_id,component_id,display_status,revision,actor_id,reason)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
            ON CONFLICT (learner_id,module_id,component_id) DO UPDATE SET
                enrolment_id=excluded.enrolment_id,
                display_status=excluded.display_status,revision=excluded.revision,actor_id=excluded.actor_id,
                reason=excluded.reason,updated_at=CURRENT_TIMESTAMP''',
            [learner_id, owner['enrolment_id'], module_id, component_id, status, revision, account.id, reason])
        after_records = load_records([learner_id], [component_id])
        after_override = query(f'''SELECT * FROM {table(TABLES[0], 'curriculum')}
            WHERE learner_id=%s AND module_id=%s AND component_id=%s''', [learner_id, module_id, component_id])[0]
        after = {'override': after_override, 'progress': after_records}
        if lecture:
            after['attendanceConfirmations'] = attendance.confirmation_rows(query, table, owner, lecture['lectureId'])
        query(f'''INSERT INTO {table(TABLES[1], 'curriculum')}
            (learner_id,enrolment_id,module_id,component_id,revision,actor_id,reason,before_snapshot,after_snapshot)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
            [learner_id, owner['enrolment_id'], module_id, component_id, revision, account.id, reason,
             encode(before), encode(after)])
        result = facts(after_records, after_override)
        from curriculum_api.catalogue.api import cache_lifecycle
        cache_lifecycle.invalidate_curriculum_cache()
    return result
