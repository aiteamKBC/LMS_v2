"""Read-only application replay; local code, never a hosted-code claim.

Run development/production with an enrolment id or 'all'. Production reference
is pinned to the previous audit revision. Dev before/after/rollback functions
run in memory against one read-only snapshot; no source file is reverted.
"""
import ast
from collections import Counter
from contextlib import nullcontext
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import json
import os
import pickle
from pathlib import Path
import subprocess
import sys
import traceback
from unittest.mock import patch
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'docs/audits'))
from home_runtime_parity import bootstrap
import home_runtime_parity as runtime

OUT = ROOT / 'backend/.qa-tmp/parallel-completion-20270102'
REFERENCE = '96c3c9c7e99421e8d4954c00e3d8a069b64b2c72'


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


def main(environment, scope):
    # The audit cursor has one result set. Use the existing sequential SELECT
    # transport, with identical query/parameter content; never relax its guard.
    os.environ['CURRICULUM_BATCHED_READS']='false'
    if len(sys.argv)>5:
        from psycopg import sql
        snapshot=json.loads(Path(sys.argv[5]).read_text())
        assert snapshot['environment']==environment
        connect=runtime.connect
        def shared_snapshot(target):
            connection=connect(target)
            if target==environment:
                connection.rollback()
                connection.execute('BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY')
                connection.execute(sql.SQL('SET TRANSACTION SNAPSHOT {}').format(sql.Literal(snapshot['snapshot'])))
            return connection
        runtime.connect=shared_snapshot
    db, gateway, attendance_db, _ = bootstrap(environment, REFERENCE, include_peer=False)
    from parallel_completion_identity import install
    policy_identity = install(db, environment)
    sql_errors = []
    execute = gateway.execute
    import psycopg
    from django.db.utils import DatabaseErrorWrapper
    error_backend=SimpleNamespace(Database=psycopg,errors_occurred=False)
    def observed_execute(sql, params=None):
        if pickle.dumps((str(sql), params)) in gateway.cache:
            return execute(sql, params)
        # Every application statement is SELECT-only. Rolling back to the
        # learner's savepoint restores a failed transaction without invalidating
        # any successful read in this same immutable snapshot. Avoid two extra
        # network round trips around every SELECT.
        try:
            with DatabaseErrorWrapper(error_backend):
                result = execute(sql, params)
        except Exception as exc:
            db.execute('ROLLBACK TO SAVEPOINT learner_replay')
            if len(sql_errors)<12:
                sql_errors.append(dict(error=type(exc).__name__,message=str(exc)[:500],sql=str(sql),
                    frames=[dict(file=Path(f.filename).name,line=f.lineno) for f in traceback.extract_stack()[-16:]]))
            raise
        return result
    gateway.execute = observed_execute
    from django.core.cache import cache
    from learner_api import canonical_learning as canonical, my_learning, live_session_progress as live
    from learner_api import overview_week, monthly_logs, dashboard_metrics
    from learner_api.models import EnrolmentUser
    from learner_api.journal_sources import learner_journal_reads
    from learner_api.attendance_lectures import lecture_register
    from learner_api.recorded_attendance import saved_delivery_mode

    folder = OUT / (environment if scope=='targets' else environment+'-impacted' if scope=='impacted'
                    else environment+'-consumers'+os.environ.get('PARALLEL_CONSUMER_PHASE','') if scope=='consumers' else environment+'-full')
    folder.mkdir(parents=True, exist_ok=True)
    peers = json.loads((OUT / ('production' if environment=='development' else 'development') / '../' /
                       ('production-evidence.private.json' if environment=='development' else 'development-evidence.private.json')).resolve().read_text())
    shared = {row['uuid'] for row in peers['owners']}
    owners = db.execute('SELECT id,enrolment_id,uuid::text,learner_type FROM ONLY "Learner".learners ORDER BY id').fetchall()
    shard = int(sys.argv[3]) if len(sys.argv)>3 else 0
    shards = int(sys.argv[4]) if len(sys.argv)>4 else 1
    targets={191,269,270,267,279,307,311,313,316,680,153,337,340,360,367,405,176,446,183,258,468}
    if scope=='consumers':targets.update({317,531,1538,408})
    if scope=='consumers' and os.environ.get('PARALLEL_CONSUMER_IDS'):
        targets={int(value) for value in os.environ['PARALLEL_CONSUMER_IDS'].split(',')}
    if scope=='impacted':targets=set(json.loads((OUT/'additional-impacted-enrolments.json').read_text()))
    owners = [o for o in owners if o['uuid'] in shared and (scope in ('all','comparison') or (scope in ('targets','impacted','consumers') and o['enrolment_id'] in targets) or str(o['enrolment_id'])==scope)
              and int(hashlib.sha256(o['uuid'].encode()).hexdigest(),16)%shards==shard]
    original = live.read_catalogue_live_credits if hasattr(live, 'read_catalogue_live_credits') else None
    original_projection = live.project_live_credits
    old_projection = original_projection
    old = None
    if environment=='development':
        source = subprocess.check_output(['git','show','HEAD:backend/learner_api/live_session_progress.py'],cwd=ROOT).decode('utf-8-sig')
        tree = ast.parse(source)
        body = [node for node in tree.body if isinstance(node,ast.FunctionDef) and node.name=='read_catalogue_live_credits']
        namespace = dict(live.__dict__)
        exec(compile(ast.Module(body=body,type_ignores=[]),'<baseline-reader>','exec'), namespace)
        old = namespace['read_catalogue_live_credits']
        project_body = [node for node in tree.body if isinstance(node,ast.FunctionDef) and node.name=='project_live_credits']
        exec(compile(ast.Module(body=project_body,type_ignores=[]),'<baseline-detail-reader>','exec'),namespace)
        old_projection = namespace['project_live_credits']
    counts = Counter()
    fixed_now = datetime.fromisoformat(snapshot['as_of']) if len(sys.argv)>5 else datetime.now(timezone.utc)
    print(json.dumps(dict(environment=environment,population=len(owners),read_only=True)),flush=True)
    for index, identity in enumerate(owners):
        capture_file=folder / (identity['uuid']+'.private.json')
        if scope=='consumers' and os.environ.get('PARALLEL_CONSUMER_RESUME')=='1' and capture_file.exists():
            previous=json.loads(capture_file.read_text())
            if (previous.get('status')=='projected' and previous.get('protected_exact_equal')
                    and previous.get('rollback_catalogue_equal')
                    and all(all(name in previous.get(phase,{}) and not (isinstance(previous[phase][name],dict) and previous[phase][name].get('blocked'))
                                for name in ('catalogue','home','dashboard','monthly','attendance'))
                            for phase in ('before','after'))):
                counts['projected']+=1
                print(json.dumps(dict(processed=index+1,environment=environment,resumed_verified_consumer=True)),flush=True)
                continue
        if scope=='comparison' and len(sys.argv)>5 and capture_file.exists():
            previous=json.loads(capture_file.read_text())
            if (previous.get('captured_at','')>=snapshot['as_of']
                and previous.get('status') in ('projected','no_enrolment')
                and 'home' not in previous.get('after',{})
                and not previous.get('after',{}).get('catalogue',{}).get('blocked')):
                counts[previous['status']]+=1
                print(json.dumps(dict(processed=index+1,environment=environment,counts=counts,resumed_same_snapshot=True)),flush=True)
                continue
        result = dict(identity=identity,captured_at=datetime.now(timezone.utc).isoformat(),
                      policy_identity=policy_identity,
                      local_reader=True,scope='canonical_catalogue_comparison' if scope=='comparison' else 'catalogue_and_protection' if scope in ('targets','impacted') else 'full_surfaces',
                      snapshot=snapshot if len(sys.argv)>5 else None,
                      reference=REFERENCE if environment=='production' else 'working-tree')
        sql_errors.clear()
        db.execute('SAVEPOINT learner_replay')
        try:
            if identity['enrolment_id'] is None:
                result['status']='no_enrolment'
                continue
            owner = canonical.require_profile(identity['enrolment_id'])
            source = EnrolmentUser.all_learners.only(*overview_week.HOME_SOURCE_FIELDS).get(pk=identity['enrolment_id'])
            source._canonical_profile = owner
            kind = 'apprenticeship' if identity['learner_type']=='apprenticeship' else 'commercial'
            result['delivery_mode']=saved_delivery_mode(source.pk)
            def project(reader, full):
                cache.clear()
                manager = patch.object(live,'read_catalogue_live_credits',reader) if reader else nullcontext()
                with manager, patch.object(live,'project_live_credits',old_projection if reader is old else original_projection), learner_journal_reads():
                    projected = {}
                    def surface(name, call):
                        try:
                            projected[name] = call()
                        except Exception as exc:
                            projected[name] = dict(blocked=True,error=type(exc).__name__,message=str(exc)[:300])
                    surface('catalogue', lambda: my_learning.read_catalogue(source,kind,owner,progress_only=scope=='comparison'))
                    entries = None
                    if environment=='development' and scope!='comparison':
                        entries=canonical.entries_for(owner,lineage_only=True,monthly_summary=True)
                        monthly={}
                        total=Decimal(0)
                        free=Decimal(0)
                        for entry in entries:
                            if not canonical.counts_as_actual(entry): continue
                            seconds=Decimal(str(canonical.recorded_seconds(entry)))
                            if canonical.is_free_course_record(entry):
                                free+=seconds
                                continue
                            total+=seconds
                            for part in canonical.allocations(entry):
                                month=str(part.get('reporting_month'))
                                monthly[month]=monthly.get(month,Decimal(0))+Decimal(str(canonical.recorded_seconds(part)))
                        projected['protected']=dict(accepted_seconds=str(total),free_seconds=str(free),
                            monthly_seconds={m:str(v) for m,v in sorted(monthly.items())},canonical_entries_hash=digest(entries))
                    if full:
                        if entries is None:entries = canonical.entries_for(owner,lineage_only=True,monthly_summary=True)
                        is_free = lambda row: bool(row.get('free_course_ref') or row.get('free_component_ref'))
                        projected['accepted_seconds']=sum(canonical.recorded_seconds(row) for row in entries if not is_free(row) and canonical.counts_as_actual(row))
                        projected['free_seconds']=sum(canonical.recorded_seconds(row) for row in entries if is_free(row) and canonical.counts_as_actual(row))
                        projected['entries']=entries
                        surface('home',lambda: overview_week.read_week(source,now=fixed_now,home_kind=kind,home_summary=True)['homeProgress'])
                        surface('dashboard',lambda: dashboard_metrics.read_metrics(source,kind))
                        learner=dict(id=source.pk,aptem_id=owner.get('aptem_id'),name=owner['name'],
                                     programme=owner.get('programme') or '',_profile=owner,_canonical_profile=owner,_view_as=True)
                        surface('monthly',lambda: monthly_logs.summary_data(learner,include_open=True))
                        surface('attendance',lambda: lecture_register(source))
                    return projected
            if old:
                result['before']=project(old,scope not in ('targets','impacted','comparison'))
            result['after']=project(original,scope not in ('targets','impacted','comparison'))
            if old:
                result['rollback']=project(old,False)
                result['rollback_catalogue_equal']=result['rollback']['catalogue']==result['before']['catalogue']
                if 'protected' in result['before']:
                    result['protected_exact_equal']=result['before']['protected']==result['after']['protected']==result['rollback']['protected']
            result['status']='projected'
            result['sql_errors']=list(sql_errors)
        except Exception as exc:
            db.execute('ROLLBACK TO SAVEPOINT learner_replay')
            result.update(status='blocked',error=type(exc).__name__,message=str(exc)[:400],
                          sql_errors=list(sql_errors),
                          frames=[dict(file=Path(f.filename).name,line=f.lineno) for f in traceback.extract_tb(exc.__traceback__)[-6:]])
        finally:
            db.execute('RELEASE SAVEPOINT learner_replay')
            counts[result['status']]+=1
            (folder / (identity['uuid']+'.private.json')).write_text(json.dumps(result,default=str),encoding='utf-8')
            print(json.dumps(dict(processed=index+1,environment=environment,counts=counts,
                                  **({'error':result.get('error'),'frames':result.get('frames'),'message':result.get('message')} if result['status']=='blocked' else {}))),flush=True)
    (folder/f'summary-{shard}.json').write_text(json.dumps(dict(counts=counts,gateway=dict(gateway.calls),
        network_blocks=gateway.network_blocks,reader_hash=digest((ROOT/'backend/learner_api/live_session_progress.py').read_text())),indent=2))
    db.close()
    if attendance_db: attendance_db.close()


if __name__=='__main__':
    main(sys.argv[1],sys.argv[2])
