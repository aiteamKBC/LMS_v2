"""Add each learner activity's status, dates and hours to a module progress payload."""
from collections import defaultdict

from curriculum_api import curriculum_names, schema_gate
from curriculum_api.activity_status.application.activity_facts import (
    allowed,
    earlier_progress,
    facts,
    protected_native_months,
    recorded_hour_rows,
)
from curriculum_api.activity_status.domain.activity_values import component_reference
from curriculum_api.activity_status.infrastructure.activity_store import (
    TABLES,
    load_records,
    protected_months_reader,
    query,
    table,
)
from curriculum_api.attendance.infrastructure import learner_activity_attendance as attendance
from curriculum_api.module_progress_metrics import apply_ksb_metrics, completion_records
from django.db import connection
from learner_api.learner_coach_columns import owner_coach_sql
from login.permissions import _accesses_of


def enrich(payload, account):
    """Bounded bulk reads; no per-activity identity/permission queries."""
    schema_gate.require_tables(*TABLES)
    plan = payload['learnerActivityPlan']
    otjh_learners = payload.get('otjhAchievement', {}).get('learners', [])
    learner_ids = sorted({int(row['learnerId']) for row in plan}
                         | {int(row['learnerId']) for row in otjh_learners if str(row.get('learnerId')).isdigit()})
    component_ids = sorted({row['componentId'] for row in plan})
    current_components = set(component_ids)
    protected_months_for = protected_months_reader(learner_ids)
    records = defaultdict(list)
    earlier_rows = defaultdict(list)
    loaded_records = load_records(learner_ids, component_ids, payload['identifier'])
    for row in loaded_records:
        if component_reference(row) in current_components:
            records[(str(row['learner_id']), component_reference(row))].append(row)
        else:
            earlier_rows[str(row['learner_id'])].append(row)
    hour_rows = defaultdict(list)
    earlier_hour_rows = defaultdict(list)
    overrides = {}
    if learner_ids:
        slots = ','.join(['%s'] * len(learner_ids))
        overrides = {(str(row['learner_id']), row['component_id']): row for row in query(f'''
            SELECT * FROM {table(TABLES[0], 'curriculum')}
            WHERE learner_id IN ({slots}) AND module_id=%s''', [*learner_ids, payload['identifier']])}
    # The existing assignment roster is the membership authority. Ownership is
    # verified again on POST; this capability is only a UI hint.
    owners = {str(row['id']): row for row in query(f'''SELECT id,enrolment_id,aptem_id,learner_type,
        {owner_coach_sql('learner')} FROM {table('learners')} learner
        WHERE id IN ({','.join(['%s'] * len(learner_ids))})''', learner_ids)} if learner_ids else {}
    canonical_records = completion_records(loaded_records, owners, query, table)
    completion_by_component = defaultdict(list)
    hour_rows.clear()
    earlier_rows.clear()
    earlier_hour_rows.clear()
    for record in canonical_records:
        learner = str(record['learner_id'])
        if component_reference(record) in current_components:
            completion_by_component[(learner, component_reference(record))].append(record)
        else:
            earlier_rows[learner].append(record)
    for record in recorded_hour_rows(canonical_records, protected=protected_native_months(canonical_records, protected_months_for)):
        if component_reference(record) in current_components:
            hour_rows[(str(record['learner_id']), component_reference(record))].append(record)
        else:
            earlier_hour_rows[str(record['learner_id'])].append(record)
    from learner_api.module_hours import planned_module_sql, read_hour_records, project_module_hour_records, module_hour_summary
    modules = curriculum_names.attach('modules', query(f'SELECT m.*, {planned_module_sql()} AS component_planned_hours FROM {table("modules", "curriculum")} m WHERE module_catalogue_id=%s', [payload['identifier']]))
    module = modules[0] if modules else {}
    component_details = query(f'''SELECT c.id,c.type,c.settings_json,
        coalesce(l.quiz_id,CASE WHEN c.settings_json->>'linkedQuizId' ~ '^[0-9]+$'
            THEN (c.settings_json->>'linkedQuizId')::bigint END) AS quiz_id
        FROM {table('components', 'curriculum')} c
        LEFT JOIN {table('quiz_component_links', 'curriculum')} l ON l.component_id=c.id
        WHERE c.module_catalogue_id=%s AND c.id IN ({','.join(['%s'] * len(component_ids))})''',
        [payload['identifier'], *component_ids]) if component_ids else []
    projected_hours = project_module_hour_records(owners.values(), read_hour_records(owners.values(), query), query)
    summaries = {ident: module_hour_summary(projected_hours[int(ident)],
        {'id': payload['identifier'], 'title': module.get('title')}, component_details) for ident in owners}
    attendance_components = {}
    occurrence_rows = []
    register_attendance = {}
    if any(attendance.is_attendance(row) for row in plan):
        attendance_components = {row['id']: row for row in component_details
                                 if row['type'] in ('live_session','live-session','attendance','lecture')}
        occurrence_rows = attendance.occurrences(query, payload['identifier'], table)
        from curriculum_api.attendance.infrastructure.module_register import read_attendance
        register_attendance = read_attendance(plan, attendance_components, payload['identifier'], query, table, saved_rows=hour_rows,
                                              protected_months_for=protected_months_for)
    grants = _accesses_of(account) if account else frozenset()
    for row in plan:
        key = (str(row['learnerId']), row['componentId'])
        state = facts(records[key], overrides.get(key), hour_rows=hour_rows[key], completion_rows=completion_by_component[key])
        row['logState'] = state
        row['calculatedStatus'] = state['calculatedStatus']
        row['displayStatus'] = state['displayStatus'] or state['calculatedStatus']
        row['statusSource'] = state['statusSource']
        row['canChangeStatus'] = bool(account and allowed(account, owners.get(key[0], {}), module, grants))
        if attendance.is_attendance(row):
            row['registerAttendance'] = register_attendance[key]
            if register_attendance[key]['status'] == 'present':
                # Verified presence is a completion source, including when an
                # older display override says Not Started. Keep saved history.
                row.update(calculatedStatus='completed', displayStatus='completed',
                           statusSource='attendance_register', canChangeStatus=False)
            lecture = attendance.context(attendance_components.get(row['componentId'], {}), occurrence_rows)
            row['lectureDate'] = lecture.get('date') or state.get('lectureDate')
            if lecture.get('unresolved'):
                row['canChangeStatus'] = False
    payload['moduleProgressBasis'] = 'current_activities'
    payload['moduleProgressHoursSource'] = 'Activity Log · accepted saved or learner-selected time, with verified time as fallback; module history reported separately'
    totals = defaultdict(float)
    unallocated = defaultdict(int)
    completion = defaultdict(lambda: {'totalActivities': 0, 'completedActivities': 0, 'inProgressActivities': 0})
    linked_keys = defaultdict(set)
    for (learner, _component), rows in hour_rows.items():
        linked_keys[learner].update(row['canonical_activity_key'] for row in rows
                                   if row.get('canonical_activity_key') and row.get('accepted') is True
                                   and row.get('actual_seconds') is not None)
    for row in plan:
        learner = str(row['learnerId'])
        totals[learner] += row['logState']['acceptedOtjh']
        unallocated[learner] += row['logState']['unallocatedAcceptedRecords']
        counts = completion[learner]
        counts['totalActivities'] += 1
        if row['displayStatus'] == 'completed':
            counts['completedActivities'] += 1
        elif row['displayStatus'] == 'in_progress':
            counts['inProgressActivities'] += 1
    progress_rows = []
    for learner_id in learner_ids:
        learner = str(learner_id)
        earlier = earlier_progress(earlier_rows.get(learner, []), linked_keys[learner], hour_rows=earlier_hour_rows[learner])
        progress_rows.append({'learnerId': learner_id, **completion[learner], **earlier})
    payload['activityLogProgress'] = {
        'learners': progress_rows,
        'completedActivities': sum(row['completedActivities'] for row in progress_rows),
        'totalActivities': sum(row['totalActivities'] for row in progress_rows),
        'earlierRecords': sum(row['earlierRecords'] for row in progress_rows),
        'source': 'learner_progress_entries + curriculum.live_session_learner_attendance',
    }
    historical_by_learner = {str(row['learnerId']): row for row in progress_rows}
    hours_rows = [{
        'learnerId': row['learnerId'], 'plannedOtjh': row['plannedOtjh'],
        'achievedOtjh': totals[str(row['learnerId'])],
        'historicalOtjh': historical_by_learner.get(str(row['learnerId']), {}).get('earlierOtjh', 0),
        'historicalUnallocatedRecords': historical_by_learner.get(str(row['learnerId']), {}).get('unallocatedAcceptedRecords', 0),
        'unallocatedAcceptedRecords': unallocated[str(row['learnerId'])],
    } for row in payload.get('otjhAchievement', {}).get('learners', [])]
    payload['activityLogOtjh'] = {
        'learners': hours_rows,
        'achievedTotal': sum(row['achievedOtjh'] for row in hours_rows),
        'unallocatedAcceptedRecords': sum(row['unallocatedAcceptedRecords'] for row in hours_rows),
        'plannedTotal': sum(row['plannedOtjh'] for row in hours_rows),
        'historicalTotal': sum(row['historicalOtjh'] for row in hours_rows),
        'historicalUnallocatedRecords': sum(row['historicalUnallocatedRecords'] for row in hours_rows),
        'source': payload['moduleProgressHoursSource'],
    }
    # Keep the original ledger summary intact for existing consumers/audits.
    # The module total uses the learner's canonical Input/Timer, retake and
    # attendance rules, including accepted retained work and quiz-only saves.
    module_hours = []
    for row in hours_rows:
        summary = summaries.get(str(row['learnerId']), {})
        module_hours.append({**row, 'plannedOtjh': float(module.get('component_planned_hours') or 0),
            'achievedOtjh': summary.get('actual', 0), 'historicalOtjh': summary.get('historical', 0),
            'unallocatedAcceptedRecords': summary.get('unallocated', 0),
            'historicalUnallocatedRecords': summary.get('historical_unallocated', 0)})
    payload['moduleProgressOtjh'] = {
        **payload['activityLogOtjh'], 'learners': module_hours,
        'achievedTotal': sum(row['achievedOtjh'] for row in module_hours),
        'plannedTotal': sum(row['plannedOtjh'] for row in module_hours),
        'historicalTotal': sum(row['historicalOtjh'] for row in module_hours),
        'historicalUnallocatedRecords': sum(row['historicalUnallocatedRecords'] for row in module_hours),
        'unallocatedAcceptedRecords': sum(row['unallocatedAcceptedRecords'] for row in module_hours),
        'source': 'Accepted module time including retained activities; live attendance: 2.5 hours once per lecture, otherwise entered recording time',
    }
    apply_ksb_metrics(payload, canonical_records, query, table, connection)
