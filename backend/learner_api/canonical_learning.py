"""Shared reads of the consolidated learning record.

Source snapshots are lineage, not additional hours. Reads never sync, run AI,
repair data, or create records. Route identities are verified before reading.
"""
from datetime import datetime
from html import escape
from zoneinfo import ZoneInfo
from .activity_document_projection import active_relation as active_document_relation

import re

from old_otjh import repository
from old_otjh.repository import query
from old_otjh.service import ServiceError
from .ksb_exclusions import not_excluded_sql
from .ksb_domain import official_progress_relation, point_counts_sql
from .learner_coach_columns import owner_coach_sql
from .monthly_log_sources import decoded, number, row
from .current_learning import (
    current_records, current_records_bulk, is_unsynchronised_direct_save, source_payload_metadata,
)

UK = ZoneInfo('Europe/London')


def _ksb_not_excluded(alias='k'):
    """Retained adapter for readers not yet moved to the canonical relation."""
    return not_excluded_sql(alias, repository._query_alias.get() or repository.DB)


def _owner_coach_sql(alias='l'):
    """The learner row's coach_name/coach_email on the database this query uses."""
    return owner_coach_sql(alias, repository._query_alias.get() or repository.DB)


def is_legacy_record(record):
    """Return the row's lineage classification, never its counting policy."""
    return str(record.get('source_system') or '').strip().casefold() == 'old_lms'


def is_free_course_record(record):
    """Recognise historical Free Course rows without consulting their archive."""
    return bool(record.get('free_course_ref') or record.get('free_component_ref'))


def main_programme_records(records):
    """Shared main-learning boundary; Free Course state has its own aggregate."""
    return [record for record in records if not is_free_course_record(record)]


def main_programme_progress_sql(alias='progress'):
    """SQL equivalent of :func:`main_programme_records` for bounded aggregates."""
    if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', alias):
        raise ValueError('Unsafe progress alias.')
    return f'{alias}.free_course_ref IS NULL AND {alias}.free_component_ref IS NULL'


def counts_as_actual(record):
    """Count accepted progress rows, independently of their source lineage."""
    return record.get('accepted') is True


def is_time_estimated(record):
    """Return whether a reporting allocation is provisional and needs approval."""
    if record.get('actual_basis') == 'live_attendance_credit' and record.get('attendance_occurrence_id'):
        return False
    if record.get('reporting_estimated') is True or record.get('actual_estimated') is True:
        return True
    payload = source_payload_metadata(record.get('source_payload'))
    reconciliation = payload.get('reconciliation')
    allocation = reconciliation.get('reporting_allocation') if isinstance(reconciliation, dict) else None
    return isinstance(allocation, dict) and allocation.get('estimated') is True


def counts_as_completed(record, include_source_evidence=True):
    """Completion and accepted OTJ hours are deliberately separate facts.

    Source completion is trusted for the old LMS lineage. Callers that are
    projecting a non-journal/coach view can disable source evidence while still
    retaining explicit completion and status-based completion.
    """
    if record.get('kind') == 'weekly_page_reading':
        return False
    if record.get('completed') is True or record.get('accepted') is True:
        return True
    statuses = {str(record.get('activity_status') or '').strip().casefold()}
    statuses.update(
        str(source.get('activity_status') or '').strip().casefold()
        for source in (record.get('sources') or []) if isinstance(source, dict)
    )
    if include_source_evidence and any(
            source.get('completed') is True
            and str(source.get('source_system') or '').strip().casefold() in {'', 'old_lms'}
            for source in (record.get('sources') or []) if isinstance(source, dict)):
        return True
    return bool(statuses & {
        'accepted', 'complete', 'completed', 'passed',
    })


def enabled(learner_id):
    return profile(learner_id) is not None


def require_profile(learner_id):
    """Resolve the SSOT owner or fail closed; learner pages have no legacy fallback."""
    owner = profile(learner_id)
    if owner is None:
        raise ServiceError(
            'The learner is not linked to the consolidated learning record.',
            'ssot_identity_required',
            409,
        )
    return owner


def profile(learner_id):
    records = query(f'''SELECT l.id,l.enrolment_id,l.aptem_id,l.programme_id,l.full_name AS name,
        p.name AS programme,{_owner_coach_sql()},l.email,l.start_date,l.end_date,l.learner_type,
        u.id AS account_record_id,u."Email" AS account_email,u.aptem_id AS account_aptem_id,
        l.planned_hours AS programme_planned_hours,l.learner_start_date,l.learner_end_date,
        EXISTS(SELECT 1 FROM "Learner".progress_transfer_requests t WHERE t.enrolment_id=l.enrolment_id) AS progress_transfer_active
        FROM "Learner".learners l
        LEFT JOIN enrolment."Created_users" u ON u.id=l.enrolment_id
        LEFT JOIN curriculum.programmes p ON p.programme_id=l.programme_id
        WHERE l.enrolment_id=%s''', [learner_id])
    if not records:
        return None
    if len(records) != 1:
        raise ServiceError('The consolidated learner identity needs review.', 'identity_review_required', 409)
    return _validated_profile(records[0])


def _validated_profile(owner):
    email = str(owner.get('email') or '').strip().casefold()
    account_email = str(owner.get('account_email') or '').strip().casefold()
    aptem = str(owner.get('account_aptem_id') or '').strip().lstrip('0')
    if (owner.get('account_record_id') is None or not email or email != account_email
            or (aptem and aptem != str(owner.get('aptem_id') or '').lstrip('0'))):
        raise ServiceError('The consolidated learner identity needs review.', 'identity_review_required', 409)
    return owner


def programme_planned_hours(learner_id, *, owner=None):
    """The learner's official plan is independent of scheduled month totals."""
    from math import isfinite

    owner = profile(learner_id) if owner is None else owner
    value = owner.get('programme_planned_hours') if owner else None
    try:
        hours = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return round(hours, 4) if isfinite(hours) and hours >= 0 else None


def profile_by_aptem(aptem_id, *, cursor=None):
    """For already-authorized Audit callers; never use an Aptem ID as a PK."""
    coach_columns = (_owner_coach_sql() if cursor is None else
                     '(SELECT c.name FROM curriculum.coaches c WHERE c.id=l.coach_id) AS coach_name,'
                     '(SELECT c.email FROM curriculum.coaches c WHERE c.id=l.coach_id) AS coach_email')
    sql = f'''SELECT l.id,l.enrolment_id,l.aptem_id,l.programme_id,l.full_name AS name,
        p.name AS programme,{coach_columns},l.email,l.start_date,l.end_date,l.learner_type
        FROM "Learner".learners l
        LEFT JOIN curriculum.programmes p ON p.programme_id=l.programme_id
        WHERE l.aptem_id=%s'''
    if cursor is None:
        records = query(sql, [aptem_id])
    else:
        # Audit mounts must resolve identity on the same database/transaction
        # as their revision writes, including the isolated hours-test mount.
        cursor.execute(sql, [aptem_id])
        columns = [column[0] for column in cursor.description]
        records = [dict(zip(columns, row)) for row in cursor.fetchall()]
    if len(records) != 1:
        raise ServiceError('The consolidated learner identity needs review.', 'identity_review_required', 409)
    return records[0]


def entries(learner_id):
    owner = profile(learner_id)
    if owner is None:
        return []
    return entries_for(owner)


def overall_facts_for(owner, *, database='enrolment'):
    """One owner-scoped statement/snapshot, using only the existing ledger.

    Separate from the monthly/current-save projections: neither lazy writes nor
    derived attempt/attendance awards belong in this persisted-hours report.
    Aggregate child relations before joining so sources cannot multiply hours.
    Revisions remain the audit authority; they are not another hours population.
    """
    from django.db import connections

    owner_id = owner['id']
    if type(owner_id) is not int or owner_id <= 0:
        raise ValueError('Canonical owner required')
    with connections[database].cursor() as cursor:
        cursor.execute('''WITH progress AS (
            SELECT id,learner_id,accepted,actual_seconds,reporting_month,
                free_course_ref,free_component_ref,canonical_activity_key,
                source_system,source_activity_id,
                CASE WHEN jsonb_typeof(source_payload)='object'
                    THEN jsonb_build_object('original_source_ref',source_payload->'original_source_ref')
                    ELSE source_payload END AS source_payload
            FROM "Learner".learner_progress_entries WHERE learner_id=%s AND deleted_at IS NULL
        ), sources AS (
            SELECT s.canonical_progress_id,jsonb_agg(jsonb_build_object(
                'learner_id',s.learner_id,'source_system',s.source_system,
                'source_activity_id',s.source_activity_id,
                'source_payload',CASE WHEN jsonb_typeof(s.source_payload)='object'
                    THEN jsonb_build_object('original_source_ref',s.source_payload->'original_source_ref')
                    ELSE s.source_payload END) ORDER BY s.id) facts
            FROM "Learner".learner_activity_sources s JOIN progress p ON p.id=s.canonical_progress_id
            WHERE s.deleted_at IS NULL GROUP BY s.canonical_progress_id
        ), segments AS (
            SELECT s.progress_id,jsonb_agg(jsonb_build_object(
                'progress_id',s.progress_id,'learner_id',s.learner_id,'segment_order',s.segment_order,
                'actual_seconds',s.actual_seconds,'reporting_month',s.reporting_month) ORDER BY s.segment_order,s.id) facts
            FROM "Learner".learner_activity_reporting_segments s JOIN progress p ON p.id=s.progress_id
            GROUP BY s.progress_id
        ), history AS (
            SELECT l.progress_id,jsonb_agg(jsonb_build_object('source_system',h.source_system,
                'source_activity_id',h.source_activity_id,'learner_id',s.learner_id,
                'canonical_progress_id',s.canonical_progress_id) ORDER BY h.id,l.source_row_id) facts
            FROM "Learner".learner_progress_historical_components l
            JOIN progress p ON p.id=l.progress_id
            JOIN curriculum.historical_components h ON h.id=l.historical_component_ref
            JOIN "Learner".learner_activity_sources s ON s.id=l.source_row_id
            GROUP BY l.progress_id
        ) SELECT coalesce((SELECT jsonb_agg(to_jsonb(p)||jsonb_build_object(
                'sources',coalesce(s.facts,'[]'::jsonb),
                'segments',coalesce(a.facts,'[]'::jsonb),
                'historical_components',coalesce(h.facts,'[]'::jsonb)) ORDER BY p.id)
            FROM progress p LEFT JOIN sources s ON s.canonical_progress_id=p.id
            LEFT JOIN segments a ON a.progress_id=p.id LEFT JOIN history h ON h.progress_id=p.id),'[]'::jsonb),
            (SELECT count(*) FROM "Learner".learner_activity_sources s
                WHERE s.learner_id=%s AND s.deleted_at IS NULL AND s.accepted
                AND NOT EXISTS(SELECT 1 FROM progress p WHERE p.id=s.canonical_progress_id)),
            (SELECT count(*) FROM "Learner".learner_free_course_progress f
                WHERE f.learner_id=%s AND f.deleted_at IS NULL AND f.status='active' AND f.is_completed
                AND NOT EXISTS(SELECT 1 FROM progress p
                    WHERE p.free_course_ref=f.free_course_ref AND p.free_component_ref=f.component_ref))
        ''', [owner_id, owner_id, owner_id])
        records, sources, completions = cursor.fetchone()
    return decoded(records, []), {'unrepresented_sources': int(sources),
                                  'unrepresented_completions': int(completions)}


