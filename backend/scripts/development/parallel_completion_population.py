"""Coordinate fresh catalogue reads in one exported read-only snapshot per DB."""
from datetime import datetime,timezone
import json
from pathlib import Path
import subprocess
import sys
import time
from psycopg import sql

ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT/'.local/db04-e3-b-20261207'))
from inspect_source import connect
OUT=ROOT/'backend/.qa-tmp/parallel-completion-20270102'
dbs=[];workers=[];handles=[]
try:
    resume='resume' in sys.argv[1:]
    previous={e:json.loads((OUT/(e+'-population-snapshot.private.json')).read_text()) for e in ('development','production')} if resume else {}
    as_of=previous['development']['as_of'] if resume else datetime.now(timezone.utc).isoformat()
    for environment in ('development','production'):
        db=connect(environment);dbs.append(db)
        if resume:
            db.rollback()
            db.execute('BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY')
            db.execute(sql.SQL('SET TRANSACTION SNAPSHOT {}').format(sql.Literal(previous[environment]['snapshot'])))
        db.execute("SET LOCAL idle_in_transaction_session_timeout='0'")
        snapshot=next(iter(db.execute('SELECT pg_export_snapshot()').fetchone().values()))
        file=OUT/(environment+'-population-snapshot.private.json')
        file.write_text(json.dumps(dict(environment=environment,snapshot=snapshot,as_of=as_of,read_only=True,
            parent_snapshot=previous[environment]['snapshot'] if resume else None)))
    if resume:
        (OUT/'population-snapshot-clone-ready.json').write_text(json.dumps(dict(as_of=as_of,read_only=True)))
        signal=OUT/'population-resume-start.json'
        deadline=time.monotonic()+300
        while not signal.exists():
            if time.monotonic()>deadline:raise RuntimeError('Worker handover not confirmed; no replacement workers started')
            time.sleep(1)
    for environment in ('development','production'):
        file=OUT/(environment+'-population-snapshot.private.json')
        for shard in range(2):
            log=(OUT/(environment+'-population-'+str(shard)+'.log')).open('w')
            handles.append(log)
            command=[sys.executable,str(Path(__file__).with_name('parallel_completion_runtime.py')),
                environment,'comparison',str(shard),'2',str(file)]
            workers.append((environment,shard,subprocess.Popen(command,cwd=ROOT,stdout=log,stderr=subprocess.STDOUT)))
    while any(process.poll() is None for _,_,process in workers):
        print(json.dumps(dict(phase='catalogue_population',running=sum(p.poll() is None for _,_,p in workers))),flush=True)
        time.sleep(30)
    outcomes=[dict(environment=e,shard=s,exit_code=p.returncode) for e,s,p in workers]
    (OUT/'population-execution.json').write_text(json.dumps(dict(as_of=as_of,outcomes=outcomes,read_only=True),indent=2))
    print(json.dumps(outcomes),flush=True)
finally:
    for handle in handles:handle.close()
    for db in dbs:db.close()
