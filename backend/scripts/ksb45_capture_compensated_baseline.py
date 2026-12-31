"""Capture a fresh baseline only after proving a complete guarded reversal."""
import hashlib
import json
from pathlib import Path

from ksb45_dev_correction import Correction, connect, normalized, read_csv, require

PACKAGE=Path(__file__).resolve().parents[1]/'.qa-tmp/ksb45-handoff'


def main():
    require(not (PACKAGE/'compensated-baseline.json').exists(),'Compensated baseline already captured')
    c=Correction(PACKAGE)
    prior=json.loads((PACKAGE/'fresh-reconciled-v2-records.private.json').read_text())
    profiles={r['row']['id']:r['row'] for r in prior['profiles'] if r['row']['id'] in c.ids}
    require(len(profiles)==45,'Incomplete original profile preimages')
    with connect() as db:
        db.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ WRITE')
        db.execute("SET LOCAL lock_timeout='10s'")
        db.execute("SET LOCAL statement_timeout='15s'")
        c.lock_window(db)
        current=c.snapshot(db)
        c.write_evidence('compensated-baseline-candidate',current)
        candidate=db.execute('SELECT to_jsonb(t) row FROM "Learner".learner_monthly_targets t ORDER BY id').fetchall()
        (PACKAGE/'compensated-baseline-candidate-months.private.json').write_text(json.dumps(candidate))
        for suffix,rows in zip(('learners','integrity','additional-integrity'),current):
            require(normalized(rows)==read_csv(PACKAGE/f'compensation-{suffix}.csv'),
                    'State changed since independently verified compensation')
        require(normalized(current[1])==c.original_integrity and normalized(current[2])==c.original_extra,
                'Not all 35 fingerprints restored')
        for old,new in zip(c.original,normalized(current[0])):
            require({k:v for k,v in old.items() if k!='learner_full_hash'}==
                    {k:v for k,v in new.items() if k!='learner_full_hash'},'Learner business baseline changed')
        actual=db.execute('SELECT to_jsonb(l) row FROM "Learner".learners l WHERE id=ANY(%s) ORDER BY id',[c.ids]).fetchall()
        require(len(actual)==45,'Incomplete current profile preimages')
        for entry in actual:
            row=entry['row']
            require({k:v for k,v in row.items() if k!='updated_at'}==
                    {k:v for k,v in profiles[row['id']].items() if k!='updated_at'},
                    'Compensation changed a profile field other than the normal update timestamp')
        c.check_readers(db,current[0])
        c.write_evidence('fresh-compensated',current)
        (PACKAGE/'fresh-compensated-profiles.private.json').write_text(json.dumps(actual,indent=2))
        captured=db.execute('SELECT current_timestamp at').fetchone()['at']
        db.rollback()
    names=[f'fresh-compensated-{suffix}.csv' for suffix in ('learners','integrity','additional-integrity')]
    names.append('fresh-compensated-profiles.private.json')
    receipt={'reason':'VERIFIED_COMPLETE_COMPENSATION','captured_at':str(captured),
        'source_baseline_sha256':hashlib.sha256((PACKAGE/'reconciled-baseline.json').read_bytes()).hexdigest(),
        'files':{name:hashlib.sha256((PACKAGE/name).read_bytes()).hexdigest() for name in names},
        'integrity_checks_restored':35,'learner_business_records_restored':45,
        'profile_field_changes':['updated_at'],'data_writes':False}
    (PACKAGE/'compensated-baseline.json').write_text(json.dumps(receipt,indent=2))
    print(json.dumps({k:v for k,v in receipt.items() if k!='files'}))


if __name__=='__main__':
    main()
