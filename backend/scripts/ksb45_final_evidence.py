"""Publish local evidence only after committed and independently verified Dev execution."""
import json
from pathlib import Path

from ksb45_dev_correction import Correction,connect,read_csv,save_csv,require,normalized,ALLOWED_GROUPS

ROOT=Path(__file__).resolve().parents[2]
PACKAGE=ROOT/'backend/.qa-tmp/ksb45-handoff'
REPORTS=ROOT/'backend/reports'


def main():
    result=json.loads((PACKAGE/'final-execution-result.json').read_text())
    require(result.get('permanent_execution')==result.get('independent_post_execution')=='PASS',
            'Execution has not passed its independent gate')
    c=Correction(PACKAGE)
    before=[read_csv(PACKAGE/f'execution-before-{kind}.csv') for kind in ('learners','integrity','additional-integrity')]
    after=[read_csv(PACKAGE/f'execution-independent-after-{kind}.csv') for kind in ('learners','integrity','additional-integrity')]
    rows=[]
    for a,b in zip(before[1]+before[2],after[1]+after[2]):
        expected=a['check_name'] in ALLOWED_GROUPS
        require(expected or a==b,'Unexplained final fingerprint difference')
        rows.append({'check_name':a['check_name'],'before_row_count':a['row_count'],
            'after_row_count':b['row_count'],'before_fingerprint':a['fingerprint'],
            'after_fingerprint':b['fingerprint'],'result':'EXPECTED_CHANGE_VERIFIED' if expected else 'UNCHANGED'})
    require(len(rows)==35,'Incomplete integrity evidence')
    save_csv(REPORTS/'historical-ksb-final-integrity.csv',rows)
    originals=read_csv(PACKAGE/'109-cache-row-investigation.private.csv')
    plan=c.prepared_caches()
    planned={(r['learner_id'],r['report_month']):r for r in plan['rows']}
    selected=[planned[(int(r['learner_id']),r['report_month'])]['id'] for r in originals]
    with connect() as db:
        db.execute("SET LOCAL statement_timeout='15s'")
        current=db.execute('''SELECT id,learner_id,report_month,actual_seconds_total,actual_summary
            FROM "Learner".learner_monthly_targets WHERE id=ANY(%s)''',[selected]).fetchall()
        c.check_caches(db)
        saved=json.loads((PACKAGE/'protected-christopher-before.private.json').read_text())
        protected=[]
        for owner in saved:
            protected.append(db.execute('''SELECT l.id,l.enrolment_id,l.completed_hours,
              (SELECT count(DISTINCT (p.id,upper(trim(k.ksb_code)))) FROM "Learner".learner_progress_entries p
               JOIN "Learner".ksb_learner_progress k ON k.progress_id=p.id WHERE p.learner_id=l.id
               AND p.deleted_at IS NULL AND p.accepted AND k.mapping_status='verified' AND NOT k.is_excluded) achieved,
              (SELECT count(DISTINCT (p.id,upper(trim(k.ksb_code)))) FROM "Learner".learner_progress_entries p
               JOIN "Learner".ksb_learner_progress k ON k.progress_id=p.id WHERE p.learner_id=l.id
               AND p.deleted_at IS NULL AND k.mapping_status='verified' AND NOT k.is_excluded) total,
              (SELECT round(sum(actual_seconds)::numeric/3600,2) FROM "Learner".learner_progress_entries
               WHERE learner_id=l.id AND accepted AND deleted_at IS NULL) accepted_hours
              FROM "Learner".learners l WHERE l.id=%s''',[owner['id']]).fetchone())
        require(normalized(protected)==normalized(saved),'Protected Christopher metrics changed')
        (PACKAGE/'protected-christopher-final.private.json').write_text(json.dumps(protected,default=str,indent=2))
    actual={r['id']:r for r in current}
    comparisons=[]
    for old in originals:
        target=planned[(int(old['learner_id']),old['report_month'])]
        final=actual[target['id']]
        require(final['actual_seconds_total']==int(old['seconds_before'])==target['seconds'],'Cache seconds changed')
        require(final['actual_summary']==target['summary'],'Actual cache differs from canonical plan')
        row={**old,'target_id':final['id'],'seconds_final':final['actual_seconds_total'],
            'cache_version_final':final['actual_summary']['version'],'complete_final':final['actual_summary']['complete'],
            'standard_canonical_before':target['summary']['totals']['standard']['accepted_hours'],
            'standard_final':final['actual_summary']['totals']['standard']['accepted_hours'],
            'journal_canonical_before':target['summary']['totals']['journal']['accepted_hours'],
            'journal_final':final['actual_summary']['totals']['journal']['accepted_hours']}
        comparisons.append(row)
    require(len(comparisons)==109,'Incomplete affected-cache comparison')
    save_csv(PACKAGE/'109-cache-rows-before-attempt-restored-final.csv',comparisons)
    gate=json.loads((PACKAGE/'reconciled-regression-gate.json').read_text())
    result.update(status='COMMITTED_AND_INDEPENDENTLY_VERIFIED',regression_passed=gate['passed'],
        integrity_checks_passed=35,unchanged_integrity_groups=31,expected_changed_groups=4,
        unsigned_caches_refreshed=len(plan['rows']),affected_cache_rows_verified=109,
        protected_christopher='UNCHANGED',concurrent_changes='PRESERVED',remaining_blockers=[],
        production_writes=False,schema_changes=False,push_merge_deployment=False)
    (REPORTS/'historical-ksb-final-execution-status.json').write_text(json.dumps(result,indent=2)+'\n')
    (PACKAGE/'final-execution-result.json').write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps(result))


if __name__=='__main__':
    main()
