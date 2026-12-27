"""Restore missing ORIGINAL Production month signoffs, never sign for a person.

Requires explicit authorization for original closure-state restoration. Signature
bytes, signer, signed timestamp and snapshot digest are copied unchanged. Dev's
normal signature-link/status triggers establish closure. Missing month containers
have NULL planned hours; existing targets and all original Dev history survive.
"""
import argparse
from collections import Counter, defaultdict
import json
import os
from pathlib import Path
import sys
import traceback

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'docs/audits'))
from psycopg.types.json import Jsonb
from apply_completed_hours_correction import connect, dev_writer, digest
from restore_production_plan_coverage import secure_folder, plan_state
from restore_missing_journal_sources import lock_journal_scopes

SCOPES = '''WITH requested AS (SELECT * FROM jsonb_to_recordset(%s::jsonb) x(uuid text,month text)),
    owners AS (SELECT l.id,l.uuid::text,l.enrolment_id,l.programme_id,l.aptem_id,r.month
    FROM requested r JOIN ONLY "Learner".learners l ON l.uuid::text=r.uuid) '''


def snapshot(db, scopes):
    owners = db.execute(SCOPES + 'SELECT * FROM owners ORDER BY uuid,month', [Jsonb(scopes)]).fetchall()
    signs = db.execute(SCOPES + '''SELECT o.uuid,to_jsonb(s) record FROM owners o
        JOIN "Learner".learner_monthly_signatures s ON s.learner_id=o.id AND s.report_month=o.month
        ORDER BY o.uuid,s.id''', [Jsonb(scopes)]).fetchall()
    targets = db.execute(SCOPES + '''SELECT o.uuid,to_jsonb(t) record FROM owners o
        JOIN "Learner".learner_monthly_targets t ON t.learner_id=o.id AND t.report_month=o.month
        ORDER BY o.uuid,t.id''', [Jsonb(scopes)]).fetchall()
    return {'owners': owners, 'signatures': signs, 'targets': targets}


def prepare(reference, current, scopes, *, original_mcm_programme=False):
    key = lambda r: (r['uuid'], r['month'])
    source_owners, target_owners = [{key(r): r for r in state['owners']} for state in (reference, current)]
    expected = {(r['uuid'], r['month']) for r in scopes}
    if original_mcm_programme and len(expected) != 1:
        raise ValueError('Historical programme approval is limited to one month')
    if set(source_owners) != expected or set(target_owners) != expected:
        raise ValueError('Owner scope is incomplete')
    if current['signatures']:
        raise ValueError('Existing signatures must never be overwritten or merged implicitly')
    signs = defaultdict(list)
    for row in reference['signatures']:
        sign = row['record']
        signs[(row['uuid'], sign['report_month'])].append(sign)
    targets = defaultdict(list)
    for row in current['targets']:
        targets[(row['uuid'], row['record']['report_month'])].append(row['record'])
    result = []
    for identity in sorted(expected):
        a, b = source_owners[identity], target_owners[identity]
        if (not a['programme_id'] or not b['programme_id'] or str(a['aptem_id']) != str(b['aptem_id'])
                or (a['programme_id'] != b['programme_id'] and not original_mcm_programme)):
            raise ValueError('Programme or legacy owner mismatch')
        signatures = signs[identity]
        if original_mcm_programme and (a['programme_id'] == b['programme_id']
                or a['enrolment_id'] != b['enrolment_id'] or len(signatures) != 1
                or signatures[0]['source_ref'].split(':')[0] not in ('lms-mcm', 'lms-mcm-coach')):
            raise ValueError('Only the approved original historical MCM scope may cross programmes')
        roles = [s['signer_role'] for s in signatures]
        if not signatures or len(roles) != len(set(roles)):
            raise ValueError('Missing or ambiguous original signoff')
        for s in signatures:
            if s['learner_id'] != a['id'] or not s['review_confirmed'] or not s['signed_at'] or not s['snapshot_digest']:
                raise ValueError('Original review evidence incomplete')
            if not s['signature_data'] and not s['signature_url']:
                raise ValueError('Original signature missing')
            if s['source_system'] != 'lms' or s['source_ref'].split(':')[0] not in ('lms-monthly', 'lms-mcm', 'lms-mcm-coach'):
                raise ValueError('Non-native historical source needs separate review')
            if ':programme:' in s['programme_key'] and not s['programme_key'].startswith(f"lms:{b['enrolment_id']}:programme:"):
                raise ValueError('Programme identity remapping required')
        existing = targets[identity]
        if len(existing) > 1 or existing and (existing[0]['programme_profile_id'] or
                existing[0]['programme_id'] not in (None, b['programme_id']) or existing[0]['month_status'] != 'open'):
            raise ValueError('Ambiguous or already closed target')
        monthly_roles = {s['signer_role'] for s in signatures if s['source_ref'].startswith('lms-monthly:')}
        result.append({'owner': b, 'signatures': signatures, 'target': existing[0] if existing else None,
                       'status': 'locked' if set(roles) == {'learner', 'coach'} else 'partially_signed',
                       'native_monthly': bool(monthly_roles),
                       'target_status': 'locked' if monthly_roles == {'learner', 'coach'} else
                                        'partially_signed' if monthly_roles else 'open'})
    return result


