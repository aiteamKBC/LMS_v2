"""Fresh hours-only evidence; SELECT-only snapshots, no hosted deployment."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from datetime import datetime, timezone

ROOT=Path(__file__).resolve().parents[3]
BASE=ROOT/'backend/.qa-tmp/parallel-completion-20270102'
OUT=BASE/'hours-local-final'
sys.path.insert(0,str(ROOT/'.local/db04-e3-b-20261207'))
from inspect_source import connect


def sources():
    paths=list((ROOT/'backend/learner_api').glob('*.py'))+list((ROOT/'backend/.runtime').glob('*.json'))
    return {str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}


def main():
    OUT.mkdir(exist_ok=True)
    if (OUT/'execution.json').exists():raise RuntimeError('Preserve completed capture; choose a new output folder')
    before=sources()
    dbs={};workers=[];handles=[]
    as_of=datetime.now(timezone.utc).isoformat()
    previous={e:json.loads((BASE/(e+'-evidence.private.json')).read_text()) for e in ('development','production')}
    scope={r['uuid'] for r in previous['development']['owners']} & {r['uuid'] for r in previous['production']['owners']}
    assert len(scope)==539
    try:
        for environment in ('development','production'):
            db=connect(environment);dbs[environment]=db
            db.execute("SET LOCAL idle_in_transaction_session_timeout='0'")
            identity=db.execute("SELECT current_database() db,current_setting('neon.branch_id') branch,current_setting('transaction_read_only') ro").fetchone()
            assert identity['ro']=='on'
            snapshot=next(iter(db.execute('SELECT pg_export_snapshot()').fetchone().values()))
            owners=db.execute('SELECT id,enrolment_id,uuid::text,full_name FROM ONLY "Learner".learners ORDER BY id').fetchall()
            owners=[r for r in owners if r['uuid'] in scope]
            assert {r['uuid'] for r in owners}==scope
            (OUT/(environment+'-evidence.private.json')).write_text(json.dumps(dict(owners=owners)))
            (OUT/(environment+'-population-snapshot.private.json')).write_text(json.dumps(dict(environment=environment,snapshot=snapshot,as_of=as_of,read_only=True,identity=identity)))
        for environment in dbs:
            env=dict(os.environ,PARALLEL_SNAPSHOT_FILE=str(OUT/(environment+'-population-snapshot.private.json')))
            log=(OUT/(environment+'.log')).open('w');handles.append(log)
            code="import sys;from pathlib import Path;sys.path.insert(0,'backend/scripts/development');import parallel_completion_bulk as m;m.OUT=Path(sys.argv[1]);m.main(sys.argv[2])"
            args=[sys.executable,'-c',code,str(OUT),environment]+(['retained'] if environment=='production' else [])
            workers.append((environment,subprocess.Popen(args,cwd=ROOT,env=env,stdout=log,stderr=subprocess.STDOUT)))
        while any(p.poll() is None for _,p in workers):
            print(json.dumps(dict(phase='hours_bulk',running=[e for e,p in workers if p.poll() is None])),flush=True)
            time.sleep(10)
        assert all(p.returncode==0 for _,p in workers)
        assert all(json.loads((OUT/(e+'-bulk'+('-retained' if e=='production' else '')+'.private.json')).read_text())['status']=='projected' for e in dbs)
        code="import sys;from pathlib import Path;sys.path.insert(0,'backend/scripts/development');import parallel_completion_free_partition as m;m.OUT=Path(sys.argv[1]);m.main()"
        subprocess.run([sys.executable,'-c',code,str(OUT)],cwd=ROOT,check=True)
        assert sources()==before,'Concurrent source drift; do not accept comparison'
        (OUT/'execution.json').write_text(json.dumps(dict(status='PASS',as_of=as_of,finished_at=datetime.now(timezone.utc).isoformat(),population=539,source_hashes=before,source_drift=False,read_only=True,deployment='NOT_RUN',learner_writes=0),indent=2))
        print('Fresh hours evidence complete',flush=True)
    finally:
        for _,worker in workers:
            if worker.poll() is None:worker.terminate()
        for handle in handles:handle.close()
        for db in dbs.values():db.close()


if __name__=='__main__':main()
