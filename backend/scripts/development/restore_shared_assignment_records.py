"""Guarded assignment restoration on verified Dev, after rollback rehearsal.

Production is always read-only. Uses the existing canonical restoration helpers;
Retains full preimages for verified older drafts. Does not alter curriculum or
disable database triggers.
"""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
import sys
import traceback

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'docs/audits'))
import rehearse_accepted_assignments as base
from rehearse_merged_assignments import insert_json, all_submission_hashes
from psycopg.types.json import Jsonb
from prepare_shared_assignment_repairs import draft


def normalize(value):
    return json.loads(json.dumps(value, default=str))


def protected(db, owner_ids, progress_ids=(), submission_ids=(), evidence_ids=()):
    state = base.fingerprint_state(db, owner_ids, exclude_progress=progress_ids,
        exclude_submissions=submission_ids, exclude_evidence=evidence_ids)
    # The original helper's global accepted-assignment check also sees our new
    # rows. Exclude exactly those inserted IDs while retaining all old rows.
    state['protected16'] = db.execute('''SELECT count(*) n,md5(string_agg(md5(to_jsonb(p)::text),'' ORDER BY id)) h
        FROM "Learner".learner_progress_entries p WHERE component_type='assignment'
        AND component_link_status='linked' AND accepted AND deleted_at IS NULL AND NOT(id=ANY(%s))''', [list(progress_ids)]).fetchone()
    for table in ('curriculum.modules', 'curriculum.weeks', 'curriculum.components',
                  '"Learner".learner_training_plan_modules', '"Learner".learner_training_plan_weeks',
                  '"Learner".learner_training_plan_components'):
        state[table] = db.execute("SELECT count(*) n,md5(string_agg(h,'' ORDER BY h)) h FROM (SELECT md5(to_jsonb(t)::text) h FROM " + table + ' t) x').fetchone()
    # Canonical Dev has normalized KSB tables instead of legacy ksb_mappings.
    from psycopg import sql
    ksb_tables = db.execute("SELECT tablename FROM pg_tables WHERE schemaname='curriculum' AND tablename LIKE '%ksb%' ORDER BY tablename").fetchall()
    for item in ksb_tables:
        table = item['tablename']
        state['curriculum.'+table] = db.execute(sql.SQL("SELECT count(*) n,md5(string_agg(h,'' ORDER BY h)) h FROM (SELECT md5(to_jsonb(t)::text) h FROM {} t) x").format(sql.Identifier('curriculum', table))).fetchone()
    return state


