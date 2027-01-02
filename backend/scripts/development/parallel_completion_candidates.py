"""Execute the exact saved-credit query before/after across shared owners.

This checks candidate coverage, not complete Home/UI parity. Requested scope is
all visible live components; per-learner catalogue replays check actual plans.
"""
import ast
from datetime import datetime,timezone
import json
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock,patch

ROOT=Path(__file__).resolve().parents[3]
OUT=ROOT/'backend/.qa-tmp/parallel-completion-20270102'
sys.path.insert(0,str(ROOT/'docs/audits'))
from home_runtime_parity import bootstrap


def main():
    db,gateway,_,_=bootstrap('development',None,neon_only=True,include_peer=False)
    from learner_api import live_session_progress as live
    snapshots=[json.loads((OUT/f'{e}-evidence.private.json').read_text()) for e in ('development','production')]
    shared={r['uuid'] for r in snapshots[0]['owners']} & {r['uuid'] for r in snapshots[1]['owners']}
    owners={r['id']:r for r in snapshots[0]['owners'] if r['uuid'] in shared}
    components=db.execute("SELECT c.id,c.module_catalogue_id,c.title,w.week_number FROM curriculum.components c JOIN curriculum.weeks w ON w.id=c.week_id WHERE lower(replace(c.type,'-','_'))='live_session'").fetchall()
    source=subprocess.check_output(['git','show','HEAD:backend/learner_api/live_session_progress.py'],cwd=ROOT).decode('utf-8-sig')
    body=[n for n in ast.parse(source).body if isinstance(n,ast.FunctionDef) and n.name=='read_catalogue_live_credits']
    namespace=dict(live.__dict__)
    exec(compile(ast.Module(body=body,type_ignores=[]),'<baseline>','exec'),namespace)
    def query(fn):
        cursor=MagicMock();cursor.fetchall.return_value=[]
        connection=MagicMock();connection.cursor.return_value.__enter__.return_value=cursor
        # Baseline function globals are separate, but share imported dependencies.
        with patch.dict(fn.__globals__,connections={'enrolment':connection},read_manual_live_credits=lambda *a:({},[])):
            fn(SimpleNamespace(id=1,_case_file_profile=SimpleNamespace(pk=1,enrolment_id=1)),
               [dict(componentId='C',moduleId='M',type='live_session')])
        sql=cursor.execute.call_args.args[0]
        sql=sql.replace('SELECT DISTINCT c.id AS component_id','SELECT DISTINCT r.learner_profile_id,c.id AS component_id')
        sql=sql.replace('AND r.learner_profile_id=%s','AND r.learner_profile_id=ANY(%s)')
        sql=sql.replace('SELECT component_id,module_id','SELECT learner_profile_id,component_id,module_id')
        sql=sql.replace('GROUP BY component_id,module_id','GROUP BY learner_profile_id,component_id,module_id')
        sql=sql.replace('SELECT candidate.component_id','SELECT candidate.learner_profile_id,candidate.component_id')
        sql=sql.replace('ON unique_candidate.component_id=candidate.component_id',
            'ON unique_candidate.learner_profile_id=candidate.learner_profile_id AND unique_candidate.component_id=candidate.component_id')
        params=[sorted({c['id'] for c in components}),sorted({c['module_catalogue_id'] for c in components}),sorted(owners)]
        return db.execute(sql,params).fetchall()
    before=query(namespace['read_catalogue_live_credits'])
    after=query(live.read_catalogue_live_credits)
    rollback=query(namespace['read_catalogue_live_credits'])
    key=lambda r:(r['learner_profile_id'],r['component_id'],r['module_id'])
    prior={key(r) for r in before};added=[r for r in after if key(r) not in prior]
    by_id={c['id']:c for c in components}
    for row in added:
        row.update(enrolment_id=owners[row['learner_profile_id']]['enrolment_id'],
                   name=owners[row['learner_profile_id']]['full_name'],week=by_id[row['component_id']]['week_number'])
    result=dict(captured_at=datetime.now(timezone.utc).isoformat(),shared_owners=len(owners),
        before_count=len(before),after_count=len(after),added=added,
        removed_count=len(prior-{key(r) for r in after}),rollback_equal=before==rollback,
        scope='saved-register candidates across all visible live components; not UI completion counts')
    (OUT/'population-candidates.private.json').write_text(json.dumps(result,default=str,indent=2))
    print(json.dumps({k:v for k,v in result.items() if k!='added'}|dict(added_count=len(added),affected_learners=len({r['enrolment_id'] for r in added}))))
    db.close()


if __name__=='__main__':main()
