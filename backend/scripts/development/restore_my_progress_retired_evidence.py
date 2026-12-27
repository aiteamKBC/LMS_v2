"""Bounded Production-reference retirements or exact active-hour corrections.

No Free Courses or assignment writes. Native attempts and attendance are excluded
by default; explicit source-retirement modes preserve their timing and registers.
Finalized hours require the separately approved four-record Aptem reference.
Default mode copies only deleted_at. Explicit hours-reference mode copies current
time/acceptance fields, preserving source payloads and original allocations.
Both modes retain signatures, original evidence and normal audit revisions.
Default is a read-only preview. Apply requires exact private reviewed preimages.
"""
import argparse
from collections import Counter
from copy import deepcopy
from datetime import datetime
import json
import os
from pathlib import Path
import sys
import traceback
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'docs/audits'))
from apply_completed_hours_correction import connect, dev_writer, PROTECTED_TABLES, rows as ledger_rows, source_validation
from restore_production_plan_coverage import secure_folder, plan_state
from preview_merged_source_hours import native_free_or_attendance
from restore_missing_journal_sources import lock_journal_scopes
from restore_merged_journal_graph import update
from repair_aligned_journal_sources import preserved

GROUPS = {'progress': ('learner_progress_entries', None),
          'sources': ('learner_activity_sources', 'canonical_progress_id'),
          'journal': ('learner_journal_rows', 'progress_id')}


def fetch(db, ids):
    result = {r['id']: {'uuid': r['uuid'], 'progress': r['record'], 'sources': [], 'journal': [], 'segments': []}
              for r in db.execute('''SELECT p.id,l.uuid::text,to_jsonb(p) record
              FROM "Learner".learner_progress_entries p JOIN ONLY "Learner".learners l ON l.id=p.learner_id
              WHERE p.id=ANY(%s)''', [ids])}
    for group, table, fk in [('sources', 'learner_activity_sources', 'canonical_progress_id'),
                             ('journal', 'learner_journal_rows', 'progress_id'),
                             ('segments', 'learner_activity_reporting_segments', 'progress_id')]:
        for r in db.execute(f'SELECT {fk} pid,to_jsonb(s) record FROM "Learner".{table} s WHERE {fk}=ANY(%s) ORDER BY s.id', [ids]):
            result[r['pid']][group].append(r['record'])
    return result


def items(row, group):
    return [row[group]] if group == 'progress' else row[group]


def native_month(progress):
    if progress.get('source_system') or progress.get('kind') not in ('video', 'component', 'quiz'):
        return None
    value = progress.get('declared_completed_at') or progress.get('submitted_at')
    try:
        value = datetime.fromisoformat(value.replace('Z', '+00:00')) if isinstance(value, str) else value
        if value is None:
            return None
        uk = ZoneInfo('Europe/London')
        return (value.replace(tzinfo=uk) if value.tzinfo is None else value.astimezone(uk)).strftime('%Y-%m')
    except (ValueError, TypeError, AttributeError):
        return None


