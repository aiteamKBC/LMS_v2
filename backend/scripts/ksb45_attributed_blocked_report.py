"""Publish an attributed baseline without misreporting a blocked correction."""
import json
from pathlib import Path

from ksb45_dev_correction import ROOT, read_csv, save_csv, require

PACKAGE=ROOT/'backend/.qa-tmp/ksb45-handoff'
REPORTS=ROOT/'backend/reports'


def main():
    before=read_csv(PACKAGE/'fresh-compensated-learners.csv')
    after=read_csv(PACKAGE/'fresh-chart-attributed-learners.csv')
    require(before==after and len(after)==45,'Target learner baseline changed')
    rows=[]
    for a,b in zip(before,after):
        row={'learner_id':a['id'],'enrolment_id':a['enrolment_id'],'correction_execution':'NOT_RUN'}
        for field in ('standard_version','achieved','total','eligible_rows','accepted_seconds',
                'explicit_weight_sum','null_weight_rows','completed_hours','progress_hash',
                'ledger_nonpin_hash','ineligible_ledger_hash'):
            row['before_'+field]=a[field]
            row['after_'+field]=b[field]
        rows.append(row)
    save_csv(PACKAGE/'45-learners-attributed-baseline-before-after.csv',rows)
    checks=[]
    for suffix in ('integrity','additional-integrity'):
        prior=read_csv(PACKAGE/f'fresh-compensated-{suffix}.csv')
        fresh=read_csv(PACKAGE/f'fresh-chart-attributed-{suffix}.csv')
        require(len(prior)==len(fresh),'Incomplete integrity evidence')
        for a,b in zip(prior,fresh):
            require(a['check_name']==b['check_name'],'Integrity group mismatch')
            require(a==b or a['check_name']=='other_chart_revisions','Unattributed difference')
            checks.append({'check_name':a['check_name'],'prior_row_count':a['row_count'],
                'fresh_row_count':b['row_count'],'prior_fingerprint':a['fingerprint'],
                'fresh_fingerprint':b['fingerprint'],'baseline_verification':
                'UNCHANGED' if a==b else 'VERIFIED_STAFF_FEEDBACK_AMENDMENT',
                'post_execution_verification':'NOT_RUN'})
    require(len(checks)==35,'Missing integrity groups')
    save_csv(REPORTS/'historical-ksb-final-integrity.csv',checks)
    totals=tuple(sum(int(row[field]) for row in after) for field in ('achieved','total','accepted_seconds'))
    require(totals==(73331,75097,80669036),'Conservation mismatch')
    tests=json.loads((REPORTS/'historical-ksb-dashboard-current-tests.json').read_text())
    require(not tests['success'] and tests['numPassedTests']==106 and tests['numFailedTests']==10,
            'Dashboard result changed; report needs review')
    result={'status':'BLOCKED','chart_revision_attribution':'RECORDED_STAFF_FEEDBACK_AMENDMENT',
        'revision_before':30983,'revision_after':30984,'fresh_baseline_checks_verified':35,
        'fresh_baseline_unchanged_groups':34,'fresh_baseline_attributed_groups':1,
        'target_learners_unchanged':45,'achieved':73331,'total':75097,'accepted_seconds':80669036,
        'previous_correction':'FULLY_REVERSED','current_rehearsal':'NOT_RUN_REGRESSION_BLOCKED',
        'permanent_execution':'NOT_RUN','independent_post_execution':'NOT_RUN',
        'prior_passing_checks':956,'current_dashboard_passed':106,'current_dashboard_failed':10,
        'current_dashboard_skipped':tests['numPendingTests'],'frontend_typecheck':'NOT_RUN_AFTER_TEST_FAILURE',
        'remaining_blockers':['Resolve the 10 current Dashboard test failures without weakening assertions',
            'Validate current source, then complete the fresh rehearsal and committed independent verification'],
        'correction_writes_this_turn':False,'production_access_this_turn':False,
        'triggers_disabled':False,'active_transactions_interrupted':False,
        'git_commit_push_merge_deployment_by_this_agent':False,'window_released':True}
    for path in (REPORTS/'historical-ksb-final-execution-status.json',PACKAGE/'final-execution-result.json'):
        path.write_text(json.dumps(result,indent=2)+'\n')
    (PACKAGE/'fresh-rehearsal-result.json').write_text(json.dumps({
        'rehearsal':'BLOCKED_CURRENT_SOURCE_REGRESSION','independent_rollback':'NOT_RUN',
        'reason':'Current Dashboard tests: 106 passed, 10 failed; no correction writes'},indent=2)+'\n')
    for path in (PACKAGE/'reconciled-regression-gate.json',REPORTS/'historical-ksb-reconciled-regression-results.json'):
        gate=json.loads(path.read_text())
        gate.update(result='BLOCKED_CURRENT_SOURCE',correction_execution='BLOCKED_NO_CORRECTION_WRITES',
            current_dashboard={'passed':106,'failed':10,'skipped':tests['numPendingTests'],
                'report':'backend/reports/historical-ksb-dashboard-current-tests.json'})
        path.write_text(json.dumps(gate,indent=2)+'\n')
    print(json.dumps(result))


if __name__=='__main__':
    main()
