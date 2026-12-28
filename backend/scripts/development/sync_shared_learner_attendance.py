"""Reconcile stored attendance for shared UUIDs; production is always read-only.

Preview is the default. Rehearsal rolls back; --apply commits only verified
development changes. Never calls Django, Graph, mail, or a live sync command.
Private preimages and receipts are stored outside the repository with an ACL.
Unmapped meeting references are held, not invented or silently discarded.
"""
import argparse
from collections import Counter, defaultdict
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import traceback

import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

ROOT = Path(__file__).resolve().parents[3]
BRANCHES = {'production': 'br-lucky-resonance-abhjt0li',
            'development': 'br-raspy-sky-abvs8lq9'}
SPECS = {
    'legacy': ('Learner', 'source_lms_attendance', 'learner_id', ('source_key',)),
    'details': ('Learner', 'learner_attendance_details', 'learner_id', ('session_id',)),
    'qr': ('curriculum', 'qr_attendance', 'learner_id', ('occurrence_id',)),
    'live': ('curriculum', 'live_session_learner_attendance', 'learner_profile_id',
             ('occurrence_id', 'module_catalogue_id')),
    'coach': ('Coach', 'coach_meeting_attendance', 'learner_id', ('event_key', 'participant_key')),
}
OCCURRENCE_FIELDS = ('live_session_id', 'graph_event_id', 'scheduled_start', 'scheduled_end')
BOOKKEEPING = {'created_at', 'updated_at', 'synced_at', 'calculated_at'}
REFERENCE_QUERIES = {
    'curriculum.live_session_occurrences': 'SELECT id,live_session_id,graph_event_id,scheduled_start,scheduled_end FROM curriculum.live_session_occurrences',
    '"Learner".coach_calendar_event': 'SELECT id,event_key,learner_id,owner_coach_id,graph_event_id,event_type,scheduled_date,scheduled_time,duration_minutes,review_instance_id FROM "Learner".coach_calendar_event',
    'curriculum.coaches': 'SELECT id,email FROM curriculum.coaches',
    'curriculum.programmes': 'SELECT programme_id FROM curriculum.programmes',
    'curriculum.modules': 'SELECT module_catalogue_id FROM curriculum.modules',
    'curriculum.groups': 'SELECT group_id FROM curriculum.groups',
    'curriculum.cohorts': 'SELECT cohort_id FROM curriculum.cohorts',
}


def connect(environment):
    values = {}
    for line in (ROOT / 'backend/.env').read_text(encoding='utf-8-sig').splitlines():
        if '=' in line and not line.lstrip().startswith('#'):
            key, value = line.split('=', 1)
            values[key.strip()] = value.strip().strip('"').strip("'")
    values.update(os.environ)
    key = 'NEW_ENDPOINT_URL' if environment == 'development' else 'Database_url'
    db = psycopg.connect(values[key], row_factory=dict_row, connect_timeout=20,
                         options='-c default_transaction_read_only=on',
                         application_name='shared_attendance_reconciliation')
    db.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
    db.execute("SET LOCAL statement_timeout='60s'")
    identity = db.execute("SELECT current_database() db,current_setting('neon.branch_id',true) branch,current_setting('transaction_read_only') ro").fetchone()
    if identity != {'db': 'neondb', 'branch': BRANCHES[environment], 'ro': 'on'}:
        db.close()
        raise RuntimeError('Database identity does not match the reviewed environment')
    return db


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


def private_folder():
    path = Path(os.environ['LOCALAPPDATA']) / 'LMSPrivateBackups' / (
        'shared-attendance-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ'))
    path.mkdir(parents=True)
    principal = os.environ['USERDOMAIN'] + '\\' + os.environ['USERNAME']
    result = subprocess.run(['icacls', str(path), '/inheritance:r', '/grant:r',
                             principal + ':(OI)(CI)F', '*S-1-5-18:(OI)(CI)F'], capture_output=True)
    if result.returncode:
        raise RuntimeError('Unable to protect private recovery evidence')
    return path


def owners(db):
    records = db.execute('SELECT id,uuid::text uuid,aptem_id,enrolment_id FROM ONLY "Learner".learners').fetchall()
    result = {r['uuid']: r for r in records}
    if len(result) != len(records) or None in result:
        raise RuntimeError('Learner UUIDs are not unique')
    return result


def table_name(spec):
    return sql.Identifier(spec[0], spec[1])


def rows(db, spec):
    return db.execute(sql.SQL('SELECT to_jsonb(t) row FROM {} t').format(table_name(spec))).fetchall()


