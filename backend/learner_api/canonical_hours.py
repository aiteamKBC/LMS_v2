"""Small read-only supplement to stored-hour aggregates for current LMS saves."""
from .current_learning import merge_submissions, project_current


def stored_overall_allocation(record):
    """Validate persisted seconds and original allocations without repairing them.

    Returns (seconds, month/seconds pairs, issue). This is deliberately opt-in:
    monthly readers and their existing calculation/signature rules are unchanged.
    Segment totals are allocations of the ledger amount, never extra awards.
    """
    import re
    from decimal import Decimal, InvalidOperation

    def seconds(value):
        if value is None or isinstance(value, bool):
            raise ValueError('unknown_duration' if value is None else 'invalid_duration')
        try:
            number = Decimal(str(value))
        except (InvalidOperation, ValueError):
            raise ValueError('invalid_duration') from None
        if not number.is_finite() or number < 0 or number != number.to_integral_value():
            raise ValueError('invalid_duration')
        return number

    def month(value):
        return isinstance(value, str) and bool(re.fullmatch(r'[0-9]{4}-(0[1-9]|1[0-2])', value)) and not value.startswith('0000')

    try:
        total = seconds(record.get('actual_seconds'))
    except ValueError as error:
        return None, [], str(error)
    segments = record.get('segments') or []
    if segments:
        parts, seen = [], set()
        for segment in segments:
            if segment.get('learner_id') != record['learner_id'] or segment.get('progress_id') != record['id']:
                raise ValueError('Reporting segment owner mismatch')
            identity = segment.get('segment_order')
            if not isinstance(identity, int) or isinstance(identity, bool) or identity <= 0 or identity in seen:
                return total, [], 'ambiguous_allocation'
            seen.add(identity)
            try:
                value = seconds(segment.get('actual_seconds'))
            except ValueError:
                return total, [], 'invalid_allocation'
            if value <= 0 or not month(segment.get('reporting_month')):
                return total, [], 'invalid_allocation'
            parts.append((segment['reporting_month'], value))
        if sum(value for _, value in parts) != total:
            return total, [], 'allocation_total_mismatch'
        return total, parts, None
    if not month(record.get('reporting_month')):
        return total, [], 'missing_reporting_month'
    return total, [(record['reporting_month'], total)], None


# Stored counterpart of canonical_learning.allocations(). October-onward
# completions use business time; imported allocations before October stay put.
STORED_REPORTING_MONTH_SQL = """CASE
    WHEN submitted_at IS NULL
      OR to_char(submitted_at AT TIME ZONE 'Europe/London','YYYY-MM') < '2026-10'
      OR (nullif(reporting_month,'') IS NOT NULL AND reporting_month < '2026-10')
    THEN reporting_month
    ELSE to_char(coalesce(declared_completed_at,submitted_at)
                 AT TIME ZONE 'Europe/London','YYYY-MM') END"""


def profile_actual_hours(profile, *, summaries=None):
    """Current accepted hours for this exact profile, never its legacy cache.

    Keep missing/ambiguous identities unavailable, including when a caller
    supplies a caseload batch. This reads the same facts as the coach dashboard.
    """
    from math import isfinite
    from . import canonical_learning as canonical

    enrolment_id = getattr(profile, 'enrolment_id', None)
    if enrolment_id is None:
        return None
    enrolment_id = int(enrolment_id)
    if summaries is None:
        summaries = canonical.otjh_summary_bulk([enrolment_id])
    facts = summaries.get(enrolment_id)
    if not facts or str(facts.get('profile_id')) != str(getattr(profile, 'id', None)):
        return None
    try:
        actual = float(facts['actual'])
    except (KeyError, TypeError, ValueError):
        return None
    return actual if isfinite(actual) and actual >= 0 else None


def full_hour_projection_ids(owners, *, completion_history=True):
    """Find owners whose accepted hours cannot be summed from stored rows alone.

    Local legacy timers live in attempt snapshots. Retakes may replace stored
    credit, and transfers freeze historical facts. All three must use the same
    read-only reconciliation as the learner page, including month allocation.
    A transfer freezes completion and scores, never current acceptance/time.
    Totals-only callers can omit that completion history; retakes and timed
    attempts still require full reconciliation even for a transferred learner.
    """
    from . import canonical_learning as canonical

    owners = list(owners)
    if not owners:
        return set()
    result = {int(owner['id']) for owner in owners
              if completion_history and owner.get('progress_transfer_active')}
    profile_ids = [int(owner['id']) for owner in owners]
    result.update(int(item['learner_id']) for item in canonical.query('''
        SELECT DISTINCT learner_id FROM "Learner".learner_progress_entries
        WHERE learner_id=ANY(%s) AND deleted_at IS NULL
          AND ''' + canonical.main_programme_progress_sql('learner_progress_entries') + '''
          AND source_payload->>'retakeTimeChoice' IN ('keep','new','correct','add','retry')''', [profile_ids]))
    relation = canonical.query('SELECT to_regclass(%s) AS name', ['"Learner".subject_activity_attempts'])
    if relation and relation[0].get('name'):
        enrolment_ids = [int(owner['enrolment_id']) for owner in owners]
        timing_fields = '' if completion_history else """,jsonb_build_object(
            'version',definition#>'{studyTime,version}',
            'verifiedSeconds',definition#>'{studyTime,verifiedSeconds}',
            'selectedSeconds',definition#>'{studyTime,selectedSeconds}',
            'timeEntrySource',definition#>'{studyTime,timeEntrySource}') AS timing"""
        attempts = canonical.query('''
            SELECT DISTINCT enrolment_id''' + timing_fields + ''' FROM "Learner".subject_activity_attempts
            WHERE enrolment_id=ANY(%s) AND submitted_at IS NOT NULL AND completed IS TRUE
              AND jsonb_typeof(definition->'studyTime')='object' ''', [enrolment_ids])
        from .subject_timing import measured_seconds
        timed_enrolments = {int(item['enrolment_id']) for item in attempts
                            if completion_history or measured_seconds(canonical.decoded(item.get('timing'), {})) is not None}
        result.update(int(owner['id']) for owner in owners
                      if int(owner['enrolment_id']) in timed_enrolments)
    return result


