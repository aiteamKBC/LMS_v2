"""Record a reversed correction and a later blocked preflight without claiming PASS."""
import json
from pathlib import Path

from ksb45_dev_correction import Correction, read_csv, save_csv, require

ROOT=Path(__file__).resolve().parents[2]
PACKAGE=ROOT/'backend/.qa-tmp/ksb45-handoff'
REPORTS=ROOT/'backend/reports'


def main():
    c=Correction(PACKAGE)
    before=read_csv(PACKAGE/'fresh-reconciled-v2-learners.csv')
    attempted=read_csv(PACKAGE/'postcommit-ordering-reversal/execution-independent-after-learners.csv')
    restored=read_csv(PACKAGE/'latest-blocked-preflight-learners.csv')
    require(restored==c.original,'Target learners changed after compensation')
    require(len(before)==len(attempted)==len(restored)==45,'Incomplete learner evidence')
    rows=[]
    fields=('standard_version','achieved','total','eligible_rows','accepted_seconds',
            'explicit_weight_sum','null_weight_rows','completed_hours','progress_hash',
            'ledger_nonpin_hash','ineligible_ledger_hash')
    for a,b,d in zip(before,attempted,restored):
        require(a['id']==b['id']==d['id'] and a['enrolment_id']==b['enrolment_id']==d['enrolment_id'],
                'Learner identity mismatch')
        row={'learner_id':a['id'],'enrolment_id':a['enrolment_id'],'execution_status':'REVERSED'}
        for field in fields:
            if field!='standard_version':
                require(a[field]==b[field]==d[field],'Learner business value changed')
            row['before_'+field]=a[field]
            row['attempted_'+field]=b[field]
            row['restored_'+field]=d[field]
        require((a['standard_version'],b['standard_version'],d['standard_version'])==('1.1','1.0','1.1'),
                'Unexpected pin history')
        rows.append(row)
    save_csv(PACKAGE/'45-learners-before-attempt-restored.csv',rows)
    source=json.loads((PACKAGE/'latest-blocked-preflight-records.private.json').read_text())
    actual={(r['row']['learner_id'],r['row']['report_month']):r['row'] for r in source['months']}
    selected=read_csv(PACKAGE/'109-cache-row-investigation.private.csv')
    plan=c.prepared_caches()
    planned={(r['learner_id'],r['report_month']):r for r in plan['rows']}
    comparison=[]
    for old in selected:
        key=(int(old['learner_id']),old['report_month'])
        current=actual[key]
        target=planned[key]
        require(current['actual_seconds_total']==int(old['seconds_before'])==target['seconds'],
                'Restored monthly seconds changed')
        summary=current['actual_summary']
        comparison.append({**old,'target_id':current['id'],'seconds_restored':current['actual_seconds_total'],
            'standard_restored':summary['totals']['standard']['accepted_hours'],
            'journal_restored':summary['totals']['journal']['accepted_hours'],
            'cache_version_restored':summary['version'],'complete_restored':summary['complete'],
            'latest_attempt_cache_version':target['summary']['version'],
            'latest_attempt_complete':target['summary']['complete'],
            'latest_attempt_standard':target['summary']['totals']['standard']['accepted_hours'],
            'latest_attempt_journal':target['summary']['totals']['journal']['accepted_hours'],
            'standard_current_canonical':target['summary']['totals']['standard']['accepted_hours'],
            'journal_current_canonical':target['summary']['totals']['journal']['accepted_hours'],
            'execution_status':'REVERSED'})
    require(len(comparison)==109,'Incomplete cache evidence')
    save_csv(PACKAGE/'109-cache-rows-before-attempt-restored.csv',comparison)
    evidence=[]
    for suffix in ('integrity','additional-integrity'):
        baseline=read_csv(PACKAGE/f'fresh-compensated-{suffix}.csv')
        now=read_csv(PACKAGE/f'latest-blocked-preflight-{suffix}.csv')
        for a,b in zip(baseline,now):
            require(a['check_name']==b['check_name'],'Integrity group mismatch')
            evidence.append({'check_name':a['check_name'],'restored_row_count':a['row_count'],
                'restored_fingerprint':a['fingerprint'],'latest_row_count':b['row_count'],
                'latest_fingerprint':b['fingerprint'],'result':'MATCH' if a==b else 'BLOCKED_UNEXPLAINED_DRIFT'})
    require(len(evidence)==35 and [r['check_name'] for r in evidence if r['result']!='MATCH']==['other_chart_revisions'],
            'Unexpected latest integrity state')
    save_csv(REPORTS/'historical-ksb-final-integrity.csv',evidence)
    gate=json.loads((PACKAGE/'reconciled-regression-gate.json').read_text())
    status={'status':'BLOCKED_CORRECTION_REVERSED','permanent_execution':'REVERSED',
        'independent_post_execution':'FAILED_POSITIONAL_CACHE_COMPARISON_SUBSEQUENTLY_FIXED',
        'complete_compensation':'PASS','independent_compensation':'PASS',
        'latest_rehearsal':'STOPPED_BEFORE_CORRECTION_WRITES',
        'learners_unchanged':45,'mappings_restored':75097,'achieved':73331,'total':75097,
        'accepted_seconds':80669036,'regression_passed':gate['passed'],
        'integrity_fingerprints_restored_at_compensation':35,'latest_matching_fingerprints':34,
        'latest_integrity_fingerprints':35,'drift_groups':['other_chart_revisions'],
        'canonical_cache_rows_verified_by_identity':1076,'detailed_cache_comparison_rows':109,
        'remaining_blockers':['One subsequent non-target chart revision increment has no verified source',
            'Fresh full rehearsal and final committed independent verification are not complete after the verifier fix'],
        'production_writes':False,'schema_changes':False,'push_merge_deployment':False}
    (REPORTS/'historical-ksb-final-execution-status.json').write_text(json.dumps(status,indent=2)+'\n')
    (PACKAGE/'final-execution-result.json').write_text(json.dumps(status,indent=2)+'\n')
    (PACKAGE/'fresh-rehearsal-result.json').write_text(json.dumps({
        'rehearsal':'BLOCKED_BEFORE_CORRECTION_WRITES','independent_rollback':'NOT_REQUIRED_NO_WRITES',
        'reason':'Additional integrity baseline drift: other_chart_revisions',
        'code_and_cache_plan_sha256':c.gate_digest()},indent=2)+'\n')
    print(json.dumps(status))


if __name__=='__main__':
    main()