def index_rows(records, owner_map, owner_field, keys):
    result = {}
    for wrapped in records:
        row = wrapped['row']
        uuid = owner_map.get(str(row.get(owner_field)))
        if uuid is None:
            continue
        key = (uuid,) + tuple(row.get(k) for k in keys)
        if key in result:
            raise RuntimeError('Ambiguous attendance business identity')
        result[key] = row
    return result


def occurrence_problem(row, production, development):
    for field in ('occurrence_id', 'attendance_source_occurrence_id', 'parallel_source_occurrence_id'):
        value = row.get(field)
        if value is None:
            continue
        source, target = production.get(value), development.get(value)
        if not source or not target:
            return 'missing_occurrence'
        if any(source[k] != target[k] for k in OCCURRENCE_FIELDS):
            return 'different_occurrence'
    return None


def qr_matches(source, target, source_owners, target_owners):
    if not source or not target or source.get('free_course_ref'):
        return False
    owner = source_owners.get(str(source.get('enrolment_id')))
    if owner is None or target_owners.get(str(target.get('learner_id'))) != owner:
        return False
    # Cohorts are historical context, not the QR event identity. Their missing
    # parent records are reported separately by the QR row reconciliation.
    fields = ('programme_id', 'module_id', 'occurrence_id', 'assigned_group_id',
              'attended_group_id', 'source', 'confirmed_at')
    return all(source.get(k) == target.get(k) for k in fields)


def coach_event_problem(row, source, target, owner_uuid):
    if source is None or target is None:
        return 'missing_coach_calendar_event'
    if source['uuid'] != owner_uuid or target['uuid'] != owner_uuid:
        return 'coach_event_owner_mismatch'
    # Review-instance numeric IDs were remapped in development. Attendance is
    # linked to the verified existing booking; its review FK is never copied.
    fields = ('event_key', 'graph_event_id', 'event_type', 'scheduled_date',
              'scheduled_time', 'duration_minutes')
    if any(source[k] != target[k] for k in fields) or row['graph_event_id'] != source['graph_event_id']:
        return 'coach_event_definition_differs'
    if not target['owner_coach_id'] or (source['owner_email'] or '').strip().lower() != (target['coach_email'] or '').strip().lower():
        return 'coach_identity_differs'
    return None