def protected(db, owners):
    tables = ('learners', 'learner_progress_entries', 'learner_activity_sources', 'learner_journal_rows',
              'learner_activity_reporting_segments', 'learner_free_courses', 'learner_free_course_progress',
              'learner_free_course_historical_activities', 'manual_month_finalization_events',
              'learning_reflection_submissions')
    hashes = {}
    for table in tables:
        column = 'id' if table == 'learners' else 'learner_id'
        if table == 'learner_free_course_historical_activities':
            predicate = 'assignment_id IN (SELECT id FROM "Learner".learner_free_courses WHERE learner_id=ANY(%s))'
        else:
            predicate = column + '=ANY(%s)'
        hashes[table] = db.execute(f'''SELECT count(*) n,md5(string_agg(md5(to_jsonb(t)::text),''
            ORDER BY md5(to_jsonb(t)::text))) hash FROM "Learner".{table} t WHERE {predicate}''', [owners]).fetchone()
    hashes['plan'] = plan_state(db, learner_ids=owners)
    return hashes


def existing_state(db, owners):
    signs = db.execute('SELECT to_jsonb(s) record FROM "Learner".learner_monthly_signatures s WHERE learner_id=ANY(%s) ORDER BY id', [owners]).fetchall()
    targets = db.execute('SELECT to_jsonb(t) record FROM "Learner".learner_monthly_targets t WHERE learner_id=ANY(%s) ORDER BY id', [owners]).fetchall()
    return {'signatures': [r['record'] for r in signs], 'targets': [r['record'] for r in targets]}