def admission(source, target, *, hours_reference=False, linked_retirements=False, legacy_attendance_retirements=False,
              native_retirements=False, multi_source_hours=False, restore_missing_month=False):
    if restore_missing_month:
        from reviewed_journal_scopes import valid_month
        a, b = source['progress'], target['progress']
        if (not hours_reference or linked_retirements or native_retirements or multi_source_hours
                or source['journal'] or target['journal'] or source['segments'] or target['segments']
                or a.get('source_system') != 'old_lms' or b.get('reporting_month')
                or not valid_month(a.get('reporting_month'))):
            return 'missing_month_scope'
        for group in ('progress', 'sources'):
            for x, y in zip(items(source, group), items(target, group)):
                if any(y.get(k) and y.get(k) != x.get(k) for k in DATE_FIELDS):
                    return 'existing_reporting_history'
    if multi_source_hours and (not hours_reference or linked_retirements or native_retirements
            or len(source['sources']) != 2 or len(source['journal']) != 1):
        return 'multi_source_hours_scope'
    if hours_reference and linked_retirements:
        return 'incompatible_modes'
    if legacy_attendance_retirements and (not linked_retirements or hours_reference):
        return 'incompatible_modes'
    if native_retirements and (hours_reference or legacy_attendance_retirements):
        return 'incompatible_modes'
    if source['uuid'] != target['uuid']:
        return 'owner'
    a, b = source['progress'], target['progress']
    if a['id'] != b['id'] or (not native_retirements and not a.get('source_system')) or any(a.get(k) != b.get(k)
            for k in ('kind', 'source_system', 'source_activity_id', 'source_attempt_key')):
        return 'canonical_identity'
    if any(r.get('free_course_ref') or r.get('free_component_ref') for r in (a, b)):
        return 'free_course'
    if native_retirements:
        if (a.get('source_system') or b.get('source_system') or a['kind'] not in ('video', 'component', 'quiz')
                or any(source[g] or target[g] for g in ('sources', 'journal', 'segments'))
                or not a.get('submitted_at') or not (a.get('component_ref') or a.get('quiz_ref'))
                or any(a.get(k) != b.get(k) for k in ('component_ref', 'quiz_ref', 'started_at', 'submitted_at',
                                                      'declared_completed_at', 'time_tracking_session_ref', 'component_type'))):
            return 'native_attempt_identity'
    if ((not source['sources'] and not native_retirements) or len(source['sources']) != len(target['sources'])
            or len(source['journal']) != len(target['journal'])
            or (not linked_retirements and not native_retirements and not multi_source_hours
                and (len(target['sources']) != 1 or len(target['journal']) > 1))):
        return 'graph_cardinality'
    if linked_retirements and (not a.get('deleted_at') or b.get('deleted_at')):
        return 'not_source_canonical_retirement'
    attendance_reference = (legacy_attendance_retirements and a['kind'] == b['kind'] == 'attendance'
                            and a['source_system'] == b['source_system']
                            and a['source_system'] in ('journal', 'kbc_attendance')
                            and (a['source_system'] == 'journal' or bool(a.get('kbc_attendance_key')))
                            and a.get('kbc_attendance_key') == b.get('kbc_attendance_key'))
    if legacy_attendance_retirements and not attendance_reference:
        return 'not_legacy_attendance_reference'
    for group in GROUPS:
        for x, y in zip(items(source, group), items(target, group)):
            if any('assignment' in str(r.get(k) or '').lower() or
                   (not attendance_reference and 'attendance' in str(r.get(k) or '').lower())
                   for r in (x, y) for k in ('kind', 'category', 'component_type', 'source_system')):
                return 'assignment_or_attendance'
            if x['id'] != y['id'] or y.get('learner_id') != b['learner_id']:
                return 'linked_owner'
            if hours_reference:
                if x.get('deleted_at') or y.get('deleted_at'):
                    return 'retired_evidence_preserved'
                # A matching activity's original reporting placement can differ
                # across imports. Copy time/acceptance only: expected_rows and
                # exact postimage checks preserve every Dev date and allocation.
            elif linked_retirements:
                # Copy each original retirement independently. Active sibling
                # sources remain active; an already-retired target is never revived.
                if y.get('deleted_at') and y.get('deleted_at') != x.get('deleted_at'):
                    return 'retired_evidence_preserved'
            elif not x.get('deleted_at') or y.get('deleted_at'):
                return 'not_complete_source_retirement'
            if group == 'sources':
                fields = ('canonical_progress_id', 'source_system', 'source_activity_id', 'source_attempt_key')
                if x.get('learner_id') != a['learner_id'] or any(x.get(k) != y.get(k) for k in fields):
                    return 'source_identity'
                if y.get('canonical_progress_id') != b['id']:
                    return 'source_pointer'
            if group == 'journal':
                if x.get('canonical_learner_id', x.get('learner_id')) != a['learner_id']:
                    return 'journal_owner'
                if any(x.get(k) != y.get(k) for k in ('progress_id', 'source_id', 'source_ref', 'group_id', 'activity_id', 'category')):
                    return 'journal_identity'
                if y.get('progress_id') != b['id'] or y.get('source_id') not in {s['id'] for s in target['sources']}:
                    return 'journal_pointer'
            month = y.get('reporting_month', y.get('month'))
            from reviewed_journal_scopes import valid_month
            undated_source = (hours_reference or linked_retirements) and group == 'sources' and not month and not x.get('reporting_month')
            native_placement = native_retirements and group == 'progress' and valid_month(native_month(y))
            restored_month = restore_missing_month and not month and valid_month(x.get('reporting_month'))
            if not valid_month(month) and not undated_source and not native_placement and not restored_month:
                return 'unknown_month'
    if any(s['learner_id'] != b['learner_id'] or s['progress_id'] != b['id'] for s in target['segments']):
        return 'segment_owner'
    if hours_reference:
        if source['segments'] or target['segments']:
            # Existing non-weekly allocations retain these segments as original
            # evidence; canonical recorded_seconds uses the current entry amount.
            # Only identical original allocations can use this reference repair.
            if a['kind'] == 'weekly_page_reading':
                return 'weekly_allocated_hours_require_separate_review'
            normalized = lambda row: [{**s, 'learner_id': row['uuid']} for s in row['segments']]
            if normalized(source) != normalized(target):
                return 'allocated_history_requires_separate_review'
        duration_rows = (source,) if restore_missing_month and b.get('actual_seconds') is None and b.get('accepted') is False else (source, target)
        if any(not isinstance(r['progress'].get('actual_seconds'), int) or r['progress']['actual_seconds'] < 0
               for r in duration_rows):
            return 'unknown_or_invalid_duration'
    return None