def _entry_facts_bulk(owners, *, overview_only=False, entry_ids=None, lineage_only=False, dashboard_metadata=False, training_summary=False, monthly_summary=False, catalogue_summary=False, hours_only=False):
    """``lineage_only`` keeps every progress column but replaces an object
    ``source_payload`` (raw evidence) with just its ``original_source_ref``,
    the only key the completion and hours projection reads.

    ``dashboard_metadata`` also keeps the minimal course placement and
    provisional-allocation metadata required by Dashboard display rules.

    ``training_summary`` retains completion, timing and lineage facts without
    evidence bodies or reporting-segment/historical-component payloads. The
    complete learner fact set preserves cross-module native-save deduplication.

    ``monthly_summary`` uses explicit progress facts instead of progress.*,
    retaining full reporting segments, source links and historical attribution.
    It never restricts the learner-wide reconciliation population by month.

    ``hours_only`` uses compact lineage/completion facts for hour reconciliation
    and retains Free Course identities so they cannot enter programme totals.
    """
    from learner_api.projection_performance import projection_stage
    from learner_api.catalogue_fact_encoding import (
        PROGRESS_FIELDS, SOURCE_FIELDS, JOURNAL_FIELDS, HISTORICAL_FIELDS, fact_sql, restore_fact,
    )

    # My Learning needs lineage/completion and canonical seconds, never KSB
    # metrics or reporting-history bodies. Presence of segments still gates
    # unsynchronised saves; historical source identities still match attempts.
    if hours_only:
        catalogue_summary = True
    progress_fields = PROGRESS_FIELDS
    if catalogue_summary:
        training_summary = True
    monthly_log_summary = monthly_summary and not dashboard_metadata and not catalogue_summary
    # Optional caller-owned selection is applied before the evidence/lineage
    # joins. The learner predicate always remains mandatory.
    selection = '' if entry_ids is None else ' AND progress.id=ANY(%s)'
    owner_ids = [int(owner['id']) for owner in owners]
    if not owner_ids:
        return []
    params = [owner_ids] if entry_ids is None else [owner_ids, list(entry_ids)]
    columns = 'progress.*'
    payload = 'to_jsonb(p)'
    if lineage_only:
        payload = '''CASE WHEN jsonb_typeof(p.source_payload)='object'
            THEN to_jsonb(p)-'source_payload'||jsonb_build_object('source_payload',
                 jsonb_build_object('retakeTimeChoice',p.source_payload->'retakeTimeChoice','original_source_ref',p.source_payload->'original_source_ref'))
            ELSE to_jsonb(p) END'''
    if dashboard_metadata or (training_summary and not catalogue_summary):
        # Dashboard summaries need the course's introduction marker and the
        # provisional-allocation verdict. Extract those object keys in SQL.
        # Preserve encoded-string/nonobject payloads as legacy lineage does;
        # source_payload_metadata supports encoded JSON without unsafe SQL casts.
        payload = '''CASE WHEN jsonb_typeof(p.source_payload)='object'
            THEN to_jsonb(p)-'source_payload'||jsonb_build_object('source_payload',
            jsonb_build_object('retakeTimeChoice',p.source_payload->'retakeTimeChoice','original_source_ref',p.source_payload->'original_source_ref',
                'course_display_placement',jsonb_build_object(
                    'course_id',p.source_payload->'course_display_placement'->'course_id',
                    'section',p.source_payload->'course_display_placement'->'section'),
                'reconciliation',jsonb_build_object('reporting_allocation',jsonb_build_object(
                    'estimated',p.source_payload->'reconciliation'->'reporting_allocation'->'estimated'))))
            ELSE to_jsonb(p) END'''
    if overview_only or training_summary or monthly_summary:
        # Completion projection needs saved timing/attempt facts, never raw
        # evidence bodies. Keep lineage required by recorded course allocation.
        columns = ','.join('progress.' + field for field in (
            'id', 'learner_id', 'kind', 'module_ref', 'module_title', 'component_ref',
            'component_title', 'component_type', 'quiz_ref', 'passed', 'reported_time',
            'submitted_at', 'declared_completed_at', 'started_at', 'time_tracking_source', 'claimed_seconds',
            'verified_seconds', 'expected_otjh', 'source_system', 'component_link_source',
            'actual_seconds', 'accepted', 'reporting_started_at', 'reporting_ended_at',
            'reporting_month', 'achieved_score', 'total_score', 'activity_status',
            'free_course_ref', 'free_component_ref'))
        if catalogue_summary:
            # Narrow evidence before materialising/serialising the canonical
            # CTE row, rather than putting its full body in to_jsonb(p) first.
            columns += """,CASE WHEN jsonb_typeof(progress.source_payload)='object'
                THEN jsonb_build_object('retakeTimeChoice',progress.source_payload->'retakeTimeChoice','original_source_ref',progress.source_payload->'original_source_ref')
                ELSE progress.source_payload END AS source_payload,
                progress.feed_kind,"""
            columns += ('progress.actual_basis' if hours_only else "to_jsonb(progress)->'actual_basis' AS actual_basis")
            payload = fact_sql([(field, f'p.{field}') for field in progress_fields], compact=True)
        elif training_summary or monthly_summary:
            if monthly_log_summary:
                columns += ''',CASE WHEN jsonb_typeof(progress.source_payload)='object'
                    THEN jsonb_strip_nulls(jsonb_build_object(
                        'retakeTimeChoice',progress.source_payload->'retakeTimeChoice',
                        'original_source_ref',progress.source_payload->'original_source_ref',
                        'completion_note',progress.source_payload->'completion_note',
                        'planned_hours',progress.source_payload->'planned_hours',
                        'timestamp_label',progress.source_payload->'timestamp_label',
                        'staff_time_entry',progress.source_payload->'staff_time_entry',
                        'reconciliation',CASE
                            WHEN progress.source_payload->'reconciliation'->'reporting_allocation'->>'estimated'='true'
                            THEN jsonb_build_object('reporting_allocation',jsonb_build_object('estimated',true))
                            ELSE NULL END))
                    ELSE progress.source_payload END AS source_payload,
                    progress.feed_kind,to_jsonb(progress)->'actual_basis' AS actual_basis'''
                # Monthly Logs signs the rendered row digest. Keep only the
                # presentation facts that rows_for uses in that digest while
                # avoiding the remaining wide progress.* document.
                columns += ''',progress.feedback,progress.group_title,
                    progress.reporting_timestamp_label'''
            else:
                columns += ",progress.source_payload,progress.feed_kind,to_jsonb(progress)->'actual_basis' AS actual_basis"
        else:
            columns += ",jsonb_build_object('retakeTimeChoice',progress.source_payload->'retakeTimeChoice','original_source_ref',progress.source_payload->>'original_source_ref') AS source_payload"
    segment_payload = "jsonb_build_object('id',s.id)" if training_summary else 'to_jsonb(s)'
    historical_payload = ("jsonb_build_object('source_system',h.source_system,"
        "'source_course_ref',h.source_course_ref,'source_activity_id',h.source_activity_id)"
        if training_summary or monthly_log_summary else 'to_jsonb(h)')
    if catalogue_summary:
        historical_payload = fact_sql(HISTORICAL_FIELDS, compact=True)
    source_fields = tuple(field for field in SOURCE_FIELDS if field[0] in (
        'source_system', 'source_activity_id', 'source_course_ref')) if hours_only else SOURCE_FIELDS
    source_payload = ('''jsonb_build_object('source_system',s.source_system,
        'source_activity_id',s.source_activity_id,'completed',s.completed,
        'source_course_ref',c.source_course_ref,'activity_status',s.activity_status)'''
        if monthly_log_summary else fact_sql(source_fields, compact=catalogue_summary))
    journal_payload = fact_sql(JOURNAL_FIELDS, compact=catalogue_summary)
    document_cte = f''' , activity_documents AS (
            SELECT d.progress_id,jsonb_agg(jsonb_build_object(
                'id',d.id,'display_name',d.display_name,'content_type',d.content_type) ORDER BY d.id) AS payload
            FROM {active_document_relation()} d
            JOIN canonical p ON p.id=d.progress_id AND p.learner_id=d.learner_id
            WHERE d.deleted_at IS NULL
            GROUP BY d.progress_id
        )''' if monthly_log_summary else ''
    ksb_cte = '' if catalogue_summary else f''', progress_ksbs AS (
        SELECT k.progress_id,jsonb_agg(k.ksb_code ORDER BY k.position) AS payload
        FROM {official_progress_relation(progress_relation='canonical')} k
        GROUP BY k.progress_id
    )'''
    journal_cte = '' if hours_only else f''', journal_routes AS (
            SELECT j.progress_id,jsonb_agg({journal_payload} ORDER BY j.id) AS payload,
                sum(j.planned_hours) AS planned
            FROM "Learner".learner_journal_rows j
            JOIN canonical p ON j.progress_id=p.id AND j.learner_id=p.learner_id
            JOIN "Learner".learner_activity_sources s ON s.id=j.source_id
              AND s.learner_id=p.learner_id AND s.canonical_progress_id=p.id AND s.deleted_at IS NULL
            WHERE j.deleted_at IS NULL
            GROUP BY j.progress_id
        )'''
    with projection_stage('ledger_read'):
        records = query(f'''WITH canonical AS (
            SELECT {columns}
            FROM "Learner".learner_progress_entries progress
            WHERE progress.learner_id=ANY(%s) AND progress.deleted_at IS NULL{selection}
        ){ksb_cte}, reporting_segments AS (
            SELECT s.progress_id,{"'[{}]'::jsonb" if catalogue_summary or monthly_log_summary else f"jsonb_agg({segment_payload} ORDER BY s.segment_order,s.id)"} AS payload
            FROM "Learner".learner_activity_reporting_segments s
            JOIN canonical p ON p.id=s.progress_id AND p.learner_id=s.learner_id
            GROUP BY s.progress_id
        ), activity_sources AS (
            SELECT s.canonical_progress_id AS progress_id,
                jsonb_agg({source_payload} ORDER BY s.id) AS payload
            FROM "Learner".learner_activity_sources s
            JOIN canonical p ON s.canonical_progress_id=p.id AND s.learner_id=p.learner_id
            LEFT JOIN curriculum.source_activities a ON a.id=s.source_catalog_activity_id AND a.deleted_at IS NULL
            LEFT JOIN curriculum.source_courses c ON c.id=a.source_course_id AND c.deleted_at IS NULL
            WHERE s.deleted_at IS NULL
              {"AND coalesce(s.source_system,'') IN ('','old_lms')" if monthly_log_summary else ''}
            GROUP BY s.canonical_progress_id
        ){journal_cte}, historical_components AS (
            SELECT link.progress_id,jsonb_agg({historical_payload} ORDER BY h.id) AS payload
            FROM "Learner".learner_progress_historical_components link
            JOIN canonical p ON p.id=link.progress_id
            JOIN curriculum.historical_components h ON h.id=link.historical_component_ref
              AND h.deleted_at IS NULL AND h.historical_only=true
            GROUP BY link.progress_id
        ){document_cte}
            SELECT {payload} AS payload,
              {"'[]'::jsonb" if catalogue_summary else "coalesce(k.payload,'[]'::jsonb)"} AS ksbs,
              coalesce(seg.payload,'[]'::jsonb) AS segments,
              coalesce(src.payload,'[]'::jsonb) AS sources,
              {"'[]'::jsonb" if hours_only else "coalesce(j.payload,'[]'::jsonb)"} AS journal_routes,
              {"NULL::numeric" if hours_only else "j.planned"} AS journal_planned_hours,
              coalesce(h.payload,'[]'::jsonb) AS historical_components
              {",coalesce(doc.payload,'[]'::jsonb) AS activity_documents" if monthly_log_summary else ''}
            FROM canonical p
            {'' if catalogue_summary else 'LEFT JOIN progress_ksbs k ON k.progress_id=p.id'}
            LEFT JOIN reporting_segments seg ON seg.progress_id=p.id
            LEFT JOIN activity_sources src ON src.progress_id=p.id
            {'' if hours_only else 'LEFT JOIN journal_routes j ON j.progress_id=p.id'}
            LEFT JOIN historical_components h ON h.progress_id=p.id
            {"LEFT JOIN activity_documents doc ON doc.progress_id=p.id" if monthly_log_summary else ''}
            ORDER BY p.reporting_month,p.reporting_started_at NULLS LAST,p.id''',
            params)
    from learner_api import journal_sources
    journal_enabled = journal_sources.enabled()
    loaded = []
    for record in records:
        facts = decoded(record['payload'], {})
        if catalogue_summary:
            facts = restore_fact(facts, progress_fields)
        item = {**facts, **{
            field: decoded(record.get(field), [])
            for field in ('ksbs', 'segments', 'sources', 'journal_routes', 'historical_components')}}
        if monthly_log_summary:
            item['_monthly_documents'] = decoded(record.get('activity_documents'), [])
            item['_monthly_documents_loaded'] = True
        if catalogue_summary:
            for field, schema in (('sources', source_fields), ('journal_routes', JOURNAL_FIELDS),
                                  ('historical_components', HISTORICAL_FIELDS)):
                item[field] = [restore_fact(value, [name for name, _ in schema]) for value in item[field]]
        if journal_enabled and record.get('journal_planned_hours') is not None:
            item['expected_otjh'] = float(record['journal_planned_hours'])
            item['journal_planned_hours'] = float(record['journal_planned_hours'])
        loaded.append(item)
    return loaded


def entries_for(owner, *, overview_only=False, entry_ids=None, lineage_only=False, dashboard_metadata=False, training_summary=False, monthly_summary=False, catalogue_summary=False):
    loaded = _entry_facts_bulk([owner], overview_only=overview_only, entry_ids=entry_ids,
        lineage_only=lineage_only, dashboard_metadata=dashboard_metadata, training_summary=training_summary,
        monthly_summary=monthly_summary, catalogue_summary=catalogue_summary)
    from learner_api import journal_sources
    from learner_api.projection_performance import projection_stage
    journal_enabled = journal_sources.enabled()
    transfer_state = None
    if owner.get('progress_transfer_active'):
        from .progress_transfer_store import read_state
        from .progress_transfer_policy import frozen_records
        transfer_state = read_state(owner['enrolment_id'], include_records=True)
    with projection_stage('ledger_reconcile'):
        current = current_records(owner, loaded)
    with projection_stage('ledger_completion'):
        result = progress_records_with_completion(loaded, current)
        if journal_enabled:
            # Completion is independent of accepted hours. Reapply the shared rule
            # after current saves are projected so old-LMS source/status evidence is
            # retained in the journal learner view only.
            for record in result:
                record['completed'] = counts_as_completed(record)
    if entry_ids is None:
        from learner_api.attendance_otjh import apply
        result = apply(owner, result, query)
    if transfer_state is not None:
        # Historical completion is overlaid only after the ordinary canonical
        # time/acceptance, retake and attendance reconciliation has finished.
        result = frozen_records(result, transfer_state, entry_ids=entry_ids)
    return result


def entries_for_bulk(owners, *, hours_only=False):
    """Shared ledger reconciliation; hours_only omits completion-only history."""
    from . import journal_sources
    from .attendance_otjh import read_bulk, projection
    owners = list(owners)
    grouped = {int(owner['id']): [] for owner in owners}
    if not owners:
        return grouped
    options = {'hours_only': True} if hours_only else {}
    for record in _entry_facts_bulk(owners, lineage_only=True, **options):
        grouped[int(record['learner_id'])].append(record)
    current = current_records_bulk(owners, grouped)
    attendance = read_bulk(owners, query)
    from .progress_transfer_store import read_states
    from .progress_transfer_policy import frozen_records
    transfers = {} if hours_only else read_states([owner['enrolment_id'] for owner in owners
                             if owner.get('progress_transfer_active')], include_records=True)
    journal_enabled = journal_sources.enabled()
    for owner in owners:
        key = int(owner['id'])
        records = progress_records_with_completion(grouped[key], current.get(int(owner['enrolment_id']), []))
        if journal_enabled:
            for record in records:
                record['completed'] = counts_as_completed(record)
        records = projection(records, attendance[key])
        if not hours_only and owner.get('progress_transfer_active'):
            records = frozen_records(records, transfers[int(owner['enrolment_id'])])
        grouped[key] = records
    return grouped