def verify_preserved(before, after, selected_target_ids, new_target_ids, new_signatures):
    signatures = {s['id']: s for s in after['signatures']}
    originals = {s['id']: s for s in before['signatures']}
    if signatures.keys() != originals.keys() | new_signatures.keys():
        raise ValueError('Unexpected signature identities')
    if any(signatures[i] != row for i, row in originals.items()) or any(signatures[i] != row for i, row in new_signatures.items()):
        raise ValueError('Original signature altered')
    targets = {t['id']: t for t in after['targets']}
    original_targets = {t['id']: t for t in before['targets']}
    if targets.keys() != original_targets.keys() | set(new_target_ids):
        raise ValueError('Unexpected target identities')
    for ident, row in original_targets.items():
        ignored = {'actual_seconds_total', 'actual_updated_at', 'actual_summary'}
        if ident in selected_target_ids:
            ignored |= {'month_status'}
        normalize = lambda r: {k: v for k, v in r.items() if k not in ignored}
        if normalize(row) != normalize(targets[ident]):
            raise ValueError('Existing target or planned value changed')
    if any(targets[i]['target_hours'] is not None for i in new_target_ids):
        raise ValueError('New container must not add planned hours')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--evidence', type=Path)
    parser.add_argument('--plan', type=Path)
    parser.add_argument('--original-mcm-programme', action='store_true',
                        help='Approved single original MCM capture; retain its programme and the current Dev programme')
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument('--rehearse', action='store_true')
    modes.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    private = (Path(os.environ['LOCALAPPDATA']) / 'LMSPrivateBackups').resolve()
    path = args.plan or args.evidence
    if not path or not path.resolve().is_relative_to(private) or bool(args.plan) == bool(args.evidence):
        raise ValueError('One private evidence or reviewed plan path required')
    if not args.plan and (args.apply or args.rehearse):
        raise ValueError('Reviewed plan required for writes')
    data = json.loads(path.read_text())
    if args.plan and bool(data.get('original_mcm_programme')) != args.original_mcm_programme:
        raise ValueError('Historical programme mode differs from reviewed plan')
    scopes = data['scopes']
    if not 1 <= len(scopes) <= 100 or len({(r['uuid'], r['month']) for r in scopes}) != len(scopes):
        raise ValueError('Bounded unique month scopes required')
    p, d = connect('production'), connect('development')
    try:
        reference, current = snapshot(p, scopes), snapshot(d, scopes)
        plan = prepare(reference, current, scopes, original_mcm_programme=args.original_mcm_programme)
        # The unique original scope must also be unoccupied by a different owner.
        refs = [s['source_learner_id'] for r in plan for s in r['signatures']]
        occupied = d.execute('SELECT to_jsonb(s) record FROM "Learner".learner_monthly_signatures s WHERE source_learner_id=ANY(%s)', [refs]).fetchall()
        keys = {(s['source_learner_id'], s['programme_key'], s['report_month'], s['signer_role']) for r in plan for s in r['signatures']}
        if any(tuple(r['record'][k] for k in ('source_learner_id', 'programme_key', 'report_month', 'signer_role')) in keys for r in occupied):
            raise ValueError('Original signature scope collision')
        if args.plan and (reference != data['production'] or current != data['development']):
            raise ValueError('Reviewed reference drift')
        folder = secure_folder('my-progress-month-closure-reference')
        payload = {'scopes': scopes, 'production': reference, 'development': current,
                   'original_mcm_programme': args.original_mcm_programme}
        (folder / 'plan.private.json').write_text(json.dumps(payload, default=str))
        report = {'scopes': len(plan), 'signatures': sum(len(r['signatures']) for r in plan),
                  'missing_containers': sum(r['target'] is None and r['native_monthly'] for r in plan),
                  'statuses': dict(Counter(r['status'] for r in plan)), 'private_folder': str(folder), 'applied': False}
        print(json.dumps(report), flush=True)
        if not (args.apply or args.rehearse):
            return
    finally:
        p.close()
        d.close()
    writer = dev_writer()
    owners = sorted({r['owner']['id'] for r in plan})
    try:
        lock_journal_scopes(writer, [(r['owner']['id'], r['owner']['month']) for r in plan])
        writer.execute('SELECT id FROM ONLY "Learner".learners WHERE id=ANY(%s) ORDER BY id FOR UPDATE', [owners]).fetchall()
        writer.execute('LOCK TABLE "Learner".learner_monthly_targets,"Learner".learner_monthly_signatures IN SHARE ROW EXCLUSIVE MODE')
        if snapshot(writer, scopes) != current:
            raise ValueError('Closure scope changed')
        baseline = existing_state(writer, owners)
        protection = protected(writer, owners)
        (folder / 'before.private.json').write_text(json.dumps({'state': baseline, 'protected': protection}, default=str))
        new_targets, selected_targets, new_signatures = [], [], {}
        for row in plan:
            owner, target = row['owner'], row['target']
            if target is None and row['native_monthly']:
                target = writer.execute('''INSERT INTO "Learner".learner_monthly_targets
                    (learner_id,report_month,programme_id,target_hours,source_system,source_ref,basis,updated_by)
                    VALUES (%s,%s,%s,NULL,'production_reference',%s,'Original month closure; no planned hours imported',%s)
                    RETURNING to_jsonb(learner_monthly_targets) record''',
                    [owner['id'], owner['month'], owner['programme_id'], folder.name, folder.name]).fetchone()['record']
                new_targets.append(target['id'])
            if target is not None:
                selected_targets.append(target['id'])
            for signature in row['signatures']:
                values = {k: v for k, v in signature.items() if k != 'id'}
                # MCM captures retain their original review identity and remain
                # unlinked, as required by Dev's existing programme-scope trigger.
                monthly_target = target['id'] if signature['source_ref'].startswith('lms-monthly:') else None
                values.update(learner_id=owner['id'], monthly_target_id=monthly_target)
                columns = ','.join('"' + k + '"' for k in values)
                created = writer.execute(f'''INSERT INTO "Learner".learner_monthly_signatures ({columns})
                    SELECT {columns} FROM jsonb_populate_record(NULL::"Learner".learner_monthly_signatures,%s::jsonb)
                    RETURNING to_jsonb(learner_monthly_signatures) record''', [Jsonb(values)]).fetchone()['record']
                if any(created[k] != value for k, value in values.items()):
                    raise ValueError('Original signature bytes, dates or scope changed')
                new_signatures[created['id']] = created
            if target is not None:
                status = writer.execute('SELECT month_status FROM "Learner".learner_monthly_targets WHERE id=%s', [target['id']]).fetchone()['month_status']
                if status != row['target_status']:
                    raise ValueError('Original signoffs did not establish expected target status')
        after = existing_state(writer, owners)
        verify_preserved(baseline, after, selected_targets, new_targets, new_signatures)
        if protected(writer, owners) != protection:
            raise ValueError('Evidence, Free Courses, original allocations or plan changed')
        receipt = dict(report, applied=args.apply, rollback_rehearsal=args.rehearse)
        (folder / 'validated.private.json').write_text(json.dumps({'after': after, 'protected': protection,
                    'new_targets': new_targets, 'new_signatures': new_signatures}, default=str))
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
        if existing_state(fresh, owners) != (after if args.apply else baseline) or protected(fresh, owners) != protection:
            raise ValueError('Independent closure verification failed')
    finally:
        fresh.close()
    receipt['independently_verified'] = True
    (folder / 'receipt.json').write_text(json.dumps(receipt))
    print(json.dumps(receipt), flush=True)


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print(json.dumps({'status': 'blocked', 'error': type(error).__name__, 'sqlstate': getattr(error, 'sqlstate', None),
                          'guard': str(error) if type(error) is ValueError else None,
                          'frames': [{'file': Path(f.filename).name, 'line': f.lineno} for f in traceback.extract_tb(error.__traceback__)[-3:]]}))
        raise SystemExit(1)
