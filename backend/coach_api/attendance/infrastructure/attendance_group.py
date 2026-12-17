"""Bulk evidence loading for the compact Students table; no writes or Graph calls."""
from collections import defaultdict

from django.db import connections

from learner_api import attendance_lectures as canonical
from learner_api.attendance import fetch_kbc_attendance_rows_bulk
from learner_api.student_activity_access import student_activity_available
from learner_api.attendance_confirmation import EVENT
from learner_api.alternative_recovery import (
    ALTERNATIVE_METHOD,
    alternative_occurrence_id,
    completed_alternatives_by_occurrence,
)
from learner_api.recorded_attendance import saved_delivery_modes
from curriculum_api.models import LiveSessionAbsence
from coach_api.models import CoachAttendanceSourceAdjustment, CoachAbsenceReport, CoachManualAttendance
from coach_api.attendance.infrastructure.bulk_register import register_rows


def compact_recent(contract):
    # The canonical contract already filters eligibility and orders by instant,
    # including deterministic same-day occurrence ordering.
    return [{'date': row['sessionDate'], 'status': row['status']}
            for row in contract['recentAttendance'][:4]]


def group_contracts(profiles):
    sources = {profile._caseload_source.id: profile._caseload_source for profile in profiles
               if getattr(profile, '_caseload_source', None) is not None}
    if not sources:
        return {}
    source_ids = list(sources)
    profile_ids = [profile.id for profile in profiles]
    source_id_by_profile_id = {
        profile.id: profile._caseload_source.id
        for profile in profiles
        if getattr(profile, '_caseload_source', None) is not None
    }
    records, scheduled, confirmations, targets, completed, manuals, adjustments = (
        defaultdict(list), defaultdict(list), defaultdict(dict), defaultdict(dict),
        defaultdict(set), defaultdict(list), defaultdict(dict))

    # One KBC read, including duplicate Aptem identities without dropping rows.
    aptem_sources = defaultdict(list)
    for source in sources.values():
        if student_activity_available(getattr(source, 'aptem_id', None)):
            aptem_sources[str(source.aptem_id).strip()].append(source)
    identities = [{'aptem_id': key, 'learner_id': rows[0].id,
                   'learner_name': rows[0].username or '', 'learner_email': rows[0].email or ''}
                  for key, rows in aptem_sources.items()]
    by_representative = {rows[0].id: rows for rows in aptem_sources.values()}
    for row in fetch_kbc_attendance_rows_bulk(identities):
        for source in by_representative[row['learner_id']]:
            records[source.id].append({**row, 'learner_id': source.id,
                'learner_name': source.username or '', 'learner_email': source.email or '',
                'source': 'kbc-attendance'})
    # The normalized learner register is the canonical bulk Teams projection.
    # Re-reading provider reports here repeated the same identity, roster and
    # occurrence queries once for the register and again for parallel recovery.
    # Saved outcomes are still merged into the complete authored schedule below,
    # so future/unmarked history remains visible.
    saved_records = register_rows(profiles)
    for profile in profiles:
        source = getattr(profile, '_caseload_source', None)
        if source is None:
            continue
        for row in saved_records.get(str(profile.id), []):
            records[source.id].append({
                **row,
                'source': 'live-register',
                'learner_id': source.id,
                'enrolment_id': source.id,
                'learner_name': source.username or '',
                'learner_email': source.email or '',
            })

    # Current schedule eligibility comes only from normalized plan ownership,
    # expanded across source IDs. The attendance predicate remains scoped to
    # each email; stale enrolment JSON cannot grant or deny a session.
    assignment_sql = '''WITH source AS (
        SELECT id, lower(btrim("Email")) AS email
        FROM enrolment."Created_users" WHERE id=ANY(%s)
    ), assigned AS (
        SELECT source.id, source.email, m.curriculum_module_id
        FROM source JOIN "Learner".learners l ON l.enrolment_id=source.id
        JOIN "Learner".learner_training_plan_modules m ON m.learner_id=l.id AND m.retired_at IS NULL
    ), eligible AS (
        SELECT DISTINCT assigned.id, assigned.email, cm.module_catalogue_id
        FROM assigned JOIN curriculum.modules cm ON cm.module_catalogue_id=assigned.curriculum_module_id
        WHERE lower(btrim(coalesce(cm.status, 'active'))) NOT IN ('inactive', 'archived')
          AND coalesce(assigned.email,'')<>''
    ) '''
    native_sql = canonical.NATIVE_OCCURRENCES_SQL.replace(
        'SELECT o.id AS session_id', 'SELECT eligible.id AS enrolment_id,o.id AS session_id').replace(
        'lower(btrim(a.email))=%s', 'lower(btrim(a.email))=eligible.email').replace(
        'WHERE s.module_catalogue_id=ANY(%s)',
        'JOIN eligible ON eligible.module_catalogue_id=s.module_catalogue_id WHERE true')
    with connections['enrolment'].cursor() as cur:
        cur.execute(assignment_sql + native_sql, [source_ids])
        for row in canonical.dict_rows(cur):
            scheduled[row['enrolment_id']].append(row)
        cur.execute('''SELECT l.enrolment_id,p.time_tracking_session_ref AS lecture_id,
            p.claimed_seconds AS seconds,p.submitted_at,p.time_tracking_calculation AS details
            FROM "Learner".learner_progress_entries p
            JOIN "Learner".learners l ON l.id=p.learner_id
            WHERE l.enrolment_id=ANY(%s) AND p.kind='activity_event' AND p.feed_kind=%s
            ORDER BY p.id''', [source_ids, EVENT])
        for row in canonical.dict_rows(cur):
            confirmations[row['enrolment_id']][row['lecture_id']] = row
    occurrence_ids = {
        str(row.get('attendance_source_occurrence_id') or row.get('occurrence_id') or row.get('session_id'))
        for rows in scheduled.values() for row in rows
        if row.get('attendance_source_occurrence_id') or row.get('occurrence_id') or row.get('session_id')
    }
    parallel_alternatives = completed_alternatives_by_occurrence(occurrence_ids)
    recorded_modes = saved_delivery_modes(source_ids)
    for report in CoachAbsenceReport.objects.filter(
            learner_profile_id__in=profile_ids, status=CoachAbsenceReport.STATUS_APPROVED,
            recovery_method=ALTERNATIVE_METHOD):
        source_id = source_id_by_profile_id.get(report.learner_profile_id)
        if source_id is not None:
            targets[source_id][str(report.attendance_id)] = alternative_occurrence_id(report.catchup_event_key)
    for learner_id, occurrence_id in LiveSessionAbsence.objects.filter(
            source_learner_id__in=source_ids, recovery_method='catch-up',
            recovery_status=LiveSessionAbsence.RECOVERY_COMPLETED).values_list('source_learner_id', 'occurrence_id'):
        completed[learner_id].add(occurrence_id)
    for row in CoachManualAttendance.objects.filter(learner_profile_id__in=profile_ids):
        manuals[row.learner_profile_id].append(row)
    for row in CoachAttendanceSourceAdjustment.objects.filter(learner_profile_id__in=profile_ids):
        adjustments[row.learner_profile_id][(row.source, row.source_id)] = row

    result = {}
    for profile in profiles:
        source = getattr(profile, '_caseload_source', None)
        if source is None:
            continue
        unique = {}
        for row in records[source.id]:
            key = (row['source'], str(row.get('occurrence_id') or row.get('session_id')))
            if key not in unique or row['attendance_status'] in {'present', 'late'}:
                unique[key] = row
        register = canonical.lecture_register(source, learner_profile_id=profile.id,
            records=list(unique.values()), preloaded={
                'scheduled': canonical.normalize_native_occurrences(source, scheduled[source.id]),
                'confirmations': confirmations[source.id], 'targets': targets[source.id],
                'completed': completed[source.id], 'adjustments': adjustments[profile.id],
                'parallel_alternatives': parallel_alternatives,
                'parallel_evidence': records[source.id],
                'parallel_assigned': {
                    str(row.get('module_catalogue_id')) for row in scheduled[source.id]
                    if row.get('module_catalogue_id')
                },
            }, recorded_mode=recorded_modes.get(source.id, 'live'))
        result[str(profile.id)] = canonical.attendance_read_contract(source,
            learner_profile_id=profile.id, register=register, manual_rows=manuals[profile.id], compact=True)
    return result