def weekly_hour_records(owner):
    """Hours-only projection; retain learner-wide facts needed by native dedupe.

    Stored, measured legacy attempts contribute separate evidence without
    changing accepted ledger seconds. Only unsynchronised direct saves need
    current assignment markings. Reporting
    segments are a presence gate here, never additional hour allocations.
    """
    if owner.get('progress_transfer_active'):
        return entries_for(owner, lineage_only=True)
    from .current_learning import project_current, merge_attempts, subject_attempt_rows
    from .canonical_hours import extra_activity_hour_records
    fields = ('id', 'learner_id', 'kind', 'module_ref', 'module_title', 'week_ref', 'component_ref',
              'component_type', 'quiz_ref', 'passed', 'reported_time', 'submitted_at', 'declared_completed_at',
              'started_at', 'time_tracking_source', 'claimed_seconds', 'verified_seconds',
              'source_system', 'component_link_source', 'actual_seconds', 'accepted',
              'free_course_ref', 'free_component_ref')
    records = query('''SELECT ''' + ','.join('progress.' + field for field in fields) + ''',
        to_jsonb(progress)->>'actual_basis' AS actual_basis,
        CASE WHEN jsonb_typeof(progress.source_payload)='object' THEN
          jsonb_build_object('retakeTimeChoice',progress.source_payload->'retakeTimeChoice','original_source_ref',progress.source_payload->'original_source_ref')
          ELSE progress.source_payload END AS source_payload,
        CASE WHEN EXISTS(SELECT 1 FROM "Learner".learner_activity_reporting_segments s
            WHERE s.progress_id=progress.id AND s.learner_id=progress.learner_id AND s.learner_id=%s)
          THEN '[{}]'::jsonb ELSE '[]'::jsonb END AS segments
        FROM "Learner".learner_progress_entries progress
        WHERE progress.learner_id=%s AND progress.deleted_at IS NULL
          AND ''' + main_programme_progress_sql('progress') + '''
          ORDER BY progress.reporting_month,progress.reporting_started_at NULLS LAST,progress.id''', [owner['id'], owner['id']])
    records = [{**record, 'segments': decoded(record.get('segments'), [])} for record in records]
    pending = sorted({str(record['component_ref']) for record in records
                      if record.get('component_ref') and record.get('component_type') == 'assignment'
                      and is_unsynchronised_direct_save(record)})
    markings = {}
    if pending:
        submissions = query('''SELECT component_ref,status,actual_time_hours
            FROM "Learner".learning_reflection_submissions
            WHERE learner_id=%s AND learner_kind=%s AND activity_type='assignment'
              AND component_ref=ANY(%s) ORDER BY submitted_at NULLS FIRST,id''',
            [owner['id'], owner.get('learner_type'), pending])
        markings = {str(row['component_ref']): row for row in submissions}
    projected = project_current(records, markings)
    projected = merge_attempts(projected, subject_attempt_rows(owner, timed_only=True))
    projected.extend(extra_activity_hour_records([owner])[owner['id']])
    from learner_api.attendance_otjh import apply
    return apply(owner, progress_records_with_completion(records, projected), query)


def progress_records_with_completion(records, current):
    """Enrich completion while preserving stored hours and historical dates.

    Counts, acceptance, seconds and reporting months belong to progress entries.
    Newer attempts may still supply completion and scores for those same entries.
    Native Extra Activities are already linked to stored Progress and cannot
    introduce an additional accepted-hour record on a read. Other submissions
    likewise cannot create accepted ledger rows here.
    Server-measured, persisted legacy attempts are separate timed evidence;
    their stable placement IDs prevent retries from duplicating those hours.
    Untimed persisted course completions also survive, but never become OTJ
    reporting rows or accepted hours.

    The exception is a stored direct LMS save that nothing has given seconds
    yet: its projected time and decision are the only record of that learning,
    so they fill the empty ledger fields rather than leaving it at zero hours.
    """
    by_id = {str(record['id']): record for record in current}
    superseded = {str(ident) for record in current for ident in record.get('retake_superseded_ids', [])}
    result = []
    for record in records:
        if str(record['id']) in superseded:
            continue
        # project_current already selects one effective native assignment
        # attempt using its tutor decision. Do not reintroduce the discarded
        # raw attempts (whose legacy accepted default is True). Imported or
        # consolidated ledger records remain untouched.
        if (record.get('component_type') == 'assignment'
                and is_unsynchronised_direct_save(record)
                and str(record['id']) not in by_id):
            continue
        latest = by_id.get(str(record['id']), {})
        fields = ('completed', 'achieved_score', 'total_score', '_completed_quiz_routes')
        if is_unsynchronised_direct_save(record) or latest.get('retake_timing_applied'):
            fields += ('accepted', 'actual_seconds', 'activity_status', 'reporting_month',
                       'reporting_started_at', 'reporting_ended_at', 'reporting_timestamp_label',
                       'retake_timing_applied', 'completion_reporting_date')
        result.append({**record, **{key: latest[key] for key in fields if key in latest}})
    existing = {str(record['id']) for record in records}
    timed_routes = {recorded_source_key(source) for record in current
                    if record.get('actual_basis') in {'legacy_activity_verified_timer', 'legacy_activity_manual_time'}
                    for source in record.get('sources', [])}
    for record in current:
        ident = str(record['id'])
        if ident in existing:
            continue
        basis = record.get('actual_basis')
        if basis in {'legacy_activity_verified_timer', 'legacy_activity_manual_time', 'extra_activity_input'}:
            result.append({**record, 'hours_only': True} if basis == 'extra_activity_input' else record)
        else:
            # merge_attempts creates these identities only from the owner's
            # saved subject attempts. Do not promote arbitrary submissions.
            match = re.fullmatch(r'subject:(quiz:)?([1-9]\d*):([1-9]\d*)', ident)
            if not match or record.get('completed') is not True or record.get('accepted') is not False \
                    or record.get('actual_seconds') is not None:
                continue
            route = (match[2], ('quiz:' if match[1] else 'material:') + match[3])
            if route in timed_routes or not any(
                    source.get('source_system') == 'old_lms' and recorded_source_key(source) == route
                    for source in record.get('sources', [])):
                continue
            result.append({**record, 'completion_only': True})
        existing.add(ident)
    return result


def allocations(entry):
    """Allocate October-onward submissions by their saved completion instant.

    This is a read projection: original audit timestamps, seconds, acceptance,
    historical allocations and reporting segments are never rewritten.
    """
    if entry.get('kind') == 'weekly_page_reading':
        segments = [part for part in entry.get('segments', []) if part.get('actual_seconds') is not None]
        return [{**entry, **{key: value for key, value in part.items() if key != 'id'}, 'segment_id': part.get('id')}
                for part in segments] if segments else [entry]
    if entry.get('completion_only'):
        return []
    if entry.get('attendance_occurrence_id') or entry.get('attendance_row'):
        return [entry]
    if entry.get('retake_timing_applied'):
        return [entry]
    from learner_api.verified_month_allocations import preserves_stored_month
    from learner_api.verified_milena_late_approval import preserves_late_approval_month
    if preserves_stored_month(entry) or preserves_late_approval_month(entry):
        return [entry]
    submitted = completion_reporting_instant(entry.get('submitted_at'))
    if not submitted or submitted.strftime('%Y-%m') < '2026-10':
        return [entry]
    # Imported historical activity can carry a later submission/import date.
    if entry.get('reporting_month') and entry['reporting_month'] < '2026-10':
        return [entry]
    completed = completion_reporting_instant(entry.get('declared_completed_at')) or submitted
    started = completion_reporting_instant(entry.get('started_at') or entry.get('reporting_started_at'))
    # A backdated declaration does not establish when the learner started.
    # Show a range only when the saved start belongs to this completion day.
    if not started or started.date() != completed.date() or started.timestamp() > completed.timestamp():
        started = None
    label = completed.strftime('%H:%M:%S')
    if started and started.timestamp() < completed.timestamp():
        label = f"{started:%H:%M:%S} - {completed:%H:%M:%S}"
    return [{**entry, 'reporting_month': completed.strftime('%Y-%m'),
             'reporting_started_at': started, 'reporting_ended_at': completed,
             'reporting_timestamp_label': label,
             'completion_reporting_date': completed.date().isoformat()}]


def completion_reporting_instant(value):
    """Read database instants in business time, never machine-local time."""
    if not value:
        return None
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if value.tzinfo is None:
        value = value.replace(tzinfo=UK)
    return value.astimezone(UK)


def recorded_seconds(entry):
    return sum(number(part.get('actual_seconds')) for part in allocations(entry))


def local_instant(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace('Z', '+00:00'))
    return value.astimezone(UK) if value else None


def activity_rows(learner_id):
    owner = profile(learner_id)
    if owner is None:
        return []
    return rows_for(owner)


def journal_activity_date(entry):
    """Use an unambiguous original journal date within the progress reporting month."""
    if entry.get('source_system') != 'journal':
        return None
    month = entry.get('reporting_month')
    dates = set()
    for route in entry.get('journal_routes') or []:
        if not isinstance(route, dict) or route.get('source_system') != 'journal' or route.get('month') != month:
            continue
        value = str(route.get('activity_date') or '')
        if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', value) or value[:7] != month:
            continue
        try:
            datetime.strptime(value, '%Y-%m-%d')
        except ValueError:
            continue
        dates.add(value)
    return next(iter(dates)) if len(dates) == 1 else None


def input_activity_date(entry):
    """A staff Input declaration has a date and no fabricated clock times."""
    if entry.get('actual_basis') != 'staff:module-progress' or entry.get('reporting_timestamp_label') not in {'Input', 'attended'}:
        return None
    metadata = source_payload_metadata(entry.get('source_payload'))
    declared = metadata.get('staff_time_entry')
    value = declared.get('activity_date') if isinstance(declared, dict) and declared.get('mode') == 'input' else None
    try:
        parsed = datetime.strptime(value, '%Y-%m-%d')
    except (TypeError, ValueError):
        return None
    return value if parsed.strftime('%Y-%m-%d') == value and value[:7] == entry.get('reporting_month') else None