def fresh(p, d, rows):
    prepared = []
    for row in rows:
        if row['operation'] in ('restore_missing_draft', 'update_older_draft'):
            candidate = {'id': row['submission']['id'], 'component': row['plan']['component_id']}
            value = draft(p, d, candidate, allow_update=row['operation']=='update_older_draft',
                          preserve_source_evidence='source_evidence_catalogue' in row)
        else:
            sid = row['source']['record']['id']
            bundle = base.source_bundle(p, [sid], expected_ksbs=None)
            values, _ = base.prepare(p, d, bundle, allow_owned_assignment_week_move=True,
                allow_later_attempt=row['operation']=='restore_later_accepted_attempt',
                allow_historical_assignment=row['operation']=='restore_historical_progress_and_submission',
                preserve_source_evidence='source_evidence_catalogue' in row)
            updating = row['operation'] in ('restore_progress_update_submission','restore_later_accepted_attempt')
            if len(values) != 1 or bool(values[0]['before_submission']) != updating:
                raise RuntimeError('Missing-record scope changed')
            value = values[0]
            value.update(operation=row['operation'], source_bundle=bundle)
            # Never introduce new calculated hours into signed/finalized months.
            held = d.execute('''SELECT EXISTS(SELECT 1 FROM "Learner".learner_monthly_signatures
                WHERE learner_id=%s AND report_month=%s) OR EXISTS(SELECT 1 FROM "Learner".manual_month_finalization_events
                WHERE learner_id=%s AND report_month=%s) protected''',
                [value['owner']['id'], value['month'], value['owner']['id'], value['month']]).fetchone()['protected']
            if held:
                raise RuntimeError('Signed or finalized month requires separate review')
        if normalize(value) != row:
            raise RuntimeError('Source or destination manifest drift')
        prepared.append(value)
    return prepared


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('folder', type=Path)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    folder = args.folder.resolve()
    if not folder.is_relative_to((Path(os.environ['LOCALAPPDATA']) / 'LMSPrivateBackups').resolve()):
        raise RuntimeError('Restricted evidence folder required')
    rows = json.loads((folder / 'repair-manifest.private.json').read_text())
    digest = base.digest(rows)
    if not rows:
        raise RuntimeError('No verified repairs')
    if args.apply:
        receipt = json.loads((folder / 'rehearsal.json').read_text())
        if receipt.get('status') != 'PASS' or receipt.get('manifest_digest') != digest or not receipt.get('rollback_verified'):
            raise RuntimeError('Exact successful rollback rehearsal required')
    p = base.connect('production')
    w = base.dev_writer()
    committed = False
    try:
        if not w.execute("SELECT pg_try_advisory_xact_lock(hashtextextended('lms:exclusive-recovery:dev:green-term-97168878',0)) ok").fetchone()['ok']:
            raise RuntimeError('Another recovery holds the Dev lock')
        w.execute("SET LOCAL lock_timeout='60s'")
        w.execute('LOCK TABLE "Learner".learner_training_plan_modules,"Learner".learner_training_plan_weeks,"Learner".learner_training_plan_components IN SHARE MODE')
        w.execute("SET LOCAL lock_timeout='5s'")
        owner_ids = sorted({r['owner']['id'] for r in rows})
        for filename, expected_count in (('additional-protected-repairs.private.json',16),
                                         ('followup-protected-repairs.private.json',3)):
            additional_path = folder / filename
            if not additional_path.exists():
                continue
            additional = json.loads(additional_path.read_text())
            if sum(len(row['repairs']) for row in additional) != expected_count:
                raise RuntimeError('Prior continuation repair protection is incomplete')
            actual_owners = w.execute('SELECT id,uuid::text FROM ONLY "Learner".learners WHERE uuid::text=ANY(%s)',
                                     [[row['uuid'] for row in additional]]).fetchall()
            if {r['uuid']:r['id'] for r in actual_owners} != {r['uuid']:r['id'] for r in additional}:
                raise RuntimeError('Prior continuation canonical identities changed')
            owner_ids = sorted(set(owner_ids) | {r['id'] for r in actual_owners})
        if (folder / 'protected-repair-owners.private.json').exists():
            from restore_assignment_week_links import guard_owners
            owner_ids = guard_owners(w, folder, owner_ids)
        w.execute('LOCK TABLE curriculum.components IN SHARE MODE NOWAIT')
        sub_ids = [r['submission']['id'] for r in rows]
        if len(set(sub_ids)) != len(sub_ids):
            raise RuntimeError('Duplicate repair identity')
        w.execute('LOCK TABLE '+base.PROGRESS+','+base.SUBMISSIONS+',"Learner".ksb_learner_progress,"Learner".evidence_files IN SHARE ROW EXCLUSIVE MODE')
        w.execute('SELECT id FROM ONLY "Learner".learners WHERE id=ANY(%s) ORDER BY id FOR UPDATE', [owner_ids]).fetchall()
        prepared = fresh(p, w, rows)
        print(json.dumps({'stage': 'fresh_manifest_verified', 'records': len(prepared)}), flush=True)
        before_submissions = base.read_submissions(w, sub_ids)
        before = protected(w, owner_ids, submission_ids=sub_ids)
        other_submissions = all_submission_hashes(w, sub_ids)
        base.save(folder, 'repair-protected-before.private.json', before)
        before_counts = w.execute('SELECT count(*) n FROM '+base.PROGRESS+' WHERE learner_id=ANY(%s)', [owner_ids]).fetchone()['n']
        native = [r for r in prepared if r['progress'] is not None]
        orders = {r['learner_id']: r['n'] for r in w.execute('SELECT learner_id,coalesce(max(entry_order),0) n FROM '+base.PROGRESS+' WHERE learner_id=ANY(%s) GROUP BY learner_id', [owner_ids])}
        inserts = []
        for row in native:
            record = dict(row['progress']); owner = row['owner']['id']
            orders[owner] = orders.get(owner, 0) + 1
            record['entry_order'] = orders[owner]
            record['source_payload'] = {**(record.get('source_payload') or {}), 'production_native_restore': {
                'actor': folder.name, 'source_progress_id': row['source']['record']['id'],
                'source_entry_order': row['source']['record']['entry_order'], 'source_fingerprint': base.digest(row['source']['record'])}}
            inserts.append((row['source'], record))
        mapping = base.insert_inputs(w, inserts) if inserts else []
        print(json.dumps({'stage': 'progress_rehearsed' if not args.apply else 'progress_staged', 'records': len(mapping)}), flush=True)
        ids = [r['destination_id'] for r in mapping]
        mapped = {r['source_id']: r['destination_id'] for r in mapping}
        evidence_ids, expected_subs, expected_ksbs = [], {}, []
        expected_evidence = {}
        for row in prepared:
            progress_id = mapped[row['source']['record']['id']] if row['progress'] is not None else None
            for ksb in row['ksbs']:
                target = {**ksb, 'progress_id': progress_id}
                insert_json(w, '"Learner".ksb_learner_progress', target)
                expected_ksbs.append(target)
            for attachment in row['attachments']:
                if attachment['insert'] is None:
                    continue
                target = {**attachment['insert'], 'progress_entry_id': attachment.get('retained_progress_id', progress_id)}
                if target['id'] in evidence_ids:
                    raise RuntimeError('Duplicate evidence identity')
                insert_json(w, '"Learner".evidence_files', target)
                evidence_ids.append(target['id'])
                expected_evidence[str(target['id'])] = target
            target = {**row['submission'], 'progress_entry_id': progress_id}
            old = row['before_submission']
            if old:
                fields = sorted(k for k in target if k!='id' and target[k]!=old['row'].get(k))
                if fields:
                    w.execute('WITH x AS (SELECT * FROM jsonb_populate_record(NULL::'+base.SUBMISSIONS+',%s::jsonb)) UPDATE '+base.SUBMISSIONS+
                        ' s SET '+','.join('"'+k+'"=x."'+k+'"' for k in fields)+' FROM x WHERE s.id=x.id', [Jsonb(target)])
            else:
                insert_json(w, base.SUBMISSIONS, target)
            expected_subs[target['id']] = target
            w.execute('''INSERT INTO "Learner".learner_activity_revisions
                (learner_id,progress_id,report_month,source_system,source_ref,change_kind,before_snapshot,after_snapshot,actor,changed_at)
                VALUES (%s,%s,%s,'assignment_parity_restore',%s,'submission_restored',%s,%s,%s,clock_timestamp())''',
                [row['owner']['id'], progress_id, row.get('month'), target['id'], Jsonb(old['row'] if old else {}), Jsonb(target), folder.name])
        # Historical replay must not emit rewards. Delete only queue rows for
        # newly inserted Progress IDs; old queue entries are not touched.
        suppressed = {name: w.execute('DELETE FROM "Engagement".'+name+' WHERE progress_id=ANY(%s)', [ids]).rowcount
                      for name in ('shared_reward_outbox', 'shared_reward_saved_progress')}
        actual = base.read_submissions(w, sub_ids)
        actual_evidence = {str(r['record']['id']): r['record'] for r in w.execute(
            'SELECT to_jsonb(e) record FROM "Learner".evidence_files e WHERE id::text=ANY(%s)', [list(expected_evidence)])}
        if actual_evidence != expected_evidence:
            raise RuntimeError('Inserted evidence postimage differs')
        if {k: v['row'] for k, v in actual.items()} != expected_subs:
            raise RuntimeError('Submission postimage differs')
        if base.snapshot(w, ids) != {r['destination_id']: {'uuid': r['owner_uuid'], 'record': r['record']} for r in mapping}:
            raise RuntimeError('Trigger changed restored Progress')
        if protected(w, owner_ids, ids, sub_ids, evidence_ids) != before or all_submission_hashes(w, sub_ids) != other_submissions:
            raise RuntimeError('Existing records or protected curriculum changed')
        if w.execute('SELECT count(*) n FROM '+base.PROGRESS+' WHERE learner_id=ANY(%s)', [owner_ids]).fetchone()['n'] != before_counts + len(ids):
            raise RuntimeError('Unexpected duplicate Progress')
        actual_ksbs = [r['record'] for r in w.execute('SELECT to_jsonb(k) record FROM "Learner".ksb_learner_progress k WHERE progress_id=ANY(%s)', [ids])]
        keyed = {(r['progress_id'], r['position']): r for r in actual_ksbs}
        if len(actual_ksbs) != len(expected_ksbs) or any(any(keyed[(r['progress_id'], r['position'])].get(k) != v for k, v in r.items()) for r in expected_ksbs):
            raise RuntimeError('KSB postimage differs')
        post = {'mapping': mapping, 'submissions': actual, 'evidence_ids': evidence_ids, 'ksbs': actual_ksbs,
                'owner_ids': owner_ids, 'manifest_digest': digest}
        base.save(folder, ('commit' if args.apply else 'rehearsal')+'-postimages.private.json', post)
        # Refresh Production's read-only snapshot immediately before completing
        # this transaction; never commit stale source content.
        p.rollback()
        p.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        for row in rows:
            if 'source_evidence_catalogue' in row:
                from preserve_assignment_evidence_catalogue import read_catalogue
                source_identity = row.get('source', row.get('source_submission'))['uuid']
                if normalize(read_catalogue(p, source_identity, row['submission']['evidence_files'])) != row['source_evidence_catalogue']:
                    raise RuntimeError('Late source evidence catalogue drift')
            for attachment in row['attachments']:
                if attachment['insert'] is not None:
                    original = attachment['source']['record']
                    current = p.execute('SELECT to_jsonb(e) record FROM "Learner".evidence_files e WHERE id::text=%s', [str(original['id'])]).fetchone()
                    if not current or current['record'] != original:
                        raise RuntimeError('Late Production evidence metadata drift')
            if row['progress'] is None:
                source = base.read_submissions(p, [row['submission']['id']], True)
                if normalize(source.get(row['submission']['id'])) != row['source_submission']:
                    raise RuntimeError('Late Production submission drift')
            elif normalize(base.source_bundle(p, [row['source']['record']['id']], expected_ksbs=None)) != row['source_bundle']:
                raise RuntimeError('Late Production progress graph drift')
            if row.get('attempt_lineage') is not None:
                from assignment_attempt_lineage import verify_ledgers
                source_submission = base.read_submissions(p, [row['submission']['id']], True)[row['submission']['id']]
                if normalize(verify_ledgers(p, w, source_submission, row['before_submission'])) != row['attempt_lineage']:
                    raise RuntimeError('Late previous-attempt lineage drift')
            if row['operation'] == 'restore_historical_progress_and_submission':
                from restore_assignment_week_links import source_assignment
                if source_assignment(p, row['source']['uuid'], row['source']['record']['component_ref']):
                    raise RuntimeError('Historical source assignment became current during restoration')
        if args.apply:
            w.commit(); committed = True
        else:
            w.rollback()
        w.close(); w = None
        verify = base.connect('development')
        try:
            readback_evidence = {str(r['record']['id']): r['record'] for r in verify.execute(
                'SELECT to_jsonb(e) record FROM "Learner".evidence_files e WHERE id::text=ANY(%s)', [list(expected_evidence)])}
            if readback_evidence != (expected_evidence if args.apply else {}):
                raise RuntimeError('Independent evidence readback differs')
            if args.apply:
                if base.read_submissions(verify, sub_ids) != actual or base.snapshot(verify, ids) != {r['destination_id']: {'uuid': r['owner_uuid'], 'record': r['record']} for r in mapping}:
                    raise RuntimeError('Independent committed readback differs')
                if protected(verify, owner_ids, ids, sub_ids, evidence_ids) != before:
                    raise RuntimeError('Independent preservation check differs')
            elif base.read_submissions(verify, sub_ids) != before_submissions or base.snapshot(verify, ids) or protected(verify, owner_ids, submission_ids=sub_ids) != before:
                raise RuntimeError('Independent rollback verification failed')
        finally:
            verify.close()
        receipt = {'status': 'PASS', 'committed': committed, 'rollback_verified': not args.apply,
                   'manifest_digest': digest, 'submissions': len(sub_ids), 'progress': len(ids), 'ksbs': len(actual_ksbs),
                   'evidence_metadata': len(evidence_ids), 'suppressed_replay_queue_rows': suppressed,
                   'acceptance': 'DATABASE ONLY: final API/UI and full population parity still required'}
        base.save(folder, 'commit.json' if args.apply else 'rehearsal.json', receipt)
        print(json.dumps(receipt), flush=True)
    except Exception as error:
        base.save(folder, 'repair-error.private.json', {'error': type(error).__name__, 'detail': str(error), 'committed': committed,
            'frames': [{'file': Path(f.filename).name, 'line': f.lineno} for f in traceback.extract_tb(error.__traceback__)]})
        raise
    finally:
        if w is not None:
            w.rollback(); w.close()
        p.close()


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print(json.dumps({'status': 'BLOCKED', 'error': type(error).__name__}), flush=True)
        raise SystemExit(1)
