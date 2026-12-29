"""Shared module hour attribution. No repairs, polling, or evidence writes."""
from collections import defaultdict
from html import unescape
from math import floor, isfinite
import re


def planned_hours(value):
    """Use Module Builder's whole-minute precision for each authored activity."""
    try:
        hours = float(value)
    except (TypeError, ValueError):
        return None
    return floor(hours * 60 + .5) / 60 if isfinite(hours) and hours >= 0 else None


def planned_module_sql(module_alias='m'):
    """Authored component minutes, using the learner's curriculum visibility."""
    from curriculum_api.canonical_read_sql import module_expected_otjh_sql
    return module_expected_otjh_sql(module_alias)


def attendance_module_ref(record):
    """Current hour ownership supplied by verified occurrence reconciliation.

    This never changes the saved module/component or its KSB evidence identity.
    Ordinary records cannot acquire a new owner from a title or an alias alone.
    """
    if (record.get('actual_basis') == 'live_attendance_credit'
            and record.get('attendance_occurrence_id')
            and record.get('accepted') is True
            and float(record.get('actual_seconds') or 0) > 0):
        return str(record.get('attendance_module_id') or '').strip()
    return ''


def module_record_index(records, modules, *, for_hours=False):
    by_id = {str(module['id']): module for module in modules}
    by_title = defaultdict(list)
    def title(value):
        return ' '.join(unescape(re.sub(r'<[^>]*>', '', str(value or ''))).split()).casefold()
    for mid, module in by_id.items():
        if title(module.get('title')):
            by_title[title(module['title'])].append(mid)
    grouped = defaultdict(list)
    for position, record in enumerate(records):
        mid = (attendance_module_ref(record) if for_hours else '') or str(record.get('module_ref') or '').strip()
        if mid and mid not in by_id:
            continue
        if not mid:
            # Some native quiz saves put the catalogue ID in module_title.
            # An exact ID is an identity, not a fuzzy course-name match.
            saved_title = str(record.get('module_title') or '').strip()
            matches = [saved_title] if saved_title in by_id else by_title.get(title(saved_title), [])
            mid = matches[0] if len(matches) == 1 else None
        if mid in by_id:
            grouped[mid].append((position, record))
    return by_id, grouped


def module_hour_summary(records, module, components):
    """The whole module total includes retained work; expose its split too."""
    from .canonical_learning import counts_as_actual, recorded_seconds, main_programme_records
    from .current_learning import is_unsynchronised_direct_save
    mid = str(module['id'])
    _, grouped = module_record_index(main_programme_records(records), [module], for_hours=True)
    current = {str(c['id']) for c in components}
    quizzes = defaultdict(set)
    for component in components:
        if component.get('quiz_id') is not None:
            quizzes[str(component['quiz_id'])].add(str(component['id']))
    total = historical = 0.0
    missing = historical_missing = 0
    for _, record in grouped[mid]:
        if not counts_as_actual(record):
            continue
        cid = str(record.get('curriculum_component_ref') or record.get('component_ref') or '')
        quiz = str(record.get('quiz_ref') or '').strip()
        quiz = str(int(quiz)) if quiz.isdigit() else quiz
        is_current = cid in current or (not cid and len(quizzes[quiz]) == 1)
        seconds = recorded_seconds(record)
        total += seconds
        # Native attempts omitted by the canonical retry/submission rules carry
        # no extra allocation. They must not hide a valid total as "unallocated".
        unallocated = record.get('actual_seconds') is None and not is_unsynchronised_direct_save(record)
        missing += unallocated
        if not is_current:
            historical += seconds
            historical_missing += unallocated
    return {'actual': total / 3600, 'historical': historical / 3600,
            'current': (total - historical) / 3600, 'unallocated': missing,
            'historical_unallocated': historical_missing}