def finalized_zero_reference(source, target):
    """The explicitly approved four Aptem activities, never a general unlock."""
    return (len(target) == len(source) == 4 and set(source) == set(target)
            and len({r['uuid'] for r in target.values()}) == 1
            and all(source[pid]['progress']['actual_seconds'] == 0
                    and r['progress']['actual_seconds'] > 0
                    and source[pid]['progress']['source_system'] == r['progress']['source_system'] == 'aptem'
                    and source[pid]['progress']['kind'] == r['progress']['kind'] == 'additional_job_activity'
                    and source[pid]['progress']['accepted'] is True and r['progress']['accepted'] is True
                    for pid, r in target.items()))


def blocked(db, records, *, legacy_attendance_retirements=False, approved_finalized_hours=False):
    ids = list(records)
    held = native_free_or_attendance(db, ids)
    if legacy_attendance_retirements:
        candidates = {pid: r for pid, r in records.items()
                      if r['progress']['kind'] == 'attendance'
                      and (r['progress']['source_system'] == 'journal' or
                           (r['progress']['source_system'] == 'kbc_attendance' and r['progress'].get('kbc_attendance_key')))
                      and not r['progress'].get('free_course_ref') and not r['progress'].get('free_component_ref')}
        unsafe = source_validation(db, [(r['progress'], r['progress']) for r in candidates.values()])
        held.difference_update(set(candidates) - unsafe)
    held.update(r['id'] for r in db.execute('''SELECT p.id FROM "Learner".learner_progress_entries p
        JOIN ONLY "Learner".learners l ON l.id=p.learner_id WHERE p.id=ANY(%s) AND (
        EXISTS(SELECT 1 FROM "Learner".progress_transfer_requests t WHERE t.enrolment_id=l.enrolment_id OR t.learner_id=l.id)
        OR EXISTS(SELECT 1 FROM "Learner".learning_reflection_submissions r WHERE r.progress_entry_id=p.id)
        OR EXISTS(SELECT 1 FROM "Learner".learner_journal_rows j JOIN "Learner".manual_activity_documents d ON d.manual_activity_id=j.id WHERE j.progress_id=p.id)
        OR EXISTS(SELECT 1 FROM "Learner".learner_journal_rows j WHERE j.progress_id=p.id AND "Learner".fc05_is_historical_free_journal(j.id)))''', [ids]))
    owners = sorted({r['progress']['learner_id'] for r in records.values()})
    frozen = {(r['learner_id'], r['report_month']) for r in db.execute('''SELECT DISTINCT ON (learner_id,report_month)
        learner_id,report_month,event_type FROM "Learner".manual_month_finalization_events
        WHERE learner_id=ANY(%s) ORDER BY learner_id,report_month,id DESC''', [owners]) if r['event_type'] == 'finalized'}
    for pid, r in records.items():
        scopes = {(r['progress']['learner_id'], x.get('reporting_month', x.get('month')))
                  for group in (*GROUPS, 'segments') for x in items(r, group)}
        if native_month(r['progress']):
            scopes.add((r['progress']['learner_id'], native_month(r['progress'])))
        if not approved_finalized_hours and scopes & frozen:
            held.add(pid)
    return held