def build_plan(p, d, population):
    po, do = owners(p), owners(d)
    if set(population) != po.keys() & do.keys():
        raise RuntimeError('Shared learner population changed')
    pid = {str(v['id']): k for k, v in po.items() if k in population}
    did = {str(v['id']): k for k, v in do.items() if k in population}
    enrolment_ids = {str(v['enrolment_id']): k for k, v in po.items() if k in population and v['enrolment_id'] is not None}
    aptem_counts = Counter(str(v['aptem_id']) for v in po.values() if v['aptem_id'] is not None)
    aptem = {str(v['aptem_id']): k for k, v in po.items()
             if k in population and v['aptem_id'] is not None and aptem_counts[str(v['aptem_id'])] == 1
             and v['aptem_id'] == do[k]['aptem_id']}
    occurrence_sql = 'SELECT id,live_session_id,graph_event_id,scheduled_start,scheduled_end FROM curriculum.live_session_occurrences'
    op, od = ({r['id']: r for r in c.execute(occurrence_sql)} for c in (p, d))
    qr_sql = 'SELECT to_jsonb(t) row FROM curriculum.qr_attendance t'
    qp, qd = ({r['row']['id']: r['row'] for r in c.execute(qr_sql)} for c in (p, d))
    event_fields = 'e.id,e.event_key,e.graph_event_id,e.event_type,e.scheduled_date,e.scheduled_time,e.duration_minutes,e.review_instance_id,l.uuid::text'
    source_events = {r['id']: r for r in p.execute('SELECT ' + event_fields + ',e.owner_email FROM "Learner".coach_calendar_event e LEFT JOIN ONLY "Learner".learners l ON l.id=e.learner_id')}
    target_events = {r['event_key']: r for r in d.execute('SELECT ' + event_fields + ',e.owner_coach_id,c.email coach_email FROM "Learner".coach_calendar_event e LEFT JOIN ONLY "Learner".learners l ON l.id=e.learner_id LEFT JOIN curriculum.coaches c ON c.id=e.owner_coach_id')}
    target_qr = index_rows([{'row': r} for r in qd.values()], did, 'learner_id', ('occurrence_id',))
    parents = {}
    for field, table, key in [('programme_id', 'programmes', 'programme_id'),
                               ('module_id', 'modules', 'module_catalogue_id'),
                               ('group', 'groups', 'group_id'), ('cohort', 'cohorts', 'cohort_id')]:
        parents[field] = {r['key'] for r in d.execute(sql.SQL('SELECT {} AS key FROM curriculum.{}').format(
            sql.Identifier(key), sql.Identifier(table)))}
    plans, summary, baseline = {}, {}, {}
    for label, spec in SPECS.items():
        before = rows(d, spec)
        source_rows = rows(p, spec)
        indexed_before = before
        if label == 'coach':
            source_rows = [r for r in source_rows if r['row']['role'] == 'learner']
            indexed_before = [r for r in before if r['row']['role'] == 'learner']
        source_owner = {'legacy': 'aptem_id', 'details': 'learner_profile_id', 'qr': 'enrolment_id'}.get(label, spec[2])
        source_map = aptem if label == 'legacy' else enrolment_ids if label == 'qr' else pid
        source = index_rows(source_rows, source_map, source_owner, spec[3])
        target = index_rows(indexed_before, did, spec[2], spec[3])
        columns = {r['column_name'] for r in d.execute(
            'SELECT column_name FROM information_schema.columns WHERE table_schema=%s AND table_name=%s', spec[:2])}
        held, operations = Counter(), []
        destination_source_keys = {r['row'].get('source_key'): r['row'] for r in before} if label == 'legacy' else {}
        for key, original in source.items():
            existing = target.get(key)
            event = None
            if label == 'coach':
                event = target_events.get(original['event_key'])
                reason = coach_event_problem(original, source_events.get(original['calendar_event_id']), event, key[0])
                if reason:
                    held[reason] += 1
                    continue
                if not existing and original['is_current'] and any(
                        k[0] == key[0] and k[1] == key[1] and r['is_current'] for k, r in target.items()):
                    held['participant_identity_requires_mapping'] += 1
                    continue
            reason = occurrence_problem(original, op, od)
            if reason:
                held[reason] += 1
                continue
            qr = original.get('qr_attendance_id')
            mapped_qr = None
            if qr is not None:
                source_qr = qp.get(qr)
                qr_key = (enrolment_ids.get(str((source_qr or {}).get('enrolment_id'))),
                          (source_qr or {}).get('occurrence_id'))
                mapped_qr = target_qr.get(qr_key)
                if not qr_matches(source_qr, mapped_qr, enrolment_ids, did):
                    held['qr_reference_requires_mapping'] += 1
                    continue
            if label == 'qr':
                if original.get('free_course_ref'):
                    held['free_course_reference_requires_mapping'] += 1
                    continue
                refs = [('programme_id', 'programme_id'), ('module_id', 'module_id'),
                        ('assigned_group_id', 'group'), ('attended_group_id', 'group'),
                        ('assigned_cohort_id', 'cohort'), ('attended_cohort_id', 'cohort')]
                if any(original.get(field) is not None and original[field] not in parents[parent]
                       for field, parent in refs):
                    held['missing_curriculum_parent'] += 1
                    continue
            row = {k: v for k, v in original.items() if k in columns and k not in {'id', spec[2]}}
            row[spec[2]] = do[key[0]]['id']
            if mapped_qr is not None:
                row['qr_attendance_id'] = mapped_qr['id']
            if event is not None:
                row['calendar_event_id'] = event['id']
                row['coach_id'] = event['owner_coach_id']
            if label == 'legacy':
                # A global source key may not be reassigned to a different owner.
                collision = destination_source_keys.get(row['source_key'])
                if collision is not None and collision[spec[2]] != row[spec[2]]:
                    held['source_key_owner_conflict'] += 1
                    continue
            if existing:
                changes = {k: v for k, v in row.items() if k not in BOOKKEEPING and existing.get(k) != v}
                if not changes:
                    continue
                operations.append({'uuid': key[0], 'before': existing, 'values': changes, 'kind': 'update'})
            else:
                operations.append({'uuid': key[0], 'before': None, 'values': row, 'kind': 'insert'})
        plans[label] = operations
        pk = 'source_key' if label == 'legacy' else 'id'
        excluded = [o['before'][pk] for o in operations if o['before'] is not None]
        baseline[label] = {'all': state(d, spec), 'preserved': state(d, spec, excluded)}
        summary[label] = {'source_rows': len(source), 'development_rows': len(target),
                          'updates': sum(o['kind'] == 'update' for o in operations),
                          'inserts': sum(o['kind'] == 'insert' for o in operations),
                          'development_only_retained': len(target.keys() - source.keys()), 'held': dict(held)}
    baseline['_references'] = reference_state(d)
    return plans, summary, baseline, do