def read_hour_records(owners, read):
    """Read selected owners' time facts, including cross-module retry lineage.

    Filtering to a module before reconciliation would count the same quiz
    differently from the learner's catalogue. Evidence bodies are not needed.
    """
    from .catalogue_fact_encoding import PROGRESS_FIELDS
    ids = [int(owner['id']) for owner in owners]
    if not ids:
        return []
    columns = ','.join('p.' + field for field in PROGRESS_FIELDS if field not in ('source_payload', 'actual_basis'))
    columns += ",to_jsonb(p)->>'actual_basis' AS actual_basis"
    slots = ','.join(['%s'] * len(ids))
    return read(f'''WITH selected AS (
        SELECT {columns},p.curriculum_component_ref,
            CASE WHEN jsonb_typeof(p.source_payload)='object' THEN
                jsonb_build_object('retakeTimeChoice',p.source_payload->'retakeTimeChoice',
                    'original_source_ref',p.source_payload->'original_source_ref')
                ELSE p.source_payload END AS source_payload
        FROM "Learner".learner_progress_entries p
        WHERE p.learner_id IN ({slots}) AND p.deleted_at IS NULL
    ), sources AS (
        SELECT s.canonical_progress_id AS id,jsonb_agg(jsonb_build_object(
            'source_system',s.source_system,'source_activity_id',s.source_activity_id,
            'source_course_ref',c.source_course_ref)) AS items
        FROM "Learner".learner_activity_sources s
        JOIN selected p ON p.id=s.canonical_progress_id AND p.learner_id=s.learner_id
        LEFT JOIN curriculum.source_activities a ON a.id=s.source_catalog_activity_id AND a.deleted_at IS NULL
        LEFT JOIN curriculum.source_courses c ON c.id=a.source_course_id AND c.deleted_at IS NULL
        WHERE s.deleted_at IS NULL GROUP BY s.canonical_progress_id
    ), history AS (
        SELECT link.progress_id AS id,jsonb_agg(jsonb_build_object(
            'source_system',h.source_system,'source_activity_id',h.source_activity_id,
            'source_course_ref',h.source_course_ref)) AS items
        FROM "Learner".learner_progress_historical_components link JOIN selected p ON p.id=link.progress_id
        JOIN curriculum.historical_components h ON h.id=link.historical_component_ref
            AND h.deleted_at IS NULL AND h.historical_only=true GROUP BY link.progress_id
    ) SELECT p.*,coalesce(s.items,'[]'::jsonb) AS sources,coalesce(h.items,'[]'::jsonb) AS historical_components
      FROM selected p LEFT JOIN sources s ON s.id=p.id LEFT JOIN history h ON h.id=p.id
      ORDER BY p.reporting_month,p.reporting_started_at NULLS LAST,p.id''', ids)


def project_module_hour_records(owners, records, read):
    """Use the learner's time/mark/retake and attendance rules in staff totals.

    All database reads are bounded to the supplied owners/entry IDs. Projection
    happens in memory, and never updates source timestamps or signed history.
    """
    from .canonical_learning import progress_records_with_completion
    from .current_learning import current_records_bulk
    from .attendance_otjh import read_bulk, projection
    from .progress_transfer_policy import frozen_records
    from .progress_transfer_store import decode
    owners = list(owners)
    if not owners:
        return {}
    by_owner = {int(owner['id']): [] for owner in owners}
    by_entry = {}
    for record in records:
        if int(record['learner_id']) in by_owner:
            record = {**record, **{key: list(decode(record.get(key)) or [])
                for key in ('segments', 'sources', 'historical_components')}}
            by_owner[int(record['learner_id'])].append(record)
            by_entry[record['id']] = record
    if by_entry:
        slots = ','.join(['%s'] * len(by_entry))
        owner_slots = ','.join(['%s'] * len(by_owner))
        segments = read(f'''SELECT progress_id,learner_id FROM "Learner".learner_activity_reporting_segments
            WHERE learner_id IN ({owner_slots}) AND progress_id IN ({slots})''', [*by_owner, *by_entry])
        for segment in segments:
            entry = by_entry.get(segment['progress_id'])
            if entry is not None and int(entry['learner_id']) == int(segment['learner_id']):
                entry['segments'].append({})
    enrolments = [owner['enrolment_id'] for owner in owners if owner.get('enrolment_id') is not None]
    states = defaultdict(lambda: {'records': [], 'items': []})
    if enrolments:
        slots = ','.join(['%s'] * len(enrolments))
        for saved in read(f'''SELECT r.enrolment_id,r.records,
            (SELECT jsonb_agg(jsonb_build_object('courseRef',i.course_ref))
             FROM "Learner".progress_transfer_items i
             WHERE i.request_id=r.id AND i.enrolment_id=r.enrolment_id) AS items
            FROM "Learner".progress_transfer_requests r WHERE r.enrolment_id IN ({slots})
            ORDER BY r.requested_at''', enrolments):
            state = states[int(saved['enrolment_id'])]
            state['records'].extend(decode(saved['records']) or [])
            state['items'].extend(decode(saved['items']) or [])
    for owner in owners:
        if int(owner.get('enrolment_id') or 0) in states:
            by_owner[int(owner['id'])] = frozen_records(by_owner[int(owner['id'])], states[int(owner['enrolment_id'])])
    projected = current_records_bulk(owners, by_owner, read=read)
    attendance = read_bulk(owners, read)
    result = {}
    for owner in owners:
        ident = int(owner['id'])
        state = states.get(int(owner.get('enrolment_id') or 0), {})
        current = progress_records_with_completion(by_owner[ident], projected.get(owner.get('enrolment_id'), []))
        if state:
            current = frozen_records(current, state)
        result[ident] = projection(current, attendance[ident],
            preserved_record_ids=[record['id'] for record in state.get('records', [])])
    return result