def preservation(db, records, *, legacy_attendance_retirements=False):
    selected = [dict(progress=r['progress'], source=source, journal=journal)
                for r in records.values() for source in (r['sources'] or [None])
                for journal in (r['journal'] or [None])]
    owners = sorted({r['progress']['learner_id'] for r in records.values()})
    result = [preserved(db, owners, selected), plan_state(db, learner_ids=owners)]
    result.append(db.execute('''SELECT md5(string_agg(md5(to_jsonb(d)::text),'' ORDER BY md5(to_jsonb(d)::text))) hash,count(*) n
        FROM "Learner".learner_activity_documents d JOIN "Learner".learner_progress_entries p ON p.id=d.progress_id
        WHERE p.learner_id=ANY(%s)''', [owners]).fetchone())
    if legacy_attendance_retirements:
        result.append(db.execute('''SELECT md5(string_agg(md5(to_jsonb(a)::text),'' ORDER BY md5(to_jsonb(a)::text))) hash,count(*) n
            FROM "Learner".source_lms_attendance a WHERE a.aptem_id::text IN
            (SELECT aptem_id::text FROM ONLY "Learner".learners WHERE id=ANY(%s))''', [owners]).fetchone())
        result.append(db.execute('''SELECT md5(string_agg(md5(to_jsonb(a)::text),'' ORDER BY md5(to_jsonb(a)::text))) hash,count(*) n
            FROM curriculum.live_session_learner_attendance a WHERE learner_profile_id=ANY(%s)''', [owners]).fetchone())
    return result


HOUR_FIELDS = {'progress': {'actual_seconds', 'actual_basis', 'accepted', 'activity_status',
                             'feed_detail', 'reporting_timestamp_label'},
               'sources': {'actual_seconds', 'actual_basis', 'accepted', 'activity_status', 'completed'},
               'journal': {'actual_hours', 'accepted', 'timestamp_label'}}


DATE_FIELDS = {'reporting_month', 'reporting_started_at', 'reporting_ended_at'}


def expected_rows(source, target, *, hours_reference=False, restore_missing_month=False):
    result = deepcopy(target)
    for pid, row in result.items():
        for group in GROUPS:
            for x, ref in zip(items(row, group), items(source[pid], group)):
                fields = HOUR_FIELDS[group] if hours_reference else {'deleted_at'}
                if restore_missing_month and group in ('progress', 'sources'):
                    fields = fields | DATE_FIELDS
                for field in fields:
                    if field in ref and field in x:
                        x[field] = ref[field]
    return result


def verify(actual, expected):
    if actual.keys() != expected.keys():
        raise ValueError('Record scope changed')
    volatile = {'progress': {'ssot_updated_at'}, 'sources': {'last_seen_at', 'source_updated_at'}, 'journal': {'updated_at'}}
    for pid, row in actual.items():
        want = expected[pid]
        if row['uuid'] != want['uuid'] or row['segments'] != want['segments']:
            raise ValueError('Owner or original allocation changed')
        for group in GROUPS:
            left, right = items(row, group), items(want, group)
            if len(left) != len(right):
                raise ValueError('Graph links changed')
            for x, y in zip(left, right):
                normalize = lambda r: {k: v for k, v in r.items() if k not in volatile[group]}
                if normalize(x) != normalize(y):
                    raise ValueError('Unrelated field or reference retirement mismatch')