def reference_state(db):
    return {table: db.execute("SELECT count(*) n,md5(coalesce(string_agg(h,',' ORDER BY h),'')) hash "
        "FROM (SELECT md5(to_jsonb(r)::text) h FROM (" + query + ') r) q').fetchone()
        for table, query in REFERENCE_QUERIES.items()}


def state(db, spec, excluded=()):
    pk = 'source_key' if spec[1] == 'source_lms_attendance' else 'id'
    return db.execute(sql.SQL(
        "SELECT count(*) n,md5(coalesce(string_agg(h,',' ORDER BY h),'')) hash "
        "FROM (SELECT md5(to_jsonb(t)::text) h FROM {} t WHERE NOT ({}::text=ANY(%s))) q"
    ).format(table_name(spec), sql.Identifier(pk)), [[str(v) for v in excluded]]).fetchone()


def protected_state(db):
    """Hash immutable signing evidence and finalized cache rows inside the DB."""
    result = {}
    tables = [('Learner', 'learner_monthly_signatures'), ('Learner', 'monthly_audit_signoffs'),
              ('Audit', 'monthly_audit_signoffs'), ('Learner', 'manual_month_finalization_events')]
    for schema, table in tables:
        result[schema + '.' + table] = db.execute(sql.SQL(
            "SELECT count(*) n,md5(coalesce(string_agg(h,',' ORDER BY h),'')) hash "
            "FROM (SELECT md5(to_jsonb(t)::text) h FROM {} t) q"
        ).format(sql.Identifier(schema, table))).fetchone()
    result['protected_months'] = db.execute('''
        SELECT count(*) n,md5(coalesce(string_agg(h,',' ORDER BY h),'')) hash FROM (
        SELECT md5(to_jsonb(t)::text) h FROM "Learner".learner_monthly_targets t
        WHERE t.month_status<>'open'
           OR EXISTS(SELECT 1 FROM "Learner".learner_monthly_signatures s
                     WHERE s.learner_id=t.learner_id AND s.report_month=t.report_month)
           OR EXISTS(SELECT 1 FROM "Learner".learners l JOIN "Learner".monthly_audit_signoffs s
                     ON s.learner_id::text=l.aptem_id::text WHERE l.id=t.learner_id AND s.report_month=t.report_month)
           OR EXISTS(SELECT 1 FROM "Learner".learners l JOIN "Audit".monthly_audit_signoffs s
                     ON s.learner_id::text=l.aptem_id::text WHERE l.id=t.learner_id AND s.report_month=t.report_month)
           OR (SELECT e.event_type FROM "Learner".manual_month_finalization_events e
               WHERE e.learner_id=t.learner_id AND e.report_month=t.report_month
               ORDER BY e.id DESC LIMIT 1)='finalized') q''').fetchone()
    return result


def execute_plan(db, plans, baseline):
    # Keep reference ownership/schedules stable while applying the reviewed batch.
    db.execute('LOCK TABLE ' + ','.join(REFERENCE_QUERIES) + ' IN SHARE MODE')
    if reference_state(db) != baseline['_references']:
        raise RuntimeError('Referenced schedule or owner changed; rebuild the plan')
    for spec in SPECS.values():
        db.execute(sql.SQL('LOCK TABLE {} IN SHARE ROW EXCLUSIVE MODE').format(table_name(spec)))
    for label, spec in SPECS.items():
        if state(db, spec) != baseline[label]['all']:
            raise RuntimeError('Attendance changed after preview; rebuild the plan')
    protected = protected_state(db)
    receipt, affected = {}, set()
    for label, operations in plans.items():
        spec = SPECS[label]
        receipt[label] = []
        groups = defaultdict(list)
        for operation in operations:
            groups[(operation['kind'], tuple(sorted(operation['values'])))].append(operation)
        for (kind, columns), group in groups.items():
            if kind == 'insert':
                query = sql.SQL('INSERT INTO {} ({}) SELECT {} FROM jsonb_populate_recordset(NULL::{},%s) RETURNING to_jsonb({}.*) row').format(
                    table_name(spec), sql.SQL(',').join(map(sql.Identifier, columns)),
                    sql.SQL(',').join(map(sql.Identifier, columns)), table_name(spec), sql.Identifier(spec[1]))
                saved_rows = [r['row'] for r in db.execute(query, [Jsonb([o['values'] for o in group])])]
            else:
                pk = 'source_key' if label == 'legacy' else 'id'
                query = sql.SQL('UPDATE {} t SET {} FROM jsonb_populate_recordset(NULL::{},%s) s WHERE t.{}=s.{} RETURNING to_jsonb(t) row').format(
                    table_name(spec), sql.SQL(',').join(sql.SQL('{}=s.{}').format(sql.Identifier(k), sql.Identifier(k)) for k in columns),
                    table_name(spec), sql.Identifier(pk), sql.Identifier(pk))
                saved_rows = [r['row'] for r in db.execute(query, [Jsonb([
                    {**o['values'], pk: o['before'][pk]} for o in group])])]
            if len(saved_rows) != len(group):
                raise RuntimeError('Attendance write count mismatch')
            keys = (spec[2],) + spec[3]
            by_key = {tuple(r[k] for k in keys): r for r in saved_rows}
            for operation in group:
                expected = {**(operation['before'] or {}), **operation['values']}
                saved = by_key.get(tuple(expected[k] for k in keys))
                if saved is None or any(saved[k] != v for k, v in operation['values'].items()):
                    raise RuntimeError('Stored attendance differs from requested values')
                affected.add(saved[spec[2]])
                receipt[label].append(saved)
        # Verify original rows outside the exact update set remain identical.
        pk = 'source_key' if label == 'legacy' else 'id'
        excluded = [r[pk] for r in receipt[label]]
        if state(db, spec, excluded) != baseline[label]['preserved']:
            raise RuntimeError('An unrelated attendance row changed')
    # Reviewed invalidators preserve signed/finalized month snapshots.
    ids = sorted(affected)
    if ids:
        db.execute('SELECT "Learner".invalidate_monthly_actuals(%s::bigint[])', [ids])
        db.execute('SELECT "Learner".invalidate_coach_activity(%s::bigint[])', [ids])
        db.execute('SELECT "Coach".invalidate_chart_inputs(%s::bigint[])', [ids])
    if protected_state(db) != protected:
        raise RuntimeError('Signed/finalized history changed; rolling back')
    return receipt


