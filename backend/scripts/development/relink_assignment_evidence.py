"""Restore only proven null evidence lineage after curriculum restoration.

Production is read-only; no object-store or application startup calls. Apply
requires an exact successful rehearsal and revalidates both environments.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'docs/audits'))
from home_runtime_parity import connect
from apply_completed_hours_correction import dev_writer

TABLE = '"Learner".evidence_files'
PROTECTED = ('learners', 'learning_reflection_submissions', 'learner_progress_entries',
             'ksb_learner_progress', 'learner_training_plan_components',
             'learner_training_plan_weeks', 'learner_training_plan_modules')


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


def evidence(db):
    return {r['record']['id']: r['record'] for r in db.execute(
        'SELECT to_jsonb(e) record FROM ' + TABLE + ' e')}


def guards(db):
    return {table: db.execute('SELECT count(*) n,md5(string_agg(md5(to_jsonb(t)::text),\'\' ORDER BY md5(to_jsonb(t)::text))) hash '
                             'FROM "Learner"."' + table + '" t').fetchone()
            for table in PROTECTED}


def prepare(p, d, ids):
    sources = p.execute('''SELECT to_jsonb(e) record,l.uuid::text
        FROM "Learner".evidence_files e JOIN ONLY "Learner".learners l
        ON l.enrolment_id::text=e.learner_id::text AND l.learner_type=e.learner_kind
        WHERE e.id::text=ANY(%s)''', [ids]).fetchall()
    targets = evidence(d)
    if len(sources) != len(ids):
        raise RuntimeError('Source evidence population differs')
    owners = {}
    for row in d.execute('SELECT id,uuid::text FROM ONLY "Learner".learners WHERE uuid::text=ANY(%s)',
                         [[r['uuid'] for r in sources]]):
        owners.setdefault(row['uuid'], []).append(row)
    plans_by_owner = {}
    for row in d.execute('''SELECT pc.id,pm.learner_id,c.id component
        FROM "Learner".learner_training_plan_components pc
        JOIN "Learner".learner_training_plan_weeks pw ON pw.id=pc.plan_week_id
        JOIN "Learner".learner_training_plan_modules pm ON pm.id=pw.plan_module_id
        JOIN curriculum.components c ON c.id=pc.curriculum_component_id
        WHERE c.id=ANY(%s) AND pm.learner_id=ANY(%s)''',
        [[r['record']['component_ref'] for r in sources], [r['id'] for rows in owners.values() for r in rows]]):
        plans_by_owner.setdefault((row['learner_id'], row['component']), []).append(row)
    source_progress = {r['id']: r for r in p.execute('''SELECT e.id,l.uuid::text
        FROM "Learner".learner_progress_entries e JOIN ONLY "Learner".learners l ON l.id=e.learner_id
        WHERE e.id=ANY(%s)''', [[r['record']['progress_entry_id'] for r in sources if r['record'].get('progress_entry_id') is not None]])}
    target_progress = {r['id']: r for r in d.execute(
        'SELECT id,learner_id FROM "Learner".learner_progress_entries WHERE id=ANY(%s)',
        [[targets[k]['progress_entry_id'] for k in ids if k in targets and targets[k].get('progress_entry_id') is not None]])}
    rows = []
    for source in sorted(sources, key=lambda x: x['record']['id']):
        a = source['record']; b = targets.get(a['id'])
        owner = owners.get(source['uuid'], [])
        if len(owner) != 1 or not b or b['learner_profile_id'] != owner[0]['id']:
            raise RuntimeError('Canonical owner is unverified')
        common = a.keys() & b.keys() - {'component_ref', 'progress_entry_id'}
        if any(a[key] != b[key] for key in common):
            raise RuntimeError('Evidence business metadata differs')
        if b['component_ref'] is not None or not a['component_ref'] or a['component_ref'] != a['section_ref']:
            raise RuntimeError('Not a historical null component reference')
        # Existing progress pointers are retained byte-for-byte, including
        # historical attempts; only their ownership is checked here.
        if a.get('progress_entry_id') is not None:
            linked = source_progress.get(a['progress_entry_id'])
            if not linked or linked['uuid'] != source['uuid']:
                raise RuntimeError('Source evidence progress ownership differs')
        if b.get('progress_entry_id') is not None:
            linked = target_progress.get(b['progress_entry_id'])
            if not linked or linked['learner_id'] != owner[0]['id']:
                raise RuntimeError('Canonical evidence progress ownership differs')
        plans = plans_by_owner.get((owner[0]['id'], a['component_ref']), [])
        if len(plans) != 1 or b['plan_component_id'] not in (None, plans[0]['id']):
            raise RuntimeError('Unique owned plan mapping is unverified')
        rows.append({'source': source, 'before': b,
                     'after': {**b, 'component_ref': a['component_ref'], 'plan_component_id': plans[0]['id']}})
    return rows


def main():
    ap = argparse.ArgumentParser(); ap.add_argument('folder', type=Path); ap.add_argument('--apply', action='store_true')
    args = ap.parse_args(); folder = args.folder.resolve()
    if not folder.is_relative_to((Path(os.environ['LOCALAPPDATA']) / 'LMSPrivateBackups').resolve()):
        raise RuntimeError('Restricted evidence folder required')
    def save(name, value):
        (folder / name).write_text(json.dumps(value, indent=2, default=str), encoding='utf-8')
    ids = sorted(r['id'] for r in json.loads((folder / 'attachment-component-mapping.private.json').read_text()))
    if len(ids) != 77 or len(set(ids)) != 77:
        raise RuntimeError('Approved null-lineage scope differs')
    p, w = connect('production'), dev_writer()
    try:
        # Allow an existing bounded plan batch to finish without interrupting
        # its owner; retain the lock checks and fail if it remains busy.
        w.execute("SET LOCAL lock_timeout='60s'")
        w.execute('LOCK TABLE ' + TABLE + ' IN SHARE ROW EXCLUSIVE MODE')
        w.execute('LOCK TABLE ' + ','.join('"Learner"."' + t + '"' for t in PROTECTED) + ',curriculum.components IN SHARE MODE')
        w.execute("SET LOCAL lock_timeout='5s'")
        if w.execute("SELECT 1 FROM pg_trigger WHERE tgrelid='\"Learner\".evidence_files'::regclass AND NOT tgisinternal").fetchone():
            raise RuntimeError('Unreviewed evidence trigger')
        rows = prepare(p, w, ids); signature = digest(rows)
        print(json.dumps({'stage': 'fresh_mapping_verified', 'records': len(rows)}), flush=True)
        if args.apply:
            previous = json.loads((folder / 'evidence-lineage-rehearsal.json').read_text())
            if previous.get('status') != 'PASS' or not previous.get('rollback_verified') or previous['digest'] != signature:
                raise RuntimeError('Exact successful rehearsal required')
        else:
            save('evidence-lineage-manifest.private.json', rows)
        before, protected = evidence(w), guards(w)
        expected = {**before, **{r['after']['id']: r['after'] for r in rows}}
        save(('commit' if args.apply else 'rehearsal') + '-evidence-protection.private.json',
             {'protected_tables': protected, 'evidence_before_digest': digest(before),
              'evidence_expected_digest': digest(expected), 'evidence_rows': len(before)})
        for row in rows:
            a = row['after']
            if w.execute('UPDATE ' + TABLE + ' SET component_ref=%s,plan_component_id=%s WHERE id::text=%s AND component_ref IS NULL',
                         [a['component_ref'], a['plan_component_id'], a['id']]).rowcount != 1:
                raise RuntimeError('Evidence target drift')
        if evidence(w) != expected or guards(w) != protected:
            raise RuntimeError('Protected data or evidence postimage changed')
        print(json.dumps({'stage': 'transaction_integrity_verified', 'records': len(rows)}), flush=True)
        p.rollback()
        p.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        fresh = p.execute('''SELECT to_jsonb(e) record,l.uuid::text
            FROM "Learner".evidence_files e JOIN ONLY "Learner".learners l
            ON l.enrolment_id::text=e.learner_id::text AND l.learner_type=e.learner_kind
            WHERE e.id::text=ANY(%s) ORDER BY e.id''', [ids]).fetchall()
        if fresh != [r['source'] for r in rows]:
            raise RuntimeError('Production evidence drift')
        if args.apply: w.commit()
        else: w.rollback()
        verify = connect('development')
        try:
            if evidence(verify) != (expected if args.apply else before) or guards(verify) != protected:
                raise RuntimeError('Independent readback or rollback verification failed')
        finally: verify.close()
        result = {'status': 'PASS', 'committed': args.apply, 'rollback_verified': not args.apply,
                  'digest': signature, 'component_references': len(rows),
                  'new_plan_pointers': sum(r['before']['plan_component_id'] is None for r in rows),
                  'all_other_evidence_and_protected_tables_unchanged': True, 'object_store_writes': 0}
        save('evidence-lineage-commit.json' if args.apply else 'evidence-lineage-rehearsal.json', result)
        print(json.dumps(result), flush=True)
    finally:
        w.rollback(); w.close(); p.close()


if __name__ == '__main__':
    try: main()
    except Exception as error:
        print(json.dumps({'status': 'BLOCKED', 'error': type(error).__name__,
                          'detail': str(error) if isinstance(error, RuntimeError) else 'See restricted diagnostics'}))
        raise SystemExit(1)
