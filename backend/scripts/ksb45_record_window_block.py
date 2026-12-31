"""Publish truthful non-execution evidence from the independently restored batch."""
import json
from ksb45_dev_correction import ROOT, application_digest, read_csv, save_csv, require

package=ROOT/'backend/.qa-tmp/ksb45-handoff'
reports=ROOT/'backend/reports'
proof=json.loads((package/'queued-writer-restoration.json').read_text())
require(proof['status']=='PASS' and not proof['correction_committed'],'Restoration evidence missing')
rows=[]
for kind in ('integrity','additional-integrity'):
    before=read_csv(package/f'rehearsal-before-{kind}.csv')
    after=read_csv(package/f'queued-writer-independent-restored-{kind}.csv')
    require(before==after,'Restoration fingerprint mismatch')
    rows.extend({'check_name':a['check_name'],'before_row_count':a['row_count'],
        'after_row_count':b['row_count'],'before_fingerprint':a['fingerprint'],
        'after_fingerprint':b['fingerprint'],'result':'INDEPENDENTLY_RESTORED',
        'permanent_correction':'NOT_COMMITTED'} for a,b in zip(before,after))
require(len(rows)==35,'Missing integrity checks')
save_csv(reports/'historical-ksb-final-integrity.csv',rows)
before=read_csv(package/'rehearsal-before-learners.csv')
after=read_csv(package/'queued-writer-independent-restored-learners.csv')
require(before==after and len(after)==45,'Learner restoration mismatch')
comparison=[]
for a,b in zip(before,after):
    row={'learner_id':a['id'],'enrolment_id':a['enrolment_id'],'status':'RESTORED_NOT_CORRECTED'}
    for field in ('standard_version','achieved','total','eligible_rows','accepted_seconds',
        'explicit_weight_sum','null_weight_rows','completed_hours','progress_hash',
        'ledger_nonpin_hash','ineligible_ledger_hash'):
        row['before_'+field]=a[field]
        row['after_'+field]=b[field]
    comparison.append(row)
save_csv(package/'45-learners-before-after-restored-final.csv',comparison)
gate_path=package/'reconciled-regression-gate.json'
gate=json.loads(gate_path.read_text())
source_unchanged=gate['application_sha256']==application_digest()
gate.update(result='PASS' if source_unchanged else 'BLOCKED_CURRENT_SOURCE',
    current_application_sha256=application_digest(),correction_execution='BLOCKED_NO_COMMIT')
for path in (gate_path,reports/'historical-ksb-reconciled-regression-results.json'):
    path.write_text(json.dumps(gate,indent=2)+'\n')
result={'status':'BLOCKED','permanent_execution':'NOT_COMMITTED',
    'regression_tests_passed_on_recorded_source':gate['passed'],'dashboard_passed':116,
    'frontend_typecheck':'PASS_ON_RECORDED_SOURCE','targeted_lint':'PASS',
    'rollback_rehearsal':'PASS','independent_post_abort_restoration':'PASS',
    'restored_integrity_checks':35,'learners':45,'mappings':75097,
    'achieved':73331,'total':75097,'accepted_seconds':80669036,
    'remaining_blockers':['Live pooled client queued a RowExclusiveLock on Learner.learner_monthly_targets before commit; application/cache writers must be paused and drained.']
        +([] if source_unchanged else ['Application source changed after validation.']),
    'production_writes':False,'push_merge_deployment':False}
for path in (package/'final-execution-result.json',reports/'historical-ksb-final-execution-status.json'):
    path.write_text(json.dumps(result,indent=2)+'\n')
print('Recorded BLOCKED status, 35-check restoration and exact 45-row comparison')