def assignment_activity_date(entry):
    """Use the saved assignment date for display without moving its hours."""
    category = str(entry.get('component_type') or entry.get('kind') or '').strip().casefold()
    if category != 'assignment':
        return None
    value = source_payload_metadata(entry.get('source_payload')).get('activity_date')
    if not isinstance(value, str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', value):
        return None
    try:
        datetime.strptime(value, '%Y-%m-%d')
    except ValueError:
        return None
    return value


def rows_for(owner, records=None):
    records = main_programme_records(records if records is not None else entries_for(owner))
    recovered_titles = {}
    if any(record.get('component_type') == 'old_lms_recovered' for record in records):
        from .recovered_activity_content import titles
        recovered_titles = titles(owner, records)
    result = []
    record_set = records
    # Reconciled completion-only attempt rows have no progress document of
    # their own, so they do not carry the marker. One marked canonical row is
    # sufficient to show this Monthly Logs snapshot preloaded its documents.
    documents_loaded = records is not None and (
        not record_set or any(entry.get('_monthly_documents_loaded') is True for entry in record_set)
    )
    # Untimed completions belong in the activity log for review. They still
    # contribute no allocations/hours to metrics or the monthly charts.
    for entry in (part for record in record_set
                  for part in ([record] if record.get('completion_only') else allocations(record))):
        if entry.get('attendance_row'):
            result.append(dict(entry['attendance_row']))
            continue
        source = source_payload_metadata(entry.get('source_payload'))
        at = local_instant(entry.get('reporting_started_at') or entry.get('reporting_ended_at'))
        ref = f"canonical:{entry['id']}"
        if entry.get('segment_id') is not None:
            ref += f":segment:{entry['segment_id']}"
        item = row(ref, at, recovered_titles.get(str(entry['id'])) or entry.get('component_title'),
                   (entry.get('component_type') or entry.get('kind') or 'Learning').replace('_', ' ').title(),
                   hours=number(entry.get('actual_seconds')) / 3600,
                   planned=entry.get('expected_otjh') if entry.get('expected_otjh') is not None else source.get('planned_hours'),
                   note=source.get('completion_note') or entry.get('feedback'),
                   group=entry.get('module_title') or entry.get('group_title'), ksbs=entry['ksbs'])
        # A backfill timestamp may describe a later import/edit, not the original
        # activity. Correct only that display date; hours and month stay on progress.
        if not at or at.strftime('%Y-%m') != entry.get('reporting_month'):
            item['activity_date'] = journal_activity_date(entry) or item['activity_date']
        timestamp_label = entry.get('reporting_timestamp_label') or source.get('timestamp_label') or ''
        declared_date = input_activity_date(entry)
        if declared_date:
            item['activity_date'] = declared_date
        if entry.get('completion_reporting_date'):
            item['activity_date'] = entry['completion_reporting_date']
        saved_assignment_date = assignment_activity_date(entry)
        if saved_assignment_date:
            item['activity_date'] = saved_assignment_date
        # Translate the historical system label for display without rewriting the ledger.
        if timestamp_label == '\u062a\u0642\u062f\u064a\u0631\u064a \u2014 \u064a\u062d\u062a\u0627\u062c \u0627\u0639\u062a\u0645\u0627\u062f':
            timestamp_label = 'Estimated — approval required'
        item.update(accepted=entry.get('accepted') is True,
                    source_system=entry.get('source_system'),
                    reporting_month=entry.get('reporting_month'),
                    timestamp_label=timestamp_label,
                    actual_hours_recorded=entry.get('actual_seconds') is not None,
                    actual_estimated=is_time_estimated(entry),
                    actual_status_label='Estimated — approval required' if is_time_estimated(entry)
                    else ('Accepted' if entry.get('accepted') is True else 'Not accepted'),
                    progress_id=entry['id'])
        if documents_loaded:
            item['documents'] = [{
                'id': document['id'], 'display_name': document['display_name'],
                'content_type': document['content_type'],
                'url': f"/learner_api/monthly-logs/{owner['enrolment_id']}/canonical-documents/{document['id']}/"
                    if owner.get('enrolment_id') else None,
            } for document in entry.get('_monthly_documents') or []]
        if entry.get('attendance_occurrence_id'):
            item['attendance_occurrence_id'] = entry['attendance_occurrence_id']
        result.append(item)
    if documents_loaded:
        return result
    by_id = {}
    for item in result:
        if item.get('progress_id') is not None:
            by_id.setdefault(item['progress_id'], []).append(item)
    documents = query(f'''SELECT id,progress_id,display_name,content_type
        FROM {active_document_relation()} active_documents
        WHERE learner_id=%s AND deleted_at IS NULL ORDER BY id''', [owner['id']])
    for document in documents:
        for item in by_id.get(document['progress_id'], []):
            item['documents'].append({'id': document['id'], 'display_name': document['display_name'],
                'content_type': document['content_type'],
                'url': f"/learner_api/monthly-logs/{owner['enrolment_id']}/canonical-documents/{document['id']}/" if owner.get('enrolment_id') else None})
    return result


def targets(learner_id):
    owner = profile(learner_id)
    if owner is None:
        return {}
    return targets_for(owner)


def targets_for(owner, *, month=None):
    """Return one exact Training Plan target per month for this learner profile."""
    month_filter = ' AND report_month=%s' if month else ''
    return {record['report_month']: float(record['target_hours']) for record in query(f'''
        SELECT DISTINCT ON (report_month) report_month,target_hours
        FROM "Learner".learner_monthly_targets
        WHERE learner_id=%s
          AND coalesce(programme_profile_id,'')=''
          AND (programme_id IS NULL OR programme_id IS NOT DISTINCT FROM %s) {month_filter}
        ORDER BY report_month,
          (programme_id IS NOT DISTINCT FROM %s) DESC,
          updated_at DESC,id DESC''', [
            owner['id'], owner.get('programme_id'),
            *([month] if month else []), owner.get('programme_id'),
        ]) if record['target_hours'] is not None}


def curriculum_module_ids_for(owner):
    """Current curriculum module ids linked through the consolidated source catalogue."""
    # Learner Training Plan readers mark their validated owner when this
    # historical/imported catalogue is not an assignment source. Coach and
    # previous-learning readers retain the existing membership behaviour.
    if owner.get('_canonical_plan_only'):
        return []
    return [record['module_id'] for record in query('''
        SELECT DISTINCT c.curriculum_module_ref AS module_id
        FROM "Learner".learner_source_course_memberships membership
        JOIN curriculum.source_courses c ON c.id=membership.source_course_id
        WHERE membership.learner_id=%s AND membership.deleted_at IS NULL
          AND c.deleted_at IS NULL AND nullif(c.curriculum_module_ref,'') IS NOT NULL
        ORDER BY c.curriculum_module_ref''', [owner['id']])]


def otjh_activities(records):
    """Project the complete accepted SSOT ledger for the OTJ activity log."""
    result = []
    for record in main_programme_records(records):
        if not counts_as_actual(record):
            continue
        parts = allocations(record)
        for index, part in enumerate(parts):
            seconds = number(part.get('actual_seconds'))
            if seconds <= 0:
                continue
            at = local_instant(part.get('reporting_started_at') or part.get('reporting_ended_at'))
            result.append({
                'id': f"{record['id']}:{part.get('segment_id') or 0}",
                'kind': record.get('kind') or 'learning',
                'componentId': record.get('curriculum_component_ref') or record.get('component_ref'),
                'quizId': record.get('quiz_ref'),
                'componentTitle': record.get('component_title') or 'Activity',
                'componentType': record.get('component_type') or record.get('kind') or 'learning',
                'moduleTitle': record.get('module_title') or record.get('group_title'),
                'actualSeconds': seconds,
                'expectedOtjh': record.get('expected_otjh') if index == 0 else None,
                'submittedAt': at.isoformat() if at else None,
                'passed': record.get('passed'),
                'ksbs': list(record.get('ksbs') or []),
            })
    return result


def signatures(learner_id):
    owner = profile(learner_id)
    if owner is None:
        return []
    return signatures_for(owner)


def signatures_for(owner):
    from .monthly_programme_scope import signature_scope_sql
    return query(f'''SELECT report_month,signer_role,signer_name,signed_at,snapshot_digest AS snapshot_hash,
        coalesce(signature_url,signature_data) AS url
        FROM "Learner".learner_monthly_signatures s
        WHERE learner_id=%s AND review_confirmed IS TRUE AND {signature_scope_sql()}
        ORDER BY signed_at DESC,id DESC''', [owner['id']])


def content_row(owner, month, row_id):
    """Resolve a preview without rebuilding signatures, targets or month totals."""
    records = entries_for(owner)
    item = next((r for r in rows_for(owner, records)
                 if r['id'] == row_id and str(r.get('reporting_month')) == month), None)
    if item is None:
        from .signature_references import reference_for_row
        progress_id = reference_for_row(owner, month, row_id, query)
        record = next((r for r in records if r['id'] == progress_id), None)
        if record is None:
            raise ServiceError('Activity not found.', 'not_found', 404)
        # Only the content link is resolved. Neither signer's captured report
        # is regenerated from current progress or from the other signature.
        current = rows_for(owner, [record])
        if len(current) != 1:
            raise ServiceError('Activity reference needs review.', 'not_found', 404)
        return {**current[0], 'id': row_id}, record
    record = next(r for r in records if r['id'] == item.get('progress_id', item.get('source_ref')))
    return item, record


def material_parts(item, owner, record=None):
    """Resolve owned canonical activity routes to available private Azure files."""
    from django.conf import settings
    from .material_storage import read_url

    if record is None:
        record = next((r for r in entries_for(owner)
                       if str(r['id']) == str(item.get('progress_id'))), None)
    if record is None:
        return []
    if record.get('component_type') == 'old_lms_recovered':
        from .recovered_activity_content import material_parts as recovered_parts
        restored = recovered_parts(item, owner, record)
        if restored:
            return restored
    catalogue = query('''SELECT a.source_activity_id,a.source_activity_title,a.source_activity_type,
        a.source_section_title,a.source_position AS position,a.curriculum_component_ref,
        c.source_course_ref,c.source_course_title,c.curriculum_module_ref,
        m.id AS material_record_id,m.title AS material_title,m.backup_status,
        m.blob_container AS material_blob_container,m.blob_name AS material_blob_name,
        m.blob_content_type AS material_blob_content_type,
        m.source_metadata->>'azure_storage_account' AS material_blob_account
        FROM "Learner".learner_source_course_memberships membership
        JOIN curriculum.source_courses c ON c.id=membership.source_course_id
          AND c.deleted_at IS NULL AND c.source_system='old_lms'
        JOIN curriculum.source_activities a ON a.source_course_id=c.id
          AND a.deleted_at IS NULL AND a.source_system=c.source_system
          AND a.source_activity_kind='material'
        JOIN curriculum.source_materials m ON m.material_id=a.source_material_id
          AND m.source_system=a.source_system AND m.deleted_at IS NULL
        WHERE membership.learner_id=%s AND membership.deleted_at IS NULL
          AND c.source_course_ref ~ '^[0-9]+$'
        ORDER BY c.id,a.id''', [owner['id']])
    courses = list({r['source_course_ref']: {
        'source_course_ref': r['source_course_ref'], 'source_course_title': r['source_course_title']}
        for r in catalogue}.values())
    files = {(str(r['source_course_ref']), r['source_activity_id']): r for r in catalogue}
    sources = [r for r in record.get('sources') or []
               if r.get('source_system') == 'old_lms'
               and r.get('source_course_ref') and r.get('source_activity_id')]
    if sources:
        # Preserve the activity namespace: quiz:10 must never open material:10.
        keys = {recorded_source_key(r) for r in sources}
    else:
        component_ids = {r.get('curriculum_component_ref') or r.get('component_ref')
                         for r in [record, *(record.get('sources') or [])]}
        component_ids.discard(None)
        component_ids.discard('')
        # journal:<id> is a source-row identity, not a curriculum component.
        component_ids = {value for value in component_ids if not str(value).startswith('journal:')}
        if component_ids:
            keys = {key for key, material in files.items()
                    if material.get('curriculum_component_ref') in component_ids}
        else:
            placements, _, _ = recorded_course_items(courses, catalogue, [record])
            keys = {(str(p['group_id']), f"{p['catalogue_kind']}:{p['source_activity_id']}")
                    for p in placements}
    # A preview opens only the clicked record's uniquely identified material.
    # Never substitute sibling resources, even when their titles match.
    if len(keys) != 1 or not keys.issubset(files):
        return []
    parts, seen = [], set()
    for key in keys:
        material = files.get(key)
        if material is None:
            continue
        ident = material['material_record_id']
        if ident in seen:
            continue
        seen.add(ident)
        part = {'id': ident, 'title': material['material_title'] or item['title'],
                'category': item['category'], 'content_type': material['material_blob_content_type'],
                'url': None, 'html': None, 'quiz': None}
        if (material['backup_status'] == 'available' and material['material_blob_container']
                and material['material_blob_name']):
            try:
                part['url'] = read_url(material, settings)
            except ValueError as error:
                raise ServiceError('Material storage is temporarily unavailable.', 'storage_unavailable', 503) from error
        else:
            part['html'] = '<p>This material is linked to the activity. Its Azure backup is not ready yet.</p>'
        from .source_material_content import material_quiz_definition
        payload_rows = query('SELECT payload FROM curriculum.source_materials WHERE id=%s AND deleted_at IS NULL', [ident])
        payload = decoded(payload_rows[0].get('payload') if payload_rows else None, {})
        reading = next((payload.get(key) for key in ('reading_text_body', 'text_body', 'html_body')
                        if isinstance(payload.get(key), str) and payload[key].strip()), None)
        if reading:
            part['html'] = reading
        definition = material_quiz_definition(payload)
        if definition:
            part['quiz'] = {'state': 'unavailable', 'attempt': None,
                            'answers_available': False, 'definition': definition}
        parts.append(part)
    return parts


def component_parts(item, owner, record):
    """Read authored local content through the learner's exact progress identity."""
    from quiz_api.result_snapshots import resolve_question_result

    if record is None:
        return []
    # This is an exact historical progress read. An inactive curriculum row must
    # not erase the learner's submitted work or its authored context.
    quizzes = query('''SELECT DISTINCT q.id,q.title,q.short_description,q.show_correct_answer
        FROM "Learner".learner_progress_entries p
        JOIN curriculum.quizzes q ON (
            (q.id::text=p.quiz_ref AND EXISTS (
                SELECT 1 FROM "Learner".learner_quiz_answers saved WHERE saved.progress_id=p.id))
            OR (nullif(p.quiz_ref,'') IS NULL AND EXISTS (
                SELECT 1 FROM curriculum.components c
                JOIN curriculum.quiz_component_links link ON link.component_id=c.id
                WHERE c.id=p.component_ref AND link.quiz_id=q.id)))
        WHERE p.id=%s AND p.learner_id=%s AND p.deleted_at IS NULL
        ''',
        [record['id'], owner['id']])
    parts = []
    if len(quizzes) == 1:
        quiz = quizzes[0]
        questions = query('''SELECT q.id AS question_id,q.sort_order AS question_order,q.question_text,q.question_type,q.image_url,q.points,
            coalesce((SELECT jsonb_agg(jsonb_build_object('option_id',a.id,'option_text',a.answer_text)
                ORDER BY a.sort_order,a.id) FROM curriculum.quiz_answers a WHERE a.question_id=q.id),'[]'::jsonb) AS answer_options
            FROM curriculum.quiz_questions q WHERE q.quiz_id=%s AND coalesce(q.is_archived,false)=false
            ORDER BY q.sort_order,q.id''', [quiz['id']])
        for question in questions:
            options = decoded(question.get('answer_options') or [], None)
            if not isinstance(options, list) or any(not isinstance(option, dict) for option in options):
                raise ServiceError('Quiz answer options could not be read.', 'invalid_quiz_options', 503)
            question['answer_options'] = options
        answers = query('''SELECT a.question_ref,a.chosen_answer_ref,a.is_correct,a.earned,
            a.result_snapshot,a.question_image_url,a.position,
            coalesce((SELECT jsonb_agg(s.answer_ref ORDER BY s.position) FROM "Learner".learner_quiz_chosen_answers s
                WHERE s.quiz_answer_id=a.id),'[]'::jsonb) AS selected,
            coalesce((SELECT jsonb_agg(s.answer_ref ORDER BY s.position) FROM "Learner".learner_quiz_correct_answers s
                WHERE s.quiz_answer_id=a.id),'[]'::jsonb) AS correct
            FROM "Learner".learner_quiz_answers a
            JOIN "Learner".learner_progress_entries p ON p.id=a.progress_id
            WHERE p.id=%s AND p.learner_id=%s AND p.deleted_at IS NULL ORDER BY a.position,a.id''',
            [record['id'], owner['id']])
        current = {str(q['question_id']): q for q in questions}
        saved = []
        # Saved answers, not today's active question list, define the attempt.
        for answer in answers:
            question = current.get(str(answer['question_ref']), {})
            snapshot = decoded(answer.get('result_snapshot'), {}) or {}
            selected = decoded(answer.get('selected'), [])
            if not selected and answer.get('chosen_answer_ref') is not None:
                selected = [answer['chosen_answer_ref']]
            keys = decoded(answer.get('correct'), [])
            stored = {**snapshot, 'chosenAnswerId': selected, 'correctAnswerId': keys,
                      'correct': answer.get('is_correct'), 'earned': answer.get('earned')}
            if answer.get('question_image_url') is not None:
                stored['imageUrl'] = answer['question_image_url']
            live_options = question.get('answer_options', [])
            resolved = resolve_question_result(stored, {
                'text': question.get('question_text', 'Question no longer available'),
                'type': question.get('question_type', ''), 'possible': question.get('points'),
                'imageUrl': question.get('image_url', ''),
            }, {a['option_id']: a['option_text'] for a in live_options})
            options = resolved['answerOptions']
            if options is not None:
                options = [{'option_id': a['id'], 'option_text': a.get('text', a.get('left', a.get('label', '')))}
                           for a in options]
            elif 'chosenText' in snapshot or 'correctText' in snapshot:
                # Older snapshots captured result labels but not every option.
                # Do not misrepresent current options as the historical set.
                options = []
            else:
                options = live_options
            selected_ids = {str(value) for value in selected}
            saved.append({
                'question_id': answer['question_ref'], 'question_order': answer.get('position'),
                'question_text': resolved['questionText'], 'question_type': resolved['type'],
                'imageUrl': resolved['imageUrl'], 'is_correct': resolved['correct'],
                'learner_selected_answers': [resolved['chosenText']] if resolved['chosenText'] is not None else [],
                'correct_answers': [resolved['correctText']] if quiz.get('show_correct_answer') and resolved['correctText'] is not None else [],
                'answer_options': [{'option_text': a['option_text'], 'is_selected': str(a['option_id']) in selected_ids} for a in options],
            })
        attempt = None
        if saved:
            attempt = {'title': quiz['title'], 'status': 'passed' if record.get('passed') else 'submitted',
                'score': record.get('achieved_score'), 'maximum_score': record.get('total_score'),
                'attempt_number': record.get('attempt'),
                'quiz_body': {'description': quiz.get('short_description'), 'questions': saved}}
        parts.append({'id': item['id'], 'title': quiz['title'], 'category': item['category'],
                      'url': None, 'html': None, 'quiz': {'state': 'attempted' if attempt else 'unavailable',
                      'attempt': attempt, 'answers_available': bool(attempt), 'definition': {
                          'description': quiz.get('short_description'), 'questions': saved if saved else questions}}})
    components = query('''SELECT c.description,c.settings_json FROM "Learner".learner_progress_entries p
        JOIN curriculum.components c ON c.id=p.component_ref
        WHERE p.id=%s AND p.learner_id=%s AND p.deleted_at IS NULL''', [record['id'], owner['id']])
    if components:
        component = components[0]
        settings = decoded(component.get('settings_json'), {})
        html = settings.get('readingContent') or settings.get('assignmentBrief')
        if html:
            parts.append({'id': -2, 'title': item['title'], 'category': item['category'],
                          'url': None, 'html': html, 'quiz': None})
    return parts


def source_quiz_parts(item, owner, record):
    """Resolve imported quiz definitions by stored quiz ID within an owned course."""
    if record is None:
        return []
    rows = query('''WITH routes AS (
        SELECT a.source_course_id,a.source_activity_id
        FROM "Learner".learner_activity_sources s
        JOIN curriculum.source_activities a ON a.id=s.source_catalog_activity_id
          AND a.source_activity_kind='quiz' AND a.source_system='old_lms' AND a.deleted_at IS NULL
        WHERE s.canonical_progress_id=%s AND s.learner_id=%s AND s.deleted_at IS NULL
        UNION
        SELECT c.id,a.source_activity_id
        FROM "Learner".learner_journal_rows j
        JOIN "Learner".learner_activity_sources s ON s.id=j.source_id
          AND s.canonical_progress_id=j.progress_id AND s.learner_id=j.learner_id AND s.deleted_at IS NULL
        JOIN curriculum.source_courses c ON c.source_course_ref=j.group_id::text
          AND c.source_system='old_lms' AND c.deleted_at IS NULL
        JOIN curriculum.source_activities a ON a.source_course_id=c.id
          AND a.source_activity_id='quiz:'||j.activity_id::text AND a.source_activity_kind='quiz'
          AND a.source_system=c.source_system AND a.deleted_at IS NULL
        WHERE j.progress_id=%s AND j.learner_id=%s AND j.deleted_at IS NULL
          AND j.source_ref='la:'||j.group_id::text||':'||j.activity_id::text)
        SELECT DISTINCT m.id,m.payload
        FROM routes r
        JOIN "Learner".learner_source_course_memberships member ON member.source_course_id=r.source_course_id
          AND member.learner_id=%s AND member.deleted_at IS NULL
        JOIN curriculum.source_activities material ON material.source_course_id=r.source_course_id
          AND material.source_activity_kind='material' AND material.source_system='old_lms' AND material.deleted_at IS NULL
        JOIN curriculum.source_materials m ON m.material_id=material.source_material_id
          AND m.source_system=material.source_system AND m.deleted_at IS NULL
          AND 'quiz:'||(m.payload->>'quiz_id')=r.source_activity_id''',
        [record['id'], owner['id'], record['id'], owner['id'], owner['id']])
    if len(rows) != 1:
        return []
    from .source_material_content import material_quiz_definition
    definition = material_quiz_definition(rows[0]['payload'])
    if not definition:
        return []
    return [{'id': item['id'], 'title': item['title'], 'category': item['category'],
             'url': None, 'html': None, 'quiz': {'state': 'unavailable', 'attempt': None,
             'answers_available': False, 'definition': definition}}]


def content(item, owner=None, record=None):
    if owner is not None and record is None:
        record = next((r for r in entries_for(owner) if str(r['id']) == str(item.get('progress_id'))), None)
    if record is not None and record.get('attendance_row'):
        return {'id': item['id'], 'parts': [{'id': item['id'], 'title': item['title'],
            'category': item['category'], 'url': None, 'quiz': None,
            'html': f"<p>{escape(item.get('completion_note') or 'Verified live attendance.')}</p>"}]}
    if record is not None and record.get('completion_only'):
        # These owned attempt projections have no numeric progress ID. Do not
        # send their synthetic IDs to the historical-progress SQL readers.
        return {'id': item['id'], 'parts': [{'id': item['id'], 'title': item['title'],
            'category': item['category'], 'url': None, 'quiz': None,
            'html': '<p>This activity was completed without a recorded study duration. '
                    'The duration is unavailable for review.</p>'}]}
    if owner is not None and record is not None and record.get('actual_basis') in {'legacy_activity_verified_timer', 'legacy_activity_manual_time'}:
        # This evidence belongs to a persisted subject attempt, not a numeric
        # learner_progress_entries ID. Keep its preview in that owned store.
        from .monthly_log_sources import _answers_html
        evidence = source_payload_metadata(record.get('source_payload'))
        attempts = query('''SELECT definition,answers FROM "Learner".subject_activity_attempts
            WHERE id=%s AND enrolment_id=%s AND aptem_id=%s AND submitted_at IS NOT NULL''',
            [evidence.get('subject_attempt_id'), owner['enrolment_id'], owner.get('aptem_id')])
        if not attempts:
            raise ServiceError('Activity not found.', 'not_found', 404)
        saved = attempts[0]
        seconds = int(record.get('actual_seconds') or 0)
        label = 'Manual study time' if record.get('actual_basis') == 'legacy_activity_manual_time' else 'Measured study time'
        html = f'<p>{label}: {seconds // 60}m {seconds % 60}s. Activity completed.</p>'
        html += _answers_html(decoded(saved['definition'], {}), decoded(saved['answers'], {}))
        return {'id': item['id'], 'parts': [{'id': item['id'], 'title': item['title'],
            'category': item['category'], 'url': None, 'quiz': None, 'html': html}]}
    parts = material_parts(item, owner, record) if owner is not None and record is not None else []
    if not parts and owner is not None and record is not None:
        parts = component_parts(item, owner, record)
    if not parts and owner is not None and record is not None:
        parts = source_quiz_parts(item, owner, record)
    note = item.get('completion_note')
    if parts:
        if note:
            parts.append({'id': -1, 'title': 'Activity notes', 'category': item['category'],
                          'url': None, 'quiz': None, 'html': f'<p>{escape(note)}</p>'})
        return {'id': item['id'], 'parts': parts}
    return {'id': item['id'], 'parts': [{'id': item['id'], 'title': item['title'],
        'category': item['category'], 'url': None, 'quiz': None,
        'html': f'<p>{escape(note)}</p>' if note else '<p>No material is directly linked to this activity.</p>'}]}


def owned_source_courses(owner, *, course_ids=None, module_ids=None):
    """Owned old-LMS memberships; optional selection never replaces ownership."""
    scoped = course_ids is not None or module_ids is not None
    selection = ' AND (c.source_course_ref=ANY(%s) OR c.curriculum_module_ref=ANY(%s))' if scoped else ''
    params = [owner['id']]
    if scoped:
        params.extend([[str(value) for value in (course_ids or [])], list(module_ids or [])])
    courses = query(f'''SELECT DISTINCT c.id,c.source_course_ref,c.source_course_title,c.curriculum_module_ref,
        m.source_learner_id,m.source_payload->'legacy_course_progress' AS legacy_course_progress,
        CASE WHEN m.source_relationship='historical'
            THEN m.source_payload->'verified_catalogue_scope' END AS verified_catalogue_scope
        FROM "Learner".learner_source_course_memberships m
        JOIN curriculum.source_courses c ON c.id=m.source_course_id AND c.deleted_at IS NULL
        WHERE m.learner_id=%s AND m.deleted_at IS NULL AND c.source_system='old_lms'
          AND c.source_course_ref ~ '^[0-9]+$'{selection}
        ORDER BY c.source_course_title,c.id''', params)
    from learner_api.legacy_course_progress import public_reference
    for course in courses:
        reference = public_reference(course.pop('legacy_course_progress', None), owner, course)
        course.pop('source_learner_id', None)
        if reference is not None:
            course['legacyProgressReference'] = reference
    return courses


def source_subjects(learner_id, summarize, *, owner=None, records=None, overview_only=False, include_totals=True, include_ledger=True,
                    course_ids=None, module_ids=None, completion=None, preserve_undated_sections=False):
    """Owned course catalogue with progress, or a compact recorded overview."""
    from learner_api.course_catalogue_display import read_export_placements, catalogue_display_context
    owner = owner if owner is not None else profile(learner_id)
    if owner is None:
        raise ServiceError('The consolidated learner identity needs review.', 'identity_review_required', 409)
    # Filter membership before loading a selected module's catalogue. Keep the
    # complete canonical fact set supplied by the caller for lineage/dedupe.
    courses = owned_source_courses(owner, course_ids=course_ids, module_ids=module_ids)
    catalogue_columns = ("a.source_activity_id,c.source_course_ref" if overview_only else
        '''a.id,a.source_course_id,a.source_activity_id,a.source_activity_kind,
        a.source_activity_title,a.source_activity_type,a.source_section_ref,a.source_section_title,a.curriculum_component_ref,
        c.source_course_ref,c.source_course_title,c.curriculum_module_ref,a.source_position AS position,
        jsonb_build_object('quiz_id',a.source_payload->'quiz_id',
            'activity_id',a.source_payload->'activity_id','parent_activity_id',a.source_payload->'parent_activity_id',
            'section_title',a.source_payload->'section_title',
            'section_order',coalesce(a.source_payload->'section_order',a.source_payload#>'{live_catalogue_recovery,section_order}'),
            'component_order',coalesce(a.source_payload->'component_order',a.source_payload#>'{live_catalogue_recovery,component_order}'),
            'created_at',a.source_payload->'created_at','created_at_utc',a.source_payload->'created_at_utc') AS source_payload,
        EXISTS (SELECT 1 FROM curriculum.source_materials m
            WHERE m.material_id=a.source_material_id AND m.source_system=a.source_system
              AND m.deleted_at IS NULL) AS material_available''')
    catalogue = query(f'''SELECT {catalogue_columns}
        FROM curriculum.source_activities a
        JOIN curriculum.source_courses c ON c.id=a.source_course_id AND c.deleted_at IS NULL
        WHERE a.source_course_id=ANY(%s) AND a.deleted_at IS NULL
          AND a.source_system='old_lms'
        ORDER BY c.id,a.source_position NULLS LAST,a.id''', [[c['id'] for c in courses]]) if courses else []
    if not overview_only:
        catalogue = catalogue_display_context(catalogue, read_export_placements(query, courses),
            **({'preserve_undated_sections': True} if preserve_undated_sections else {}))
    records = entries_for(owner) if records is None else records
    items, subjects, links = recorded_course_items(courses, catalogue, records,
        overview_only=overview_only, include_catalogue=not overview_only,
        **({'completion': completion} if completion is not None else {}))
    if overview_only:
        return {'progress_basis': 'recorded_activities', 'subjects': subjects,
                'activities': [{key: item[key] for key in ('activity_id', 'group_id', 'completed')}
                               for item in items]}
    result = {'source': 'canonical', 'source_status': 'historical',
        'progress_basis': 'catalogue_activities',
        'learner_name': owner['name'], 'aptem_id': owner['aptem_id'],
        'subjects': subjects, **summarize(items)}
    if not include_totals:
        result['activity_sources'] = {key: values[0] for key, values in links.items() if len(values) == 1}
        return result
    total = round(sum(recorded_seconds(r) for r in records if counts_as_actual(r)) / 3600, 4)
    result.update(recorded_otjh_total=total, audit_lms_actual=total,
        audit_ksb_evidenced=len({k for r in records if counts_as_actual(r) for k in r['ksbs']}),
        direct_otjh_activities=[])
    if include_ledger:
        result['canonical_otjh_activities'] = otjh_activities(records)
    result['activity_sources'] = {key: values[0] for key, values in links.items() if len(values) == 1}
    result['activity_source_issues'] = {key: 'ambiguous_lineage' for key, values in links.items() if len(values) != 1}
    canonical_modules = {
        str(record.get('module_ref') or record.get('module_title') or '').strip()
        for record in records
        if str(record.get('module_ref') or record.get('module_title') or '').strip()
    }
    result['module_count'] = max(len(subjects), len(canonical_modules))
    result['unresolved_source_routes'] = sum(len(values) != 1 for values in links.values())
    from learner_api import journal_sources
    journal = journal_sources.enabled()
    if journal:
        # The official programme total and nothing else: review time is
        # reported on its own below, never added to it.
        from .official_hours import official_planned_hours
        result['audit_tp_planned'] = official_planned_hours(owner)
    else:
        monthly_targets = targets_for(owner)
        result['audit_tp_planned'] = sum(monthly_targets.values()) if monthly_targets else None
    from coach_api.migrated_otjh import planned_hours_bulk
    review_planned = planned_hours_bulk([owner]).get(owner['enrolment_id'], 0)
    if review_planned:
        result['review_planned_otjh'] = review_planned
        if not journal and result.get('audit_tp_planned') is not None:
            result['audit_tp_planned'] += review_planned
    return result


def recorded_activity_schedule(record, course):
    """Display owned course placement without rewriting reporting timestamps."""
    from datetime import timedelta

    at = local_instant(record.get('reporting_started_at') or record.get('reporting_ended_at'))
    day = at.date() if at else None
    monday = day - timedelta(days=day.weekday()) if day else None
    placement = source_payload_metadata(record.get('source_payload')).get('course_display_placement')
    introduction = (isinstance(placement, dict)
        and str(placement.get('course_id')) == str(course)
        and placement.get('section') == 'introduction')
    return {'date': day.isoformat() if day else None,
        'month': record.get('reporting_month'),
        'week_start': monday.isoformat() if monday else None,
        'week_end': (monday + timedelta(days=6)).isoformat() if monday else None,
        'date_source': 'introduction' if introduction else 'consolidated_record'}


def recorded_source_key(source):
    """Resolve a course-qualified legacy identity only inside its stored route.

    Older imports used one global material/quiz key per learner. A component
    reused by two courses needs distinct source rows, while catalogue IDs and
    learner-facing material links retain the original typed component ID.
    """
    course = str(source.get('source_course_ref') or '')
    reference = str(source.get('source_activity_id') or '')
    if reference.startswith('course:'):
        match = re.fullmatch(r'course:([1-9]\d*):((?:material|quiz):[1-9]\d*)', reference)
        if not match or source.get('source_system') != 'old_lms' or match[1] != course:
            return None
        reference = match[2]
    return course, reference


def learner_course_catalogue(courses, catalogue):
    """Keep restored legacy components within their verified learner/course scope.

    Explicit exclusions are stored on the owned historical membership. This is
    not a snapshot whitelist: later assignments remain visible by default.
    """
    excluded = set()
    for course in courses:
        scope = course.get('verified_catalogue_scope')
        if scope is None:
            continue
        # Raw SQL returns JSON text under the application's PostgreSQL loaders.
        scope = decoded(scope)
        course_ref = str(course['source_course_ref'])
        if (not isinstance(scope, dict) or scope.get('version') != 1
                or scope.get('basis') != 'verified-legacy-account-inventory'
                or scope.get('course_ref') != course_ref
                or not isinstance(scope.get('excluded_activity_refs'), list)
                or any(not isinstance(ref, str) or not re.fullmatch(r'(?:material|quiz):[1-9]\d*', ref)
                       for ref in scope['excluded_activity_refs'])):
            raise ServiceError('The verified learner course scope needs review.',
                               'catalogue_scope_review_required', 409)
        excluded.update((course_ref, ref) for ref in scope['excluded_activity_refs'])
    return [item for item in catalogue
            if (str(item['source_course_ref']), item['source_activity_id']) not in excluded]


def course_record_placements(definitions, records, *, include_catalogue=False):
    """Canonical course allocation, shared by aggregate and activity readers."""
    for record in records:
        placements = {}
        for source in record.get('sources') or []:
            key = recorded_source_key(source)
            if source.get('source_system') == 'old_lms' and key in definitions:
                placements.setdefault(key if include_catalogue else key[0], definitions[key])
        # Imported journal rows and new attempts retain a typed course/material
        # reference in the consolidated payload. Explicit source links take
        # precedence, even when their course is outside this learner's catalogue.
        has_source_route = any(s.get('source_system') == 'old_lms'
            and s.get('source_course_ref') and s.get('source_activity_id')
            for s in record.get('sources') or [])
        if not has_source_route:
            journals = record.get('journal_routes') or []
            routes = set()
            if journals:
                for journal in journals:
                    group, activity = str(journal.get('group_id') or ''), str(journal.get('activity_id') or '')
                    ref = str(journal.get('source_ref') or '')
                    # The journal's la namespace identifies materials, not
                    # standalone quizzes or attendance with a coincident ID.
                    if group.isdigit() and activity.isdigit() and ref == f'la:{group}:{activity}':
                        routes.add((group, 'material:' + activity))
                    else:
                        routes.add(None)
                key = next(iter(routes)) if len(routes) == 1 else None
                if key is None and None not in routes and len({route[0] for route in routes}) == 1:
                    # A canonical record can merge multiple journal materials
                    # within one course. Retain its documented primary material
                    # and count the canonical hours once, not once per journal row.
                    ref = str(source_payload_metadata(record.get('source_payload')).get('original_source_ref') or '')
                    match = re.fullmatch(r'la:(\d+):(\d+)', ref)
                    primary = (match[1], 'material:' + match[2]) if match else None
                    key = primary if primary in routes else None
            else:
                ref = str(source_payload_metadata(record.get('source_payload')).get('original_source_ref') or '')
                match = re.fullmatch(r'la:(\d+):(\d+)', ref)
                key = (match[1], 'material:' + match[2]) if match else None
            keys = routes if (include_catalogue and journals and routes and None not in routes
                              and len({route[0] for route in routes}) == 1) else {key}
            for route in sorted(keys, key=lambda route: (route != key, str(route))):
                if route in definitions:
                    placements.setdefault(route if include_catalogue else route[0], definitions[route])
        yield record, list(placements.values())


def recorded_course_items(courses, catalogue, records, *, overview_only=False, include_catalogue=False, completion=None):
    """Allocate a final record once per course, using exact catalogue lineage.

    Historical/component guesses do not substitute for learner source links.
    A quiz and material sharing a numeric ID remain distinct activities.
    """
    from learner_api.course_catalogue_display import retain_learner_schedule
    # Learner-specific fallback dates must not leak into another learner's
    # shared/cached catalogue definitions.
    catalogue = [dict(d) for d in learner_course_catalogue(courses, catalogue)]
    by_course = {str(c['source_course_ref']): [] for c in courses}
    definitions = {(str(d['source_course_ref']), d['source_activity_id']): d for d in catalogue
                   if str(d['source_course_ref']) in by_course}
    definitions_by_course = {ref: [] for ref in by_course}
    for (ref, _), definition in definitions.items():
        definitions_by_course[ref].append(definition)
    catalogue_counts = {}
    for definition in catalogue:
        ref = str(definition['source_course_ref'])
        catalogue_counts[ref] = catalogue_counts.get(ref, 0) + 1
    links = {}
    for record, placements in course_record_placements(definitions, records, include_catalogue=include_catalogue):
        counted_courses = set()
        for definition in placements:
            course = str(definition['source_course_ref'])
            completed = counts_as_completed(record, include_source_evidence='completed' in record)
            if completion is not None:
                completed = completion(record, definition, completed)
            if include_catalogue and not overview_only and not record.get('hours_only'):
                retain_learner_schedule(definition, record,
                    completed=completed)
            if overview_only:
                if record.get('hours_only'):
                    continue
                by_course[course].append({'activity_id': f"record:{course}:{record['id']}",
                    'group_id': int(course),
                    'completed': completed})
                continue
            kind, _, ident = definition['source_activity_id'].partition(':')
            numeric = ident.isdigit()
            accepted = counts_as_actual(record)
            count_hours = course not in counted_courses
            counted_courses.add(course)
            item = {'activity_id': (f"catalogue:{course}:{definition['source_activity_id']}"
                                    if include_catalogue else f"record:{course}:{record['id']}"),
                'source_activity_id': int(ident) if numeric else 0, 'group_id': int(course),
                'group_name': definition['source_course_title'],
                'activity': record.get('component_title') or definition['source_activity_title'],
                'category': definition.get('source_activity_type') or kind,
                'catalogue_kind': kind, 'can_open_material': numeric and kind == 'material',
                'section_title': definition.get('source_section_title'),
                'position': definition.get('position') or 0,
                **recorded_activity_schedule(record, course),
                'completed': completed,
                'historical_completed': accepted,
                'actual': recorded_seconds(record) / 3600 if accepted and count_hours else 0,
                'hours_mapped': accepted and count_hours and any(p.get('actual_seconds') is not None for p in allocations(record)),
                'planned': record.get('journal_planned_hours', 0) if count_hours else 0,
                'planned_hours_mapped': count_hours and 'journal_planned_hours' in record, 'has_result': True,
                'status': record.get('activity_status'),
                'quiz_score': float(record['achieved_score']) if record.get('achieved_score') is not None else None,
                'quiz_maximum_score': float(record['total_score']) if record.get('total_score') is not None else None}
            if include_catalogue:
                # Preserve the existing primary placement for evidence links.
                item['record_ids'] = [str(record['id'])] if count_hours else []
            by_course[course].append(item)
            component = definition.get('curriculum_component_ref')
            module = definition.get('curriculum_module_ref')
            if component and module and item['can_open_material']:
                link = {'module_id': module, 'group_id': int(course), 'activity_id': int(ident)}
                if link not in links.setdefault(component, []):
                    links[component].append(link)
    subjects, items = [], []
    for course in courses:
        ref = str(course['source_course_ref'])
        activity = by_course[ref]
        course_definitions = definitions_by_course[ref]
        if include_catalogue:
            activity = catalogue_items_with_progress(course_definitions, activity)
            for definition in course_definitions:
                kind, _, ident = definition['source_activity_id'].partition(':')
                component, module = definition.get('curriculum_component_ref'), definition.get('curriculum_module_ref')
                if component and module and kind == 'material' and ident.isdigit():
                    link = {'module_id': module, 'group_id': int(ref), 'activity_id': int(ident)}
                    if link not in links.setdefault(component, []):
                        links[component].append(link)
        if not activity and not include_catalogue:
            continue
        subjects.append({'id': int(ref), 'name': course['source_course_title'],
            **({'legacyProgressReference': course['legacyProgressReference']}
               if course.get('legacyProgressReference') is not None else {}),
            'module_id': course.get('curriculum_module_ref'),
            **({} if overview_only else {
                'catalogue_count': catalogue_counts.get(ref, 0),
                'accepted_hours': round(sum(a['actual'] for a in activity), 6)})})
        items.extend(activity)
    return items, subjects, links


def catalogue_items_with_progress(definitions, recorded):
    """Keep one stable card per catalogue component, including unstarted work."""
    from learner_api.course_catalogue_display import apply_catalogue_display
    items = {}
    for definition in definitions:
        course = str(definition['source_course_ref'])
        kind, _, ident = definition['source_activity_id'].partition(':')
        key = f"catalogue:{course}:{definition['source_activity_id']}"
        items[key] = {'activity_id': key, 'source_activity_id': int(ident) if ident.isdigit() else 0,
            'group_id': int(course), 'group_name': definition['source_course_title'],
            'activity': definition['source_activity_title'],
            'category': definition.get('source_activity_type') or kind, 'catalogue_kind': kind,
            'can_open_material': kind == 'material' and ident.isdigit(),
            'section_title': definition.get('source_section_title'), 'position': definition.get('position') or 0,
            'date': None, 'month': None, 'week_start': None, 'week_end': None, 'date_source': 'undated',
            'completed': False, 'historical_completed': False, 'actual': 0, 'planned': 0,
            'hours_mapped': False, 'planned_hours_mapped': False, 'has_result': False,
            'status': 'Not started', 'quiz_score': None, 'quiz_maximum_score': None, 'record_ids': []}
    for record in recorded:
        item = items[record['activity_id']]
        if not item['has_result'] or (bool(record['completed']), record.get('date') or '') >= (
                bool(item['completed']), item.get('date') or ''):
            for field in ('date', 'month', 'week_start', 'week_end', 'date_source', 'status'):
                item[field] = record.get(field)
        for field in ('completed', 'historical_completed', 'hours_mapped', 'planned_hours_mapped', 'has_result'):
            item[field] |= record[field]
        for field in ('actual', 'planned'):
            item[field] += record[field]
        item['record_ids'].extend(value for value in record['record_ids'] if value not in item['record_ids'])
        score, maximum = record['quiz_score'], record['quiz_maximum_score']
        if score is not None and maximum and (not item['quiz_maximum_score']
                or score / maximum > item['quiz_score'] / item['quiz_maximum_score']):
            item['quiz_score'], item['quiz_maximum_score'] = score, maximum
        if item['completed']:
            item['status'] = 'Completed'
    return apply_catalogue_display(list(items.values()), definitions)


def ksb_point_definition(record, code):
    """Only an unambiguous stored link may enrich an activity/code label."""
    matches = {(str(item.get('ksb_definition_id')), item.get('definition_code'))
               for item in record.get('ksb_definitions') or []
               if item.get('ksb_code') == code and item.get('ksb_definition_id') is not None}
    if len(matches) != 1:
        return {'ksbDefinitionId': None, 'definitionCode': None}
    definition_id, definition_code = next(iter(matches))
    return {'ksbDefinitionId': definition_id, 'definitionCode': definition_code}


def point_ratio(done, total):
    """Canonical Student point counts and percentage (also used by Coach)."""
    from learner_api.ksb_points import point_ratio as shared_ratio
    return shared_ratio(done, total)


def read_ksb_point_counts(learner_id):
    """Stored ledger pairs plus the existing reviewed native-assignment projection.

    Native saves have no consolidated seconds/decision yet. Their raw accepted
    default is not a tutor decision, and superseded attempts are evidence, not
    additional credit. Keep imported/consolidated pairs on the existing path.
    """
    from .progress_cache import value
    native = query('''SELECT p.id,l.enrolment_id
        FROM "Learner".learner_progress_entries p
        JOIN "Learner".learners l ON l.id=p.learner_id
        WHERE p.learner_id=%s AND p.deleted_at IS NULL AND p.component_type='assignment'
          AND p.component_link_source IN ('direct','quiz_ref')
          AND coalesce(p.source_system,'')='' AND p.actual_seconds IS NULL
          AND NOT EXISTS (SELECT 1 FROM "Learner".learner_activity_reporting_segments s
                          WHERE s.progress_id=p.id AND s.learner_id=p.learner_id)''', [learner_id])
    native_ids = [item['id'] for item in native]
    sql = point_counts_sql(exclude_native=True)
    alias = repository._query_alias.get() or repository.DB
    counts = value(sql, [alias, native_ids], learner_id, lambda: query(sql, [learner_id, native_ids]))
    if not native:
        return counts
    owner = require_profile(native[0]['enrolment_id'])
    if int(owner['id']) != int(learner_id):
        raise ServiceError('The learner progress owner is ambiguous.', 'ssot_identity_required', 409)
    from .ksb_domain import official_progress_relation
    official = query(f'''SELECT k.progress_id,k.ksb_code AS code,
        k.ksb_description AS description FROM {official_progress_relation()} k
        WHERE k.progress_id=ANY(%s) ORDER BY k.progress_id,k.position''', [native_ids])
    descriptions = {item['code']: item['description'] for item in official}
    eligible = {}
    for item in official:
        eligible.setdefault(item['progress_id'], set()).add(item['code'])
    # Do not cache tutor decisions under the progress-only cache version.
    # entries_for reuses the same retry/marking rules as the learner dashboard.
    projected = [record for record in entries_for(owner, lineage_only=True)
                 if record['id'] in native_ids]
    by_code = {item['code']: dict(item) for item in counts}
    for record in projected:
        for code in set(record.get('ksbs') or []) & eligible.get(record['id'], set()):
            item = by_code.setdefault(code, {'code': code, 'description': descriptions.get(code, ''),
                                             'evidenceCount': 0, 'completed': 0, 'pointsAchieved': 0})
            item['evidenceCount'] += 1
            item['pointsAchieved'] += record.get('accepted') is True
            item['completed'] += counts_as_completed(record)
    return list(by_code.values())


def metrics_from_records(records, monthly_targets, *, include_ksb_points=False):
    """Count final activity records once, using accepted evidence only for hours.

    KSB points retain the shared activity/code definition; they are not a claim
    that the learner has achieved the entire programme's KSB framework.
    """
    # A configured review allowance contributes hours, not a taught activity
    # or a KSB achievement. Keep programme completion denominators unchanged.
    records = list(records)
    main_records = main_programme_records(records)
    counted = [item for item in main_records if item.get('kind') not in {'migrated_review', 'native_review', 'weekly_page_reading'} and not item.get('hours_only')]
    accepted = [item for item in main_records if item.get('accepted') is True]
    completed = [item for item in counted if counts_as_completed(
        item, include_source_evidence='completed' in item)]
    ratio = point_ratio
    # FC-05 gives Free Course KSB evidence its own relation and projection.
    # Programme KSB metrics use the same hard boundary as hours/completion.
    ksb_counted = counted
    codes = {}
    for item in ksb_counted:
        for code in set(item.get('ksbs') or []):
            counts = codes.setdefault(code, [0, 0])
            counts[0] += item.get('ksb_evidence_accepted', item.get('accepted')) is True
            counts[1] += 1
    actual = round(sum(recorded_seconds(item) for item in accepted) / 3600, 4)
    from learner_api import journal_sources
    planned = round(sum(monthly_targets.values()), 4) if monthly_targets or journal_sources.enabled() else None
    result = {
        'migrated': True, 'aptem_planned_total': planned,
        'programme': {**ratio(len(completed), len(counted)), 'historicalCompleted': sum(item.get('accepted') is True for item in counted)},
        'otjh': {'historical': actual, 'new': 0, 'actual': actual,
                 'completed_actual': actual, 'planned': planned},
        'ksb': {**ratio(sum(v[0] for v in codes.values()), sum(v[1] for v in codes.values())),
                'historicalCompleted': sum(v[0] for v in codes.values()),
                'codes': [{'code': code, **ratio(*counts)} for code, counts in sorted(codes.items())]},
        '_ksb_evidence_sources': [],
    }
    if include_ksb_points:
        # Expand the very same activity/code pairs counted above. A completion
        # belongs to this activity, never to every activity sharing its code.
        result['ksb']['points'] = [
            {'activityId': str(item['id']), 'code': code,
             **ksb_point_definition(item, code),
             'completed': item.get('ksb_evidence_accepted', item.get('accepted')) is True,
             'title': item.get('component_title') or None,
             'type': item.get('component_type') or item.get('kind') or None,
             'module': item.get('module_title') or None,
             'status': item.get('activity_status') or None,
             'source': item.get('source_system') or None,
             'completedAt': (item.get('submitted_at') or item.get('reporting_ended_at'))
                 if item.get('ksb_evidence_accepted', item.get('accepted')) is True else None,
             'componentId': item.get('component_ref') or None}
            for item in ksb_counted for code in sorted(set(item.get('ksbs') or []))
        ]
    return result


def metrics(learner_id, *, owner=None, records=None, targets=None):
    """Return verified canonical dashboard metrics for one learner.

    ``owner`` is this learner's already-verified ``require_profile`` row.
    ``records`` may reuse that owner's ledger in the same request/perspective.
    """
    owner = require_profile(learner_id) if owner is None else owner
    from learner_api import journal_sources
    # Only counts and hours leave here, so raw evidence bodies are not loaded.
    records = entries_for(owner, lineage_only=True) if records is None else records
    # Aggregate readers may already own the exact programme-scoped target map.
    # Reusing it avoids a duplicate remote round trip without changing the
    # metrics rule or accepting a target from another canonical owner.
    targets = targets_for(owner) if targets is None else targets
    result = metrics_from_records(records, targets)
    if journal_sources.enabled():
        planned = programme_planned_hours(learner_id, owner=owner)
        result['otjh']['planned'] = planned
        result['aptem_planned_total'] = planned
    from coach_api.migrated_otjh import planned_hours_bulk, include_planned
    review_hours = planned_hours_bulk([owner]).get(owner['enrolment_id'], 0)
    if journal_sources.enabled():
        # Preserve the descriptive contract independently of the official total.
        if review_hours:
            result['otjh']['review_planned'] = review_hours
        return result
    return include_planned(result, review_hours)


def otjh_summary_bulk(learner_ids):
    """Profile OTJH facts in bounded reads, without content/KSB hydration.

    Accepted seconds belong to progress rows, not their source snapshots,
    segments or assignment-only submissions. Native Extra Activities therefore
    contribute only through their linked Progress row. The plan uses the same scoped monthly
    targets as Monthly Logs and the Coach Profile (not Created_users.Planned_hours).
    Invalid or ambiguous identities remain unavailable, just as in metrics().
    """
    from .canonical_hours import full_hour_projection_ids, pending_hour_records
    enrolment_ids = list(dict.fromkeys(int(value) for value in learner_ids if value is not None))
    if not enrolment_ids:
        return {}
    candidates = {}
    # "Learner".learners no longer stores the programme name. Derive it from the
    # canonical programme id: a scalar subquery keeps exactly one row per profile
    # (the identity check below rejects any other count), and a blank, unknown or
    # duplicated programme id yields NULL rather than an arbitrary name.
    for owner in query('''SELECT l.id,l.enrolment_id,l.aptem_id,l.programme_id,
        (SELECT CASE WHEN count(*) = 1 THEN min(p.name) END
           FROM curriculum.programmes p
          WHERE p.programme_id = l.programme_id
            AND btrim(coalesce(l.programme_id, '')) <> '') AS programme,
        l.email,l.start_date,l.end_date,l.learner_type,
        u.id AS account_record_id,u."Email" AS account_email,u.aptem_id AS account_aptem_id,
        EXISTS(SELECT 1 FROM "Learner".progress_transfer_requests t WHERE t.enrolment_id=l.enrolment_id) AS progress_transfer_active
        FROM "Learner".learners l
        LEFT JOIN enrolment."Created_users" u ON u.id=l.enrolment_id
        WHERE l.enrolment_id=ANY(%s)''', [enrolment_ids]):
        candidates.setdefault(int(owner['enrolment_id']), []).append(owner)
    result = {enrolment_id: None for enrolment_id in enrolment_ids}
    owners = {}
    for enrolment_id, matches in candidates.items():
        if len(matches) != 1:
            continue
        try:
            owners[enrolment_id] = _validated_profile(matches[0])
        except ServiceError:
            continue
    if not owners:
        return result
    profile_ids = [int(owner['id']) for owner in owners.values()]
    projected_profiles = full_hour_projection_ids(owners.values(), completion_history=False)
    records = {profile_id: [] for profile_id in profile_ids}
    # Aggregate before transfer: full caseloads can contain many historical rows.
    # Mirror number(): ignore non-finite values and clamp negative seconds to 0.
    for item in query('''SELECT p.learner_id,
        SUM(CASE WHEN actual_seconds::text IN ('NaN','Infinity','-Infinity')
                 THEN 0 ELSE GREATEST(COALESCE(actual_seconds,0),0) END) AS actual_seconds
        FROM "Learner".learner_progress_entries p
        WHERE p.learner_id=ANY(%s) AND p.deleted_at IS NULL AND p.accepted IS TRUE
          AND ''' + main_programme_progress_sql('p') + '''
        GROUP BY p.learner_id''', [profile_ids]):
        records[int(item['learner_id'])].append({**item, 'accepted': True})
    pending_by_owner = pending_hour_records(
        owner for owner in owners.values() if int(owner['id']) not in projected_profiles)
    for profile_id, pending in pending_by_owner.items():
        records[profile_id].extend(pending)
    from learner_api.attendance_otjh import read_bulk, aggregate_delta
    attendance = read_bulk([owner for owner in owners.values() if int(owner['id']) not in projected_profiles], query)
    for profile_id, facts in attendance.items():
        if profile_id in projected_profiles:
            continue
        delta = aggregate_delta(facts, pending_by_owner.get(profile_id, []))
        if delta:
            # This total already contains the replaced saved/pending allocation.
            total = sum(recorded_seconds(record) for record in records[profile_id] if counts_as_actual(record))
            records[profile_id] = [{'actual_seconds': max(0, total + delta), 'accepted': True}]
    targets = {profile_id: {} for profile_id in profile_ids}
    for item in query('''SELECT DISTINCT ON (t.learner_id,t.report_month)
        t.learner_id,t.report_month,t.target_hours
        FROM "Learner".learner_monthly_targets t
        JOIN "Learner".learners l ON l.id=t.learner_id
        WHERE t.learner_id=ANY(%s) AND coalesce(t.programme_profile_id,'')=''
          AND (t.programme_id IS NULL OR t.programme_id IS NOT DISTINCT FROM l.programme_id)
        ORDER BY t.learner_id,t.report_month,
          (t.programme_id IS NOT DISTINCT FROM l.programme_id) DESC,
          t.updated_at DESC,t.id DESC''', [profile_ids]):
        if item['target_hours'] is not None:
            targets[int(item['learner_id'])][item['report_month']] = float(item['target_hours'])
    reconciled = entries_for_bulk(
        (owner for owner in owners.values() if int(owner['id']) in projected_profiles), hours_only=True)
    for enrolment_id, owner in owners.items():
        profile_id = int(owner['id'])
        if profile_id in projected_profiles:
            records[profile_id] = reconciled[profile_id]
        result[enrolment_id] = {
            'profile_id': profile_id,
            'start_date': owner.get('start_date'), 'end_date': owner.get('end_date'),
            **metrics_from_records(records[profile_id], targets[profile_id])['otjh'],
        }
    from coach_api.migrated_otjh import planned_hours_bulk
    review_hours = planned_hours_bulk(list(owners.values()))
    for enrolment_id, hours in review_hours.items():
        if not hours:
            continue
        result[enrolment_id]['review_planned'] = hours
        if result[enrolment_id]['planned'] is not None:
            result[enrolment_id]['planned'] += hours
    return result


def metrics_bulk(learner_ids, *, learner_workspace=False, include_ksb_points=False, as_of=None):
    """Return canonical metrics for a caseload without per-learner queries.

    Keys present with ``None`` identify a canonical record that failed identity
    validation.  Callers must not fall back to a different identity source for
    those learners; this preserves the single-learner fail-closed behaviour.
    """
    enrolment_ids = list(dict.fromkeys(
        int(value) for value in (learner_ids or []) if value is not None
    ))
    if not enrolment_ids:
        return {}

    owners = query(f'''SELECT l.id,l.enrolment_id,l.aptem_id,l.programme_id,l.full_name AS name,
        p.name AS programme,{_owner_coach_sql()},l.email,l.start_date,l.end_date,l.learner_type,
        u.id AS account_record_id,u."Email" AS account_email,u.aptem_id AS account_aptem_id,
        l.planned_hours AS programme_planned_hours,l.learner_start_date,l.learner_end_date,
        EXISTS(SELECT 1 FROM "Learner".progress_transfer_requests t WHERE t.enrolment_id=l.enrolment_id) AS progress_transfer_active
        FROM "Learner".learners l
        LEFT JOIN enrolment."Created_users" u ON u.id=l.enrolment_id
        LEFT JOIN curriculum.programmes p ON p.programme_id=l.programme_id
        WHERE l.enrolment_id=ANY(%s)''', [enrolment_ids])
    owner_candidates = {}
    for owner in owners:
        owner_candidates.setdefault(int(owner['enrolment_id']), []).append(owner)

    result = {enrolment_id: None for enrolment_id in owner_candidates}
    valid_owners = {}
    for enrolment_id, candidates in owner_candidates.items():
        if len(candidates) != 1:
            continue
        try:
            valid_owners[enrolment_id] = _validated_profile(candidates[0])
        except ServiceError:
            continue
    if not valid_owners:
        return result

    learner_profile_ids = [int(owner['id']) for owner in valid_owners.values()]
    # Only counts, hours and KSB points leave here: the learner's free-text
    # feedback is never read, and absent lineage keys read the same as null
    # ones (every consumer uses .get / `or {}`). A coach caseload is ~20k rows.
    progress_rows = query('''SELECT p.learner_id AS owner_id,p.id,p.kind,
        p.module_title,p.component_ref,p.component_title,p.component_type,p.quiz_ref,
        p.passed,p.reported_time,p.submitted_at,p.declared_completed_at,p.started_at,
        p.time_tracking_source,p.claimed_seconds,p.verified_seconds,p.expected_otjh,
        p.source_system,p.component_link_source,p.actual_seconds,p.accepted,
        p.reporting_started_at,p.reporting_ended_at,p.reporting_month,
        p.achieved_score,p.total_score,p.activity_status,
        p.free_course_ref,p.free_component_ref,
        CASE WHEN jsonb_typeof(p.source_payload)='object'
             THEN jsonb_strip_nulls(jsonb_build_object('retakeTimeChoice',p.source_payload->'retakeTimeChoice','original_source_ref',p.source_payload->>'original_source_ref'))
             ELSE '{}'::jsonb END AS source_payload
        FROM "Learner".learner_progress_entries p
        WHERE p.learner_id=ANY(%s) AND p.deleted_at IS NULL
        ORDER BY p.learner_id,p.reporting_month,p.reporting_started_at NULLS LAST,p.id''',
        [learner_profile_ids])
    records_by_learner = {profile_id: [] for profile_id in learner_profile_ids}
    records_by_progress = {}
    for payload in progress_rows:
        owner_id = int(payload.pop('owner_id'))
        payload.update(ksbs=[], segments=[], sources=[], historical_components=[])
        payload['completed'] = counts_as_completed(payload)
        records_by_learner.setdefault(owner_id, []).append(payload)
        records_by_progress[int(payload['id'])] = payload

    progress_ids = list(records_by_progress)
    if progress_ids:
        definition_columns = ",k.standard_ksb_id::text AS ksb_definition_id,k.ksb_code AS definition_code" if include_ksb_points else ''
        for item in query(f'''WITH canonical AS MATERIALIZED (
            SELECT p.id,p.learner_id,p.free_course_ref,p.free_component_ref
            FROM "Learner".learner_progress_entries p
            WHERE p.learner_id=ANY(%s) AND p.id=ANY(%s) AND p.deleted_at IS NULL
        ) SELECT k.progress_id,k.ksb_code{definition_columns}
            FROM {official_progress_relation(progress_relation='canonical')} k
            ORDER BY k.progress_id,k.position''', [learner_profile_ids, progress_ids]):
            record = records_by_progress.get(int(item['progress_id']))
            if record is not None:
                record['ksbs'].append(item['ksb_code'])
                if include_ksb_points:
                    record.setdefault('ksb_definitions', []).append(item)
        for item in query('''SELECT progress_id,to_jsonb(s) AS payload
            FROM "Learner".learner_activity_reporting_segments s
            WHERE progress_id=ANY(%s) ORDER BY progress_id,segment_order,id''', [progress_ids]):
            record = records_by_progress.get(int(item['progress_id']))
            if record is not None:
                record['segments'].append(decoded(item['payload'], {}))
        for item in query('''SELECT s.canonical_progress_id AS progress_id,
            s.id AS source_id,s.source_system,s.source_activity_id,s.completed,
            c.source_course_ref,c.id AS source_course_id,
            c.source_course_title AS course_title,a.id AS catalogue_id,
            coalesce(nullif(s.curriculum_component_ref,''),a.curriculum_component_ref) AS component_ref,
            c.curriculum_module_ref AS module_ref,c.curriculum_group_ref AS group_ref,
            a.source_activity_kind,s.activity_status,s.completed
            FROM "Learner".learner_activity_sources s
            LEFT JOIN curriculum.source_activities a
              ON a.id=s.source_catalog_activity_id AND a.deleted_at IS NULL
            LEFT JOIN curriculum.source_courses c
              ON c.id=a.source_course_id AND c.deleted_at IS NULL
            WHERE s.canonical_progress_id=ANY(%s) AND s.deleted_at IS NULL
            ORDER BY s.canonical_progress_id,s.id''', [progress_ids]):
            progress_id = int(item.pop('progress_id'))
            record = records_by_progress.get(progress_id)
            if record is not None:
                record['sources'].append(item)
        for item in query('''SELECT link.progress_id,to_jsonb(h) AS payload
            FROM "Learner".learner_progress_historical_components link
            JOIN curriculum.historical_components h ON h.id=link.historical_component_ref
              AND h.deleted_at IS NULL AND h.historical_only=true
            WHERE link.progress_id=ANY(%s) ORDER BY link.progress_id,h.id''', [progress_ids]):
            record = records_by_progress.get(int(item['progress_id']))
            if record is not None:
                record['historical_components'].append(decoded(item['payload'], {}))

    current_by_enrolment = current_records_bulk(valid_owners.values(), records_by_learner)
    from learner_api.attendance_otjh import read_bulk, projection
    attendance = read_bulk(valid_owners.values(), query, now=as_of)
    target_rows = query('''SELECT DISTINCT ON (t.learner_id,t.report_month)
        t.learner_id,t.report_month,t.target_hours
        FROM "Learner".learner_monthly_targets t
        JOIN "Learner".learners l ON l.id=t.learner_id
        WHERE t.learner_id=ANY(%s) AND coalesce(t.programme_profile_id,'')=''
          AND (t.programme_id IS NULL OR t.programme_id IS NOT DISTINCT FROM l.programme_id)
        ORDER BY t.learner_id,t.report_month,
          (t.programme_id IS NOT DISTINCT FROM l.programme_id) DESC,
          t.updated_at DESC,t.id DESC''', [learner_profile_ids])
    targets_by_learner = {profile_id: {} for profile_id in learner_profile_ids}
    for target in target_rows:
        if target.get('target_hours') is not None:
            targets_by_learner.setdefault(int(target['learner_id']), {})[target['report_month']] = float(target['target_hours'])

    transfer_owners = [owner for owner in valid_owners.values() if owner.get('progress_transfer_active')]
    transferred = entries_for_bulk(transfer_owners) if transfer_owners else {}
    for enrolment_id, owner in valid_owners.items():
        records = progress_records_with_completion(
            records_by_learner.get(int(owner['id']), []),
            current_by_enrolment.get(enrolment_id, []),
        )
        if learner_workspace:
            # Match entries_for's learner journal completion rule, including
            # completed source activities that are excluded from OTJ hours.
            for record in records:
                record['completed'] = record.get('completed', record.get('accepted')) is True or any(
                    source.get('source_system') == 'old_lms' and source.get('completed') is True
                    for source in record.get('sources') or [])
        if owner.get('progress_transfer_active'):
            records = transferred[int(owner['id'])]
        else:
            records = projection(records, attendance[int(owner['id'])])
        if as_of is not None:
            from .progress_cutoff import records_as_of
            records = records_as_of(records, as_of)
        result[enrolment_id] = metrics_from_records(
            records,
            targets_by_learner.get(int(owner['id']), {}),
            include_ksb_points=include_ksb_points,
        )
        if learner_workspace:
            # The learner Overview uses the learner's official programme plan, not
            # the sum of monthly targets. Reuse the already-validated owner.
            planned = programme_planned_hours(enrolment_id, owner=owner)
            result[enrolment_id]['otjh']['planned'] = planned
            result[enrolment_id]['aptem_planned_total'] = planned
    from coach_api.migrated_otjh import planned_hours_bulk, include_planned
    for enrolment_id, hours in planned_hours_bulk(list(valid_owners.values())).items():
        if learner_workspace:
            if hours:
                result[enrolment_id]['otjh']['review_planned'] = hours
        else:
            include_planned(result[enrolment_id], hours)
    return result


def overlay_subjects(payload, records, summarize):
    """Use canonical progress, retaining owned course/material definitions.

    Match explicit namespaced course/activity lineage or a verified Curriculum
    component. Titles and unscoped numeric IDs are not links.
    """
    component_placements = {}
    for item in payload['activities']:
        if item.get('curriculum_component_ref'):
            component_placements.setdefault(item['curriculum_component_ref'], set()).add(
                (int(item['group_id']), int(item['source_activity_id'])))
    mapped = {}
    for record in records:
        keys = set()
        component = record.get('curriculum_component_ref') or record.get('component_ref')
        candidates = component_placements.get(component, set())
        if len(candidates) == 1:
            keys.update(candidates)
        for link in [*(record.get('sources') or []), *(record.get('historical_components') or [])]:
            course = str(link.get('source_course_ref') or '')
            activity = re.fullmatch(r'material:(\d+)', str(link.get('source_activity_id') or ''))
            if link.get('source_system') == 'old_lms' and course.isdigit() and activity:
                keys.add((int(course), int(activity[1])))
            component = link.get('component_ref') or link.get('curriculum_component_ref')
            candidates = component_placements.get(component, set())
            if len(candidates) == 1:
                keys.update(candidates)
        source = source_payload_metadata(record.get('source_payload'))
        match = re.fullmatch(r'la:(\d+):(\d+)', str(source.get('original_source_ref') or ''))
        key = (int(match[1]), int(match[2])) if match else None
        if not keys and key:
            keys.add(key)
        for key in keys:
            mapped.setdefault(key, []).append(record)
    items = []
    for original in payload['activities']:
        item = dict(original)
        matches = mapped.get((int(item['group_id']), int(item['source_activity_id'])), [])
        # Definitions remain available for learning, but imported results must
        # not override the final consolidated status/hours for this rollout.
        item.update(completed=False, historical_completed=False, has_result=bool(matches),
                    actual=0, hours_mapped=False, quiz_score=None, quiz_maximum_score=None,
                    best_score_percent=None, status='Not started')
        if matches:
            latest = max(matches, key=lambda r: (r.get('reporting_month') or '',
                         str(r.get('reporting_ended_at') or r.get('reporting_started_at') or ''), str(r['id'])))
            accepted = [r for r in matches if counts_as_actual(r)]
            recorded = [r for r in accepted if any(part.get('actual_seconds') is not None for part in allocations(r))]
            at = local_instant(latest.get('reporting_started_at') or latest.get('reporting_ended_at'))
            item.update(completed=any(
                counts_as_completed(r, include_source_evidence='completed' in r)
                for r in matches),
                        historical_completed=bool(accepted),
                        actual=sum(recorded_seconds(r) for r in recorded) / 3600,
                        hours_mapped=bool(recorded), status=latest.get('activity_status'),
                        month=latest.get('reporting_month'), date=at.date().isoformat() if at else None,
                        date_source='consolidated_record', week_start=None, week_end=None)
            if item['completed']:
                item['status'] = 'Completed'
            if latest.get('achieved_score') is not None:
                item.update(quiz_score=float(latest['achieved_score']),
                            quiz_maximum_score=float(latest['total_score']) if latest.get('total_score') is not None else None)
        items.append(item)
    result = {**payload, **summarize(items)}
    total = sum(recorded_seconds(r) for r in records if counts_as_actual(r)) / 3600
    result.update(recorded_otjh_total=round(total, 4), audit_lms_actual=round(total, 4),
                  audit_tp_planned=None, audit_ksb_evidenced=len({k for r in records if counts_as_actual(r) for k in r['ksbs']}),
                  direct_otjh_activities=[], canonical_otjh_activities=otjh_activities(records))
    return result
