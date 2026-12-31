"""Preserve the last authorized absence restoration before the KSB window."""
import hashlib
import json
import os
from pathlib import Path
import sys

from ksb45_dev_correction import Correction,connect,normalized,require,save_csv

ROOT=Path(__file__).resolve().parents[2]
PACKAGE=ROOT/'backend/.qa-tmp/ksb45-handoff'


def main():
    c=Correction(PACKAGE)
    previous=json.loads((PACKAGE/'reconciled-baseline.json').read_text())
    require(previous['reconciliation']=='VERIFIED_CONCURRENT_PLANNED_HOURS_UPDATE','Baseline already finalized')
    folder=Path(os.environ['LOCALAPPDATA'])/'LMSPrivateBackups/shared-attendance-20261231T093408181364Z'
    plan=json.loads((folder/'restoration-preimages.private.json').read_text())
    receipt=json.loads((folder/'committed.json').read_text())
    require(receipt['phase']=='committed' and receipt['protected_history_unchanged'] and receipt['other_occurrences_unchanged'],
            'Concurrent restoration receipt incomplete')
    owners={r[1]['id'] for r in plan['owner_mapping'].values()}
    require(len(owners)==35 and not owners.intersection(c.ids),'Concurrent restoration overlaps approved scope')
    tables=list(plan['expected'])
    attendance=plan['expected']['curriculum.live_session_learner_attendance']
    require(len(attendance)==35 and all(r['attendance_status']=='absent' and r['attended_seconds']==0 for r in attendance),
            'Concurrent restoration contains unexpected attendance credit')
    occurrence=plan['expected']['curriculum.live_session_occurrences'][0]['id']
    sys.path.insert(0,str(ROOT/'backend/scripts/development'))
    from restore_lecture_occurrence_from_production import verify
    original=json.loads((PACKAGE/'fresh-reconciled-records.private.json').read_text())
    old_chart={r['row']['learner_id']:r['row'] for r in original['all_chart']}
    with connect() as db:
        db.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ WRITE')
        db.execute("SET LOCAL lock_timeout='10s'")
        db.execute("SET LOCAL statement_timeout='15s'")
        locked=c.lock_window(db)
        verify(db,occurrence,plan['expected'])  # SELECT only; no source connection.
        current=c.snapshot(db)
        require(normalized(current[0])==c.original,'Target learner drift')
        changes={a['check_name'] for a,b in zip(c.original_integrity+c.original_extra,
                 normalized(current[1])+normalized(current[2])) if a!=b}
        require(changes=={'other_months','other_chart_revisions'},'Unexplained concurrent change')
        chart=db.execute('SELECT * FROM "Coach".chart_input_revision ORDER BY learner_id').fetchall()
        changed={r['learner_id']:r['revision']-old_chart[r['learner_id']]['revision'] for r in chart if r!=old_chart[r['learner_id']]}
        require(set(changed)==owners,'Unexplained chart owner')
        refreshed=db.execute('''SELECT id,learner_id,report_month,actual_seconds_total,actual_updated_at,actual_summary
            FROM "Learner".learner_monthly_targets WHERE actual_updated_at>'2026-12-31 09:34:00+00'
            ORDER BY learner_id,report_month''').fetchall()
        require(len(refreshed)==13 and len({r['learner_id'] for r in refreshed})==1
                and all(r['learner_id'] in owners for r in refreshed),'Unexpected background cache refresh')
        refreshed_owner=refreshed[0]['learner_id']
        # One register event per owner. For the owner with populated caches,
        # one invalidation UPDATE plus thirteen row refresh UPDATEs also fire
        # the existing monthly-target chart trigger.
        require(all(delta==(15 if owner==refreshed_owner else 1) for owner,delta in changed.items()),
                'Unexpected chart transition')
        c.check_readers(db,current[0])
        c.write_evidence('fresh-reconciled-v2',current)
        backups=c.backups(db)
        backups['profiles']=db.execute('SELECT to_jsonb(l) row FROM "Learner".learners l ORDER BY id').fetchall()
        backups['all_chart']=chart
        backups['all_months']=db.execute('SELECT to_jsonb(t) row FROM "Learner".learner_monthly_targets t ORDER BY id').fetchall()
        (PACKAGE/'fresh-reconciled-v2-records.private.json').write_text(json.dumps(backups,default=str))
        (PACKAGE/'preserved-concurrent-cache-refreshes.private.json').write_text(json.dumps(refreshed,default=str))
        save_csv(PACKAGE/'preserved-concurrent-chart-changes.private.csv',[
            {'learner_id':owner,'before_revision':old_chart[owner]['revision'],
             'after_revision':old_chart[owner]['revision']+delta,'delta':delta} for owner,delta in changed.items()])
        updated={**previous,'reconciliation':'VERIFIED_CONCURRENT_DEV_UPDATES','baseline_prefix':'fresh-reconciled-v2',
            'last_concurrent_restoration':{'owners':35,'approved_scope_overlap':0,'saved_absences':35,
                'attended_seconds':0,'refreshed_unsigned_caches':13,'source_receipt':str(folder/'committed.json'),
                'preimages_sha256':hashlib.sha256((folder/'restoration-preimages.private.json').read_bytes()).hexdigest()},
            'baseline_at':db.execute('SELECT current_timestamp at').fetchone()['at'],'locked_source_tables':len(locked)}
        names=['fresh-reconciled-v2-learners.csv','fresh-reconciled-v2-integrity.csv',
            'fresh-reconciled-v2-additional-integrity.csv','fresh-reconciled-v2-records.private.json',
            'preserved-concurrent-cache-refreshes.private.json','preserved-concurrent-chart-changes.private.csv',
            'concurrent-write-receipt.private.json']
        updated['files']={name:hashlib.sha256((PACKAGE/name).read_bytes()).hexdigest() for name in names}
        db.rollback()
    (PACKAGE/'reconciled-baseline-v1.json').write_text(json.dumps(previous,indent=2))
    (PACKAGE/'reconciled-baseline.json').write_text(json.dumps(updated,default=str,indent=2))
    print(json.dumps({'final_fresh_baseline':'CAPTURED','checks':35,'approved_learners':45,
        'preserved_concurrent_absence_owners':35,'preserved_concurrent_cache_rows':13,'correction_writes':False}))


if __name__=='__main__':
    main()