def run():
    parser = argparse.ArgumentParser()
    parser.add_argument('--owners', type=Path)
    parser.add_argument('--plan', type=Path)
    parser.add_argument('--hours-reference', action='store_true',
                        help='Exact active legacy duration/acceptance values; no allocated-history changes')
    parser.add_argument('--linked-retirements', action='store_true',
                        help='Exact source retirement graph, including active sibling links; no hours changes')
    parser.add_argument('--legacy-attendance-retirements', action='store_true',
                        help='Retire only exact legacy journal evidence; preserve both attendance registers')
    parser.add_argument('--approved-finalized-hours', action='store_true',
                        help='Explicitly approved four Aptem zero-hour references; retain finalizations and documents')
    parser.add_argument('--native-retirements', action='store_true',
                        help='Exact source-retired native attempts, preserving all attempt content and timing')
    parser.add_argument('--multi-source-hours', action='store_true',
                        help='Exact reviewed two-source, one-journal graphs; original allocations must match')
    parser.add_argument('--restore-missing-month', action='store_true',
                        help='Restore missing original reporting placement for exact unlinked old LMS hour references')
    parser.add_argument('--lock-wait-seconds', type=int, default=5,
                        help='Bounded wait for concurrent Dev work; 1..55 seconds, without bypassing locks')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--rehearse', action='store_true')
    mode.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    if not 1 <= args.lock_wait_seconds <= 55:
        raise ValueError('Lock wait must be between 1 and 55 seconds')
    if args.hours_reference and args.linked_retirements:
        raise ValueError('Choose one correction mode')
    if args.legacy_attendance_retirements and not args.linked_retirements:
        raise ValueError('Attendance reference requires linked retirement mode')
    if args.approved_finalized_hours and (not args.hours_reference or not args.plan or args.owners):
        raise ValueError('Approved finalized correction requires an exact hours plan')
    if args.native_retirements and (not args.plan or args.owners or args.hours_reference or args.legacy_attendance_retirements):
        raise ValueError('Native retirement requires a separate exact plan')
    def protected(db, records):
        checked = expected_rows(source, records, hours_reference=True, restore_missing_month=True) if args.restore_missing_month else records
        return blocked(db, checked, legacy_attendance_retirements=args.legacy_attendance_retirements,
                       approved_finalized_hours=args.approved_finalized_hours)
    def kept(db, records):
        return preservation(db, records, legacy_attendance_retirements=args.legacy_attendance_retirements)
    private = (Path(os.environ['LOCALAPPDATA']) / 'LMSPrivateBackups').resolve()
    path = args.plan or args.owners
    if not path or not path.resolve().is_relative_to(private) or bool(args.plan) == bool(args.owners):
        raise ValueError('Use one restricted owner manifest or reviewed plan')
    if (args.apply or args.rehearse) and not args.plan:
        raise ValueError('Exact reviewed plan required')
    data = json.loads(path.read_text())
    if args.restore_missing_month and (not args.plan or not args.hours_reference or not 1 <= len(data) <= 2):
        raise ValueError('Missing-month correction requires at most two exact hours references')
    if args.multi_source_hours and (not args.plan or not args.hours_reference or not 1 <= len(data) <= 2
            or len({r['development']['uuid'] for r in data}) != 1):
        raise ValueError('Multi-source hours requires one owner and at most two reviewed graphs')
    p, d = connect('production'), connect('development')
    try:
        if args.owners:
            uuids = [r['uuid'] for r in data]
            if not 1 <= len(uuids) <= 20 or len(set(uuids)) != len(uuids):
                raise ValueError('Bounded owner scope required')
            if args.hours_reference:
                reference_rows = {r['id']: r for r in ledger_rows(p, owner_uuids=uuids)}
                ids = []
                for r in ledger_rows(d, development=True, owner_uuids=uuids):
                    a = reference_rows.get(r['id'])
                    if not a or a['uuid'] != r['uuid'] or a['deleted_at'] or r['deleted_at'] or r['free']:
                        continue
                    if r['source_system'] not in ('old_lms', 'journal', 'aptem') or 'assignment' in r['kind'] or 'attendance' in r['kind']:
                        continue
                    if any(a[k] != r[k] for k in ('actual_seconds', 'actual_basis', 'accepted')):
                        ids.append(r['id'])
            else:
                ids = [r['id'] for r in p.execute('''SELECT p.id FROM "Learner".learner_progress_entries p
                    JOIN ONLY "Learner".learners l ON l.id=p.learner_id WHERE l.uuid::text=ANY(%s)
                    AND p.deleted_at IS NOT NULL AND p.source_system IN ('old_lms','journal','aptem')''', [uuids])]
            source, target = fetch(p, ids), fetch(d, ids)
            holds = protected(d, target)
            selected, reasons = [], Counter()
            for pid, row in target.items():
                reason = admission(source[pid], row, hours_reference=args.hours_reference,
                                   linked_retirements=args.linked_retirements,
                                   legacy_attendance_retirements=args.legacy_attendance_retirements,
                                   native_retirements=args.native_retirements)
                if pid in holds:
                    reason = 'protected_evidence_or_finalized'
                if reason:
                    reasons[reason] += 1
                else:
                    selected.append({'production': source[pid], 'development': row})
            folder = secure_folder('my-progress-hours-review' if args.hours_reference else 'my-progress-retirement-review')
            (folder / 'plan.private.json').write_text(json.dumps(selected, default=str))
            print(json.dumps({'eligible_records': len(selected), 'owners': len({r['development']['uuid'] for r in selected}),
                              'held': dict(reasons), 'private_folder': str(folder), 'database_writes': False}), flush=True)
            return
        if not 1 <= len(data) <= 100:
            raise ValueError('Reviewed batch must contain 1..100 records')
        source = {r['production']['progress']['id']: r['production'] for r in data}
        target = {r['development']['progress']['id']: r['development'] for r in data}
        ids = sorted(target)
        if args.approved_finalized_hours and not finalized_zero_reference(source, target):
            raise ValueError('Outside explicitly approved finalized scope')
        if len(ids) != len(data) or set(source) != set(target) or fetch(p, ids) != source or fetch(d, ids) != target:
            raise ValueError('Reviewed source or development drift')
        if any(admission(source[i], target[i], hours_reference=args.hours_reference,
                         linked_retirements=args.linked_retirements,
                         legacy_attendance_retirements=args.legacy_attendance_retirements,
                         native_retirements=args.native_retirements,
                         multi_source_hours=args.multi_source_hours,
                         restore_missing_month=args.restore_missing_month) for i in ids) or protected(d, target):
            raise ValueError('Reviewed admission changed')
        if not (args.apply or args.rehearse):
            print(json.dumps({'eligible_records': len(ids), 'database_writes': False}))
            return
    finally:
        p.close()
        d.close()
    folder = secure_folder('my-progress-hours-reference' if args.hours_reference else 'my-progress-retirement-reference')
    (folder / 'preimages.private.json').write_text(json.dumps(data))
    expected = expected_rows(source, target, hours_reference=args.hours_reference, restore_missing_month=args.restore_missing_month)
    writer = dev_writer()
    try:
        writer.execute("SELECT set_config('lock_timeout',%s,true)", [f'{args.lock_wait_seconds}s'])
        scopes = sorted({(r['progress']['learner_id'], x.get('reporting_month', x.get('month')))
                         for r in target.values() for g in GROUPS for x in items(r, g)
                         if x.get('reporting_month', x.get('month'))})
        scopes = sorted(set(scopes) | {(r['progress']['learner_id'], native_month(r['progress']))
                                      for r in target.values() if native_month(r['progress'])})
        if args.restore_missing_month:
            scopes = sorted(set(scopes) | {(r['progress']['learner_id'],r['progress']['reporting_month']) for r in expected.values()})
        lock_journal_scopes(writer, scopes)
        owners = sorted({r['progress']['learner_id'] for r in target.values()})
        writer.execute('SELECT id FROM ONLY "Learner".learners WHERE id=ANY(%s) ORDER BY id FOR UPDATE', [owners]).fetchall()
        tables = tuple(dict.fromkeys(PROTECTED_TABLES + ('"Learner".learner_journal_rows', '"Learner".manual_activity_documents',
                        '"Learner".learner_activity_documents', '"Learner".learning_reflection_submissions')))
        if args.legacy_attendance_retirements:
            tables += ('"Learner".source_lms_attendance', 'curriculum.live_session_learner_attendance')
        writer.execute('LOCK TABLE ' + ','.join(tables) + ' IN SHARE ROW EXCLUSIVE MODE')
        if fetch(writer, ids) != target or protected(writer, target):
            raise ValueError('Development drift or new protection')
        before = kept(writer, target)
        writer.execute("SELECT set_config('lms.activity_revision_actor',%s,true)", [folder.name])
        for group in ('journal', 'sources', 'progress'):
            live = fetch(writer, ids)
            for pid in ids:
                for old, want in zip(items(live[pid], group), items(expected[pid], group)):
                    # Normal triggers may refresh their projection. Restore only
                    # this reviewed graph; full verification rejects other effects.
                    values = {k: v for k, v in want.items() if old.get(k) != v and k not in
                              {'ssot_updated_at', 'source_updated_at', 'last_seen_at', 'updated_at'}}
                    restorable = {'deleted_at', 'actual_seconds', 'actual_basis', 'accepted', 'activity_status', 'completed',
                                  'source_payload', 'feed_detail', 'reporting_timestamp_label', 'source_course_ref', 'reporting_month',
                                  'actual_hours', 'timestamp_label'}
                    if args.legacy_attendance_retirements:
                        # Journal projection refreshes display titles. Restore
                        # their original Dev values, never import a new label.
                        restorable.update({'component_title', 'feed_title'})
                    if args.restore_missing_month:
                        restorable.update(DATE_FIELDS)
                    if not set(values) <= restorable:
                        (folder / 'trigger-effect.private.json').write_text(json.dumps(
                            {'group': group, 'fields': sorted(values), 'actual': old, 'expected': want}, default=str))
                        print(json.dumps({'rollback_trigger_group': group, 'fields': sorted(values)}), flush=True)
                        raise ValueError('Unexpected trigger effect')
                    if values:
                        update(writer, GROUPS[group][0], old, values)
        after = fetch(writer, ids)
        verify(after, expected)
        if kept(writer, target) != before:
            raise ValueError('History, Free Courses, planned hours or unrelated data changed')
        audited = {r['progress_id'] for r in writer.execute('SELECT DISTINCT progress_id FROM "Learner".learner_activity_revisions WHERE actor=%s', [folder.name])}
        if audited != set(ids):
            raise ValueError('Missing audit coverage')
        (folder / 'validated.private.json').write_text(json.dumps({'after': after, 'preserved': before}, default=str))
        if args.apply:
            writer.commit()
        else:
            writer.rollback()
    except BaseException:
        writer.rollback()
        raise
    finally:
        writer.close()
    fresh = connect('development')
    try:
        if fetch(fresh, ids) != (after if args.apply else target) or kept(fresh, target) != before:
            raise ValueError('Independent verification failed')
    finally:
        fresh.close()
    report = {'records': len(ids), 'owners': len(owners), 'applied': args.apply,
              'rollback_rehearsal': args.rehearse, 'independently_verified': True, 'private_folder': str(folder)}
    (folder / 'receipt.json').write_text(json.dumps(report))
    print(json.dumps(report), flush=True)


if __name__ == '__main__':
    try:
        run()
    except Exception as error:
        print(json.dumps({'status': 'blocked', 'error': type(error).__name__, 'sqlstate': getattr(error, 'sqlstate', None),
                          'frames': [{'file': Path(f.filename).name, 'line': f.lineno}
                                     for f in traceback.extract_tb(error.__traceback__)[-4:]]}))
        raise SystemExit(1)