def extra_activity_hour_records(owners):
    """Compatibility boundary: native Extra Activities award hours via Progress.

    The old reflection-submission supplement deliberately returns no records.
    Approved native activities are persisted in ``learner_progress_entries``;
    draft, pending and returned activities therefore cannot enter actual hours.
    """
    owners = {int(owner['id']): owner for owner in owners}
    return {owner_id: [] for owner_id in owners}


def pending_hour_records(owners):
    """Use the learner projection without hydrating a caseload's full history.

    Stored seconds (including zero) remain authoritative. Only direct saves
    without stored seconds or reporting segments can contribute extra hours.
    Approved Extra Activities already enter through their linked canonical
    Progress entry. Other attempts and reflection-only rows cannot introduce
    ledger rows.
    """
    from . import canonical_learning as canonical

    owners = {int(owner['id']): owner for owner in owners}
    result = extra_activity_hour_records(owners.values())
    if not owners:
        return result
    pending = canonical.query('''SELECT p.id,p.learner_id,p.kind,p.component_ref,
        p.component_type,p.quiz_ref,p.passed,p.reported_time,p.submitted_at,p.declared_completed_at,p.started_at,
        p.time_tracking_source,p.claimed_seconds,p.verified_seconds,
        p.component_link_source,p.source_system,p.actual_seconds,p.accepted,
        p.reporting_month,jsonb_build_object('retakeTimeChoice',p.source_payload->>'retakeTimeChoice') AS source_payload
        FROM "Learner".learner_progress_entries p
        WHERE p.learner_id=ANY(%s) AND p.deleted_at IS NULL
          AND ''' + canonical.main_programme_progress_sql('p') + '''
          AND p.actual_seconds IS NULL AND coalesce(p.source_system,'')=''
          AND p.component_link_source IN ('direct','quiz_ref')
          AND NOT EXISTS (SELECT 1 FROM "Learner".learner_activity_reporting_segments s
                          WHERE s.progress_id=p.id AND s.learner_id=p.learner_id)
        ORDER BY p.id''', [list(owners)])
    if not pending:
        return result
    affected = sorted({int(record['learner_id']) for record in pending})
    # project_current owns retry/replacement policy. Supply its small amount of
    # stored context so a retained import or staff correction suppresses the
    # original direct save exactly as it does on the learner dashboard.
    context = canonical.query('''SELECT id,learner_id,component_ref,actual_basis,
        actual_seconds,source_system,
        jsonb_build_object('original_source_ref',source_payload->>'original_source_ref') AS source_payload
        FROM "Learner".learner_progress_entries
        WHERE learner_id=ANY(%s) AND deleted_at IS NULL
          AND ''' + canonical.main_programme_progress_sql('learner_progress_entries') + '''
          AND ((coalesce(source_system,'')<>'' AND source_payload->>'original_source_ref'=ANY(%s))
            OR (actual_basis='staff:module-progress' AND component_ref=ANY(%s)))''',
        [affected, [f"progress:{record['id']}" for record in pending],
         sorted({str(record['component_ref']) for record in pending if record.get('component_ref')})])
    assignment_owners = sorted({int(record['learner_id']) for record in pending
                                if record.get('component_type') == 'assignment'})
    markings = {}
    if assignment_owners:
        pairs = [(key, str(owners[key].get('learner_type') or ''))
                 for key in assignment_owners]
        placeholders = ','.join(['(%s,%s)'] * len(pairs))
        submissions = canonical.query(f'''SELECT learner_id,learner_kind,component_ref,
            status,actual_time_hours
            FROM "Learner".learning_reflection_submissions
            WHERE (learner_id,learner_kind) IN ({placeholders})
              AND activity_type='assignment'
            ORDER BY submitted_at NULLS FIRST,id''', [value for pair in pairs for value in pair])
        for row in submissions:
            if row.get('component_ref'):
                key = (int(row['learner_id']), str(row['learner_kind']))
                markings.setdefault(key, {})[str(row['component_ref'])] = row
    from collections import defaultdict
    pending_by_owner, context_by_owner = defaultdict(list), defaultdict(list)
    for record in pending:
        pending_by_owner[int(record['learner_id'])].append(record)
    for record in context:
        context_by_owner[int(record['learner_id'])].append(record)
    for owner_id in affected:
        owner = owners[owner_id]
        records = list(pending_by_owner[owner_id])
        pending_ids = {row['id'] for row in records}
        records += context_by_owner[owner_id]
        decisions = markings.get((owner_id, str(owner.get('learner_type') or '')), {})
        result[owner_id].extend(row for row in project_current(records, decisions) if row['id'] in pending_ids)
    return result
