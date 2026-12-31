"""Attributed baseline, rehearsal and approved Dev execution in one write window."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys

from ksb45_dev_correction import (Correction, VerificationBarrier, ROOT, connect,
    normalized, require, save_csv)
from ksb45_source_window import SourceWindow

PACKAGE=ROOT/'backend/.qa-tmp/ksb45-handoff'
PROOF=PACKAGE/'chart-feedback-amendment-proof.private.json'


def digest(c):
    return hashlib.sha256(c.gate_digest().encode()+Path(__file__).read_bytes()+
        Path(__file__).with_name('ksb45_source_window.py').read_bytes()+PROOF.read_bytes()).hexdigest()


def source_paths():
    names=subprocess.check_output(['git','ls-files','--cached','--others','--exclude-standard','-z',
        '--','backend','frontend/src','frontend/package.json'],cwd=ROOT).decode().split('\0')
    paths={ROOT/name for name in names if name and Path(name).suffix in
        {'.py','.ts','.tsx','.js','.jsx','.json','.sql','.toml'}
        and not name.startswith('backend/reports/') and (ROOT/name).is_file()}
    paths.update(PACKAGE/name for name in ('prepared-cache-plan.private.json','reconciled-baseline.json',
        'compensated-baseline.json','reconciled-regression-gate.json','chart-feedback-amendment-proof.private.json',
        'chart-revision-transaction-trace.private.json','chart-triggers-live.private.json'))
    for manifest in ('reconciled-baseline.json','compensated-baseline.json'):
        paths.update(PACKAGE/name for name in json.loads((PACKAGE/manifest).read_text())['files'])
    paths.add(Path(json.loads(PROOF.read_text())['source_preimage']))
    for name in ('.git/index.lock','.git/HEAD.lock','.git/refs/heads/dev.lock'):
        require(not (ROOT/name).exists(),'An active Git write prevents the source window')
    paths.update(ROOT/name for name in ('.git/HEAD','.git/index','.git/refs/heads/dev','.git/packed-refs')
                 if (ROOT/name).is_file())
    return paths


def verify_feedback(db,proof):
    saved=proof['current']
    row=db.execute('SELECT to_jsonb(s) row,xmin::text transaction_id FROM "Learner".learning_reflection_submissions s WHERE id=%s',
        [saved['row']['id']]).fetchone()
    require(row['row']==saved['row'] and row['transaction_id']==saved['transaction_id'],
            'The independently amended reflection changed')


def attributed_baseline(c,db,*,reading_chart_change=None):
    proof=json.loads(PROOF.read_text())
    require(proof['changed_fields']==['coach_feedback','full_submission'] and
            proof['previous_feedback_matches_preimage'] and proof['same_transaction_as_revision'],
            'Feedback amendment attribution is incomplete')
    require(hashlib.sha256(Path(proof['source_preimage']).read_bytes()).hexdigest()==proof['preimage_sha256'],
            'Retained feedback preimage changed')
    accounts=proof['actor_accounts']
    require(len(accounts)==1 and accounts[0]['record']['Subject_type']=='staff' and
            accounts[0]['record']['Is_active'] is True,'Amendment actor attribution missing')
    trace=json.loads((PACKAGE/'chart-revision-transaction-trace.private.json').read_text())
    owner=trace['revision']['learner_id']
    require(owner not in c.ids and trace['revision']['revision']==30984 and
            proof['current']['transaction_id']==trace['revision']['transaction_id'],
            'Unexpected chart amendment scope')
    verify_feedback(db,proof)
    expected_triggers=json.loads((PACKAGE/'chart-triggers-live.private.json').read_text())
    actual_triggers=db.execute("""SELECT n.nspname,c.relname,t.tgname,t.tgenabled,pg_get_triggerdef(t.oid) definition
        FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid JOIN pg_namespace n ON n.oid=c.relnamespace
        WHERE NOT t.tgisinternal AND t.tgname LIKE 'coach_chart_event_%' ORDER BY 1,2,3""").fetchall()
    actual_functions=db.execute("""SELECT n.nspname,p.proname,pg_get_functiondef(p.oid) definition
        FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE p.prokind='f'
        AND (p.proname LIKE 'coach_chart_event_%' OR p.proname='invalidate_chart_inputs') ORDER BY 1,2""").fetchall()
    require(actual_triggers==expected_triggers['triggers'] and actual_functions==expected_triggers['functions'],
            'Chart invalidation definitions changed since attribution')
    actual_chart=db.execute('SELECT * FROM "Coach".chart_input_revision ORDER BY learner_id').fetchall()
    original=json.loads((PACKAGE/'fresh-reconciled-v2-records.private.json').read_text())['all_chart']
    expected=[{**row,'revision':row['revision']+(1 if row['learner_id']==owner else 0)} for row in original]
    if reading_chart_change is not None:
        change=reading_chart_change
        require(set(change)=={'before','after','transaction_id','progress_id'},
                'Incomplete native-reading chart attribution')
        prior,current=change['before'],change['after']
        require(set(prior)==set(current)=={'learner_id','revision'} and
                prior['learner_id']==current['learner_id'] and prior['learner_id'] not in c.ids and
                current['revision']>prior['revision'] and expected.count(prior)==1,
                'Unexpected native-reading chart scope')
        evidence=db.execute('''SELECT p.learner_id,p.source_system,p.actual_basis,p.accepted,p.deleted_at,
            p.xmin::text progress_transaction,r.xmin::text chart_transaction
            FROM "Learner".learner_progress_entries p JOIN "Coach".chart_input_revision r ON r.learner_id=p.learner_id
            WHERE p.id=%s''',[change['progress_id']]).fetchone()
        require(evidence and evidence['learner_id']==current['learner_id'] and
                evidence['source_system']=='studio_weekly_reading' and evidence['actual_basis']=='signed_weekly_reading' and
                evidence['accepted'] is True and evidence['deleted_at'] is None and
                evidence['progress_transaction']==evidence['chart_transaction']==change['transaction_id'],
                'Chart change is not in the verified native-reading transaction')
        expected=[current if row==prior else row for row in expected]
    require(actual_chart==expected,'Chart revisions differ beyond the attributed amendment')
    snapshot=c.snapshot(db)
    require(normalized(snapshot[0])==c.original,'Target learner baseline changed')
    require(normalized(snapshot[1])==c.original_integrity,'Protected baseline changed')
    changed=[a['check_name'] for a,b in zip(c.original_extra,normalized(snapshot[2])) if a!=b]
    require(changed==['other_chart_revisions'],'Unexpected additional baseline difference')
    # Accept only the exact transition proven above; all 35 checks remain exact
    # for this new baseline and throughout rehearsal and execution.
    c.original_extra=normalized(snapshot[2])
    c.check_baseline(snapshot)
    c.write_evidence('fresh-chart-attributed',snapshot)
    (PACKAGE/'fresh-chart-attributed-chart.private.json').write_text(json.dumps(actual_chart))
    names=[f'fresh-chart-attributed-{kind}.csv' for kind in ('learners','integrity','additional-integrity')]
    names.append('fresh-chart-attributed-chart.private.json')
    receipt={'attribution':'RECORDED_STAFF_FEEDBACK_AMENDMENT','revision_before':30983,'revision_after':30984,
        'amendment_at':proof['amendment_timestamp'],'proof_sha256':hashlib.sha256(PROOF.read_bytes()).hexdigest(),
        'captured_at':str(db.execute('SELECT current_timestamp at').fetchone()['at']),
        'checks':35,'learners':45,'files':{name:hashlib.sha256((PACKAGE/name).read_bytes()).hexdigest() for name in names}}
    (PACKAGE/'attributed-chart-baseline.json').write_text(json.dumps(receipt,indent=2))
    return snapshot,proof


def run(execute,baseline_only=False):
    c=Correction(PACKAGE)
    committed=False
    barrier=None
    with SourceWindow(source_paths()) as source_window:
        print('Source write window acquired:',len(source_window.paths),'files; reads remain available',flush=True)
        if not baseline_only:
            c.check_regressions()
        code=digest(c)
        with connect() as discovery:
            tables=c.window_tables(discovery)
        try:
            with connect() as db:
                db.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ WRITE')
                db.execute("SET LOCAL statement_timeout='60s'")
                # Do not wait behind, terminate, or cancel an active writer.
                db.execute('LOCK TABLE '+','.join(tables)+' IN SHARE ROW EXCLUSIVE MODE NOWAIT')
                require(c.window_tables(db)==tables,'Source table population changed')
                print('Continuous Dev write window acquired:',len(tables),'tables',flush=True)
                before,proof=attributed_baseline(c,db)
                if baseline_only:
                    db.rollback()
                    print('Attributed 35-check baseline captured; no correction writes; regression gate remains blocked',flush=True)
                    return
                backups=c.backups(db)
                c.check_readers(db,before[0])
                c.write_evidence('rehearsal-before',before)
                db.execute('SAVEPOINT approved_rehearsal')
                created=c.apply(db)
                require(c.apply_prepared_caches(db)==len(c.prepared_caches()['rows']),'Rehearsal caches incomplete')
                require(c.apply_prepared_caches(db)==0,'Rehearsal cache synchronization is not idempotent')
                c.check_caches(db)
                during=c.snapshot(db)
                c.check_changed(before,during,db)
                verify_feedback(db,proof)
                c.write_evidence('rehearsal-during',during)
                c.reverse_in_transaction(db,before,during,created,backups)
                db.execute('ROLLBACK TO SAVEPOINT approved_rehearsal')
                db.execute('RELEASE SAVEPOINT approved_rehearsal')
                require(c.snapshot(db)==before,'Rehearsal savepoint restoration failed')
                # Outer table locks remain held while a distinct read-only
                # connection verifies the exact original committed baseline.
                with connect() as independent:
                    independent.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
                    independent.execute("SET LOCAL statement_timeout='15s'")
                    restored=c.snapshot(independent)
                    require(restored==before,'Independent rehearsal rollback mismatch')
                    c.check_baseline(restored)
                    verify_feedback(independent,proof)
                    c.write_evidence('rehearsal-independent-rollback',restored)
                require(digest(c)==code,'Validated source or plan changed')
                gate={'rehearsal':'PASS','independent_rollback':'PASS','compensation_rehearsal':'PASS',
                    'learners':45,'mappings':75097,'achieved':73331,'total':75097,'accepted_seconds':80669036,
                    'integrity_checks':30,'additional_integrity_checks':5,'code_and_cache_plan_sha256':code,
                    'continuous_window':True,'permanent_execution':'NOT_RUN'}
                (PACKAGE/'fresh-rehearsal-result.json').write_text(json.dumps(gate,indent=2)+'\n')
                print('Fresh rehearsal and independent rollback: 35/35 and 45/45',flush=True)
                if not execute:
                    db.rollback()
                    return
                c.write_evidence('execution-before',before)
                (PACKAGE/'execution-cache-backups.private.json').write_text(json.dumps(backups,default=str,indent=2))
                created=c.apply(db)
                require(c.apply_prepared_caches(db)==len(c.prepared_caches()['rows']),'Execution caches incomplete')
                require(c.apply_prepared_caches(db)==0,'Execution cache synchronization is not idempotent')
                c.check_caches(db)
                after=c.snapshot(db)
                c.check_changed(before,after,db)
                verify_feedback(db,proof)
                c.write_evidence('execution-verified-before-commit',after)
                save_csv(PACKAGE/'execution-created-definitions.csv',created)
                require(digest(c)==code,'Validated source or plan changed before commit')
                barrier=VerificationBarrier(tables)
                barrier.queue(db)
                waiters=db.execute('''SELECT l.pid,l.mode,l.relation::regclass::text relation,
                    a.application_name,a.backend_type,a.state,a.xact_start,a.query_start,
                    a.wait_event_type,a.wait_event,md5(a.query) query_fingerprint
                    FROM pg_locks l LEFT JOIN pg_stat_activity a ON a.pid=l.pid WHERE NOT l.granted
                    AND l.locktype='relation' AND l.pid<>%s AND l.relation IN
                    (SELECT relation FROM pg_locks WHERE pid=pg_backend_pid() AND mode='ShareRowExclusiveLock')''',
                    [barrier.pid]).fetchall()
                (PACKAGE/'precommit-competing-writers.private.json').write_text(
                    json.dumps(waiters,default=str,indent=2))
                require(not waiters,'Another writer is queued; no commit in an overlapping window')
                db.commit()
                committed=True
                barrier.wait()
                print('Dev correction committed; independent verification started under barrier',flush=True)
            with connect() as independent:
                independent.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
                independent.execute("SET LOCAL statement_timeout='15s'")
                verified=c.snapshot(independent)
                require(verified==after,'Independent post-commit snapshot mismatch')
                c.check_changed(before,verified,independent)
                c.check_caches(independent)
                verify_feedback(independent,proof)
                c.write_evidence('execution-independent-after',verified)
            with (ROOT/'backend/reports/historical-ksb-independent-hours.log').open('w') as log:
                checked=subprocess.run([sys.executable,str(Path(__file__).with_name('ksb45_cache_diagnostic.py')),
                    '--verify-plan'],stdout=log,stderr=subprocess.STDOUT)
            require(checked.returncode==0,'Independent canonical hour/cache verification failed')
            require(digest(c)==code,'Source or plan changed during independent verification')
            comparison=[]
            for a,b in zip(before[0],verified[0]):
                row={'learner_id':a['id'],'enrolment_id':a['enrolment_id']}
                for field in ('standard_version','achieved','total','eligible_rows','accepted_seconds',
                    'explicit_weight_sum','null_weight_rows','completed_hours','progress_hash',
                    'ledger_nonpin_hash','ineligible_ledger_hash'):
                    row['before_'+field]=a[field]
                    row['after_'+field]=b[field]
                comparison.append(row)
            save_csv(PACKAGE/'45-learners-before-after.csv',comparison)
            result={**gate,'permanent_execution':'PASS','independent_post_execution':'PASS',
                'idempotency':'Verified cache repeat and future credit resolution; no remaining eligible v1.1 mappings',
                'concurrent_feedback_amendment':'PRESERVED','production_access':False}
            (PACKAGE/'final-execution-result.json').write_text(json.dumps(result,indent=2)+'\n')
            # Perform the separate 109-row and Christopher checks before the
            # write barrier is released, not after exposing the result to writers.
            import ksb45_final_evidence
            ksb45_final_evidence.main()
            require(digest(c)==code,'Source or plan changed before releasing the window')
            barrier.close()
            barrier=None
            print('Independent verification complete; controlled window released',flush=True)
        except BaseException as error:
            result={'status':'VERIFICATION_FAILED_REVERSAL_REQUIRED' if committed else 'BLOCKED_NO_COMMIT',
                'permanent_execution':'REVERSAL_REQUIRED' if committed else 'NOT_COMMITTED',
                'error_type':type(error).__name__,
                'error':str(error) if isinstance(error,RuntimeError) else 'See retained execution log',
                'production_writes':False}
            for path in (PACKAGE/'final-execution-result.json',ROOT/'backend/reports/historical-ksb-final-execution-status.json'):
                path.write_text(json.dumps(result,indent=2)+'\n')
            if barrier is not None:
                try:
                    barrier.close()
                except BaseException:
                    print('Barrier release error; guarded complete reversal remains required',flush=True)
                barrier=None
            if committed:
                c.compensate(before,after,created,backups)
                state='REVERSED_AFTER_FAILED_VERIFICATION'
            else:
                state='BLOCKED_NO_COMMIT'
            result.update(status=state,permanent_execution='REVERSED' if committed else 'NOT_COMMITTED')
            (PACKAGE/'final-execution-result.json').write_text(json.dumps(result,indent=2)+'\n')
            (ROOT/'backend/reports/historical-ksb-final-execution-status.json').write_text(json.dumps(result,indent=2)+'\n')
            raise


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    mode=parser.add_mutually_exclusive_group()
    mode.add_argument('--execute',action='store_true')
    mode.add_argument('--baseline-only',action='store_true',help='Read-only baseline capture; cannot run a correction')
    args=parser.parse_args()
    run(args.execute,args.baseline_only)