def main():
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--rehearse', action='store_true')
    mode.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    p, d = connect('production'), connect('development')
    try:
        population = owners(p).keys() & owners(d).keys()
        plans, summary, baseline, destination_owners = build_plan(p, d, population)
        folder = private_folder()
        (folder / 'preimages.private.json').write_text(json.dumps({'population': sorted(population), 'plans': plans}, default=str), encoding='utf-8')
        print(json.dumps({'shared_learners': len(population), 'summary': summary, 'private_evidence': str(folder)}), flush=True)
        if args.rehearse or args.apply:
            d.rollback()
            d.execute('SET TRANSACTION ISOLATION LEVEL READ COMMITTED READ WRITE')
            d.execute("SET LOCAL lock_timeout='5s'")
            d.execute("SET LOCAL statement_timeout='60s'")
            identity = d.execute("SELECT current_setting('neon.branch_id',true) branch").fetchone()
            if identity['branch'] != BRANCHES['development']:
                raise RuntimeError('Write target is not the verified development branch')
            if owners(d) != destination_owners:
                raise RuntimeError('Learner identity changed after preview')
            receipt = execute_plan(d, plans, baseline)
            (folder / 'verified.private.json').write_text(json.dumps(receipt, default=str), encoding='utf-8')
            if args.apply:
                d.commit()
                status = 'COMMITTED'
            else:
                d.rollback()
                status = 'REHEARSAL_ROLLED_BACK'
            (folder / 'status.json').write_text(json.dumps({'status': status, 'summary': summary}), encoding='utf-8')
            if args.apply:
                for label, saved in receipt.items():
                    if not saved:
                        continue
                    spec = SPECS[label]
                    pk = 'source_key' if label == 'legacy' else 'id'
                    actual = {r['row'][pk]: r['row'] for r in d.execute(sql.SQL(
                        'SELECT to_jsonb(t) row FROM {} t WHERE {}=ANY(%s)'
                    ).format(table_name(spec), sql.Identifier(pk)), [[r[pk] for r in saved]])}
                    if actual != {r[pk]: r for r in saved}:
                        raise RuntimeError('Committed attendance has subsequent drift; inspect receipt')
                status = 'COMMITTED_AND_VERIFIED'
                (folder / 'status.json').write_text(json.dumps({'status': status, 'summary': summary}), encoding='utf-8')
            print(json.dumps({'status': status}), flush=True)
    finally:
        p.rollback()
        p.close()
        d.rollback()
        d.close()


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        # Driver exceptions can embed connection details or learner values.
        print(json.dumps({'status': 'FAILED', 'error_type': type(error).__name__,
                          'guard': str(error) if type(error) is RuntimeError else None,
                          'sqlstate': getattr(error, 'sqlstate', None),
                          'frames': [{'file': Path(f.filename).name, 'line': f.lineno}
                                     for f in traceback.extract_tb(error.__traceback__)[-3:]]}), flush=True)
        raise SystemExit(1)
