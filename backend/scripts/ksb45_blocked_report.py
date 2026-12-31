"""Read-only final evidence for the stopped exact-scope correction."""
import json
from pathlib import Path

from ksb45_dev_correction import Correction, connect, normalized, read_csv, save_csv, require

ROOT=Path(__file__).resolve().parents[2]
PRIVATE=ROOT/'backend/.qa-tmp/ksb45-handoff'
REPORTS=ROOT/'backend/reports'


def main():
    correction=Correction(PRIVATE)
    with connect() as db:
        db.execute("SET LOCAL statement_timeout='15s'")
        current=correction.snapshot(db)
        correction.write_evidence('final-blocked-current',current)
        require(normalized(current[0])==correction.original,'Approved learner baseline changed')
        correction.check_readers(db,current[0])
        caches=db.execute('''SELECT id,learner_id,report_month,actual_seconds_total,actual_summary
            FROM "Learner".learner_monthly_targets WHERE learner_id=ANY(%s)''',[correction.ids]).fetchall()
    old=correction.original_integrity+read_csv(PRIVATE/'final-independent-restored-additional-integrity.csv')
    new=normalized(current[1])+normalized(current[2])
    integrity=[{'check_name':a['check_name'],'before_row_count':a['row_count'],
        'current_row_count':b['row_count'],'before_fingerprint':a['fingerprint'],
        'current_fingerprint':b['fingerprint'],'result':'MATCH' if a==b else 'DRIFT_BLOCKED'}
        for a,b in zip(old,new)]
    save_csv(REPORTS/'historical-ksb-final-integrity.csv',integrity)
    comparison=[]
    for a,b in zip(correction.original,normalized(current[0])):
        row={'learner_id':a['id'],'enrolment_id':a['enrolment_id'],'execution_status':'NOT_EXECUTED'}
        for key in ('standard_version','achieved','total','eligible_rows','accepted_seconds',
                    'explicit_weight_sum','null_weight_rows','completed_hours','progress_hash',
                    'ledger_nonpin_hash','ineligible_ledger_hash'):
            row['before_'+key]=a[key]
            row['current_'+key]=b[key]
        comparison.append(row)
    save_csv(PRIVATE/'45-learners-before-current-blocked.csv',comparison)
    plan=correction.prepared_caches()
    planned={(r['learner_id'],r['report_month']):r for r in plan['rows']}
    stored={(r['learner_id'],r['report_month']):r for r in caches}
    rows=[]
    for previous in read_csv(PRIVATE/'109-cache-row-investigation.private.csv'):
        key=(int(previous['learner_id']),previous['report_month'])
        proposal=planned[key]; now=stored[key]
        require(int(previous['seconds_before'])==now['actual_seconds_total']==proposal['seconds'],
                'Monthly accepted seconds changed')
        row={**previous,'target_id':now['id'],'seconds_restored_current':now['actual_seconds_total'],
            'seconds_proposed':proposal['seconds'],'current_cache_version':now['actual_summary']['version'],
            'proposed_cache_version':proposal['summary']['version'],
            'proposed_complete':proposal['summary']['complete'],'correction_applied':False}
        for view in ('standard','journal'):
            actual=now['actual_summary']['totals'][view]['accepted_hours']
            projected=proposal['summary']['totals'][view]['accepted_hours']
            require(abs(float(previous[view+'_before'])-actual)<0.000001,'Restored cache changed')
            require(abs(float(previous[view+'_attempt'])-projected)<0.000001,'Attempt differs from current canonical projection')
            row[view+'_restored_current']=actual
            row[view+'_canonical_before_correction']=projected
            row[view+'_proposed_cache']=projected
        rows.append(row)
    require(len(rows)==109 and len({r['learner_id'] for r in rows})==4,'Cache comparison scope changed')
    save_csv(PRIVATE/'109-cache-rows-baseline-attempt-restored-proposed.csv',rows)
    status={'status':'BLOCKED_BEFORE_WRITES','permanent_execution':'NOT_RUN',
        'fresh_rehearsal':'STOPPED_AT_READ_ONLY_PREFLIGHT','rollback':'NOT_REQUIRED_NO_WRITES',
        'learners':45,'achieved':73331,'total':75097,'accepted_seconds':80669036,
        'integrity_matches':sum(r['result']=='MATCH' for r in integrity),'integrity_total':35,
        'drift_groups':[r['check_name'] for r in integrity if r['result']!='MATCH'],
        'canonical_hours_verified_learners':len(plan['hours']),'proposed_eligible_cache_rows':len(plan['rows']),
        'detailed_cache_comparison_rows':109,'production_access':False,
        'new_shared_database_writes':False,'schema_changes':False,
        'remaining_blockers':['Unexplained non-target profile/chart drift against the restored baseline',
            'Fresh rollback rehearsal, execution and independent post-execution verification not completed']}
    (REPORTS/'historical-ksb-final-execution-status.json').write_text(json.dumps(status,indent=2)+'\n')
    (PRIVATE/'final-execution-result.json').write_text(json.dumps(status,indent=2)+'\n')
    print(json.dumps(status))


if __name__=='__main__':
    main()
