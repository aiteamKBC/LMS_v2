"""Read-only native module-detail verification of the 26 requested activities."""
from collections import defaultdict
from datetime import datetime,timezone
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace
ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT/'docs/audits'))
from home_runtime_parity import bootstrap
from report_parallel_completion import EXPECTED
OUT=ROOT/'backend/.qa-tmp/parallel-completion-20270102'

def main(shard,shards):
    expected={key:set(value) for key,value in EXPECTED.items()}
    expected[258]={8,12};expected[446].add(4)
    candidates=json.loads((OUT/'population-candidates.private.json').read_text())['added']
    targets=[r for r in candidates if r['enrolment_id'] in expected and r['week'] in expected[r['enrolment_id']]]
    assert len(targets)==26
    db,gateway,attendance_db,_=bootstrap('development',None,include_peer=False)
    from parallel_completion_identity import install
    install(db,'development')
    import psycopg
    from django.db.utils import DatabaseErrorWrapper
    from learner_api import my_learning,canonical_learning,overview_week
    from learner_api.models import EnrolmentUser
    from learner_api.journal_sources import learner_journal_reads
    original=gateway.execute
    def read(sql,params=None):
        try:
            with DatabaseErrorWrapper(SimpleNamespace(Database=psycopg,errors_occurred=False)):
                return original(sql,params)
        except Exception:
            db.execute('ROLLBACK TO SAVEPOINT detail_read')
            raise
    gateway.execute=read
    grouped=defaultdict(list)
    for target in targets:
        if target['enrolment_id']%shards==shard:grouped[target['enrolment_id'],target['module_id']].append(target)
    results=[]
    for (enrolment,module),items in grouped.items():
        db.execute('SAVEPOINT detail_read')
        try:
            owner=canonical_learning.require_profile(enrolment)
            source=EnrolmentUser.all_learners.only(*overview_week.HOME_SOURCE_FIELDS).get(pk=enrolment)
            source._canonical_profile=owner
            kind='apprenticeship' if owner.get('learner_type')=='apprenticeship' else 'commercial'
            with learner_journal_reads():
                response=my_learning.read_module(source,kind,owner,'current:'+module)
                detail=response['detail']
                for item in items:
                    components=[c for c in detail['components'] if c.get('componentId')==item['component_id']]
                    complete=len(components)==1 and my_learning.native_done(components[0],detail)
                    results.append(dict(enrolment_id=enrolment,week=item['week'],activity=item['title'],
                        component_id=item['component_id'],module_id=module,matching_components=len(components),
                        completed=bool(complete),verdict='PASS' if complete else 'FAIL',
                        component_evidence=components,
                        progress_evidence=[p for bucket in ('componentProgress','videoProgress') for p in detail.get(bucket,[])
                                           if p.get('componentId')==item['component_id']] ))
        except Exception as error:
            results.append(dict(enrolment_id=enrolment,module_id=module,verdict='BLOCKED',error=type(error).__name__,message=str(error)[:300]))
        finally:db.execute('RELEASE SAVEPOINT detail_read')
        print(json.dumps(dict(shard=shard,verified=sum(r['verdict']=='PASS' for r in results),failures=sum(r['verdict']!='PASS' for r in results),
                             last_error=results[-1].get('error'),last_message=results[-1].get('message'))),flush=True)
    (OUT/f"module-detail{os.environ.get('PARALLEL_DETAIL_PHASE','')}-{shard}.private.json").write_text(json.dumps(dict(read_only=True,captured_at=datetime.now(timezone.utc).isoformat(),results=results),default=str,indent=2))
    db.close()
    if attendance_db:attendance_db.close()
    return 0 if all(r['verdict']=='PASS' for r in results) else 1

if __name__=='__main__':sys.exit(main(int(sys.argv[1]),int(sys.argv[2])))
