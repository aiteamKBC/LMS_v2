"""Same current canonical metric rules on both attested READ ONLY databases."""
import json
from datetime import datetime, timezone
from pathlib import Path
import sys
import traceback
import os
from decimal import Decimal
from collections import defaultdict

ROOT=Path(__file__).resolve().parents[3]
OUT=ROOT/'backend/.qa-tmp/parallel-completion-20270102'
sys.path.insert(0,str(ROOT/'docs/audits'))
import home_runtime_parity as runtime


def main(environment):
    connect=runtime.connect
    snapshot_file=os.environ.get('PARALLEL_SNAPSHOT_FILE')
    snapshot=json.loads(Path(snapshot_file).read_text()) if snapshot_file else None
    def selected_connection(_env):
        db=connect(environment)
        if snapshot:
            from psycopg import sql
            assert snapshot['environment']==environment
            db.rollback()
            db.execute('BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY')
            db.execute(sql.SQL('SET TRANSACTION SNAPSHOT {}').format(sql.Literal(snapshot['snapshot'])))
        return db
    runtime.connect=selected_connection
    retained='retained' in sys.argv[2:]
    db,gateway,external,_=runtime.bootstrap('production' if retained else 'development',
        '96c3c9c7e99421e8d4954c00e3d8a069b64b2c72' if retained else None,neon_only=True,include_peer=False)
    from parallel_completion_identity import install as install_identity
    policy_identity=install_identity(db,environment)
    compatibility=[{'attested_policy_identity':policy_identity}]
    free_identity={}
    if retained:
        from parallel_completion_legacy_projection import install
        original_execute=gateway.execute
        partition=install(db,gateway)
        gateway.execute=original_execute
        free_identity=partition.pop('identity_by_progress')
        compatibility.append(partition)
    if environment=='production' and not retained:
        # Verified physical column names only. Values remain untouched: no cast,
        # fallback date, writes, or change to the canonical projection functions.
        execute=gateway.execute
        def legacy_date_names(sql,params=None):
            original='l.planned_hours AS programme_planned_hours,l.learner_start_date,l.learner_end_date'
            replacement='l.planned_hours AS programme_planned_hours,l."Learner_Start_date" AS learner_start_date,l."Learner_end_date" AS learner_end_date'
            if original in str(sql):
                sql=str(sql).replace(original,replacement)
                compatibility.append('Legacy learner start/end column aliases; original text values retained')
            return execute(sql,params)
        gateway.execute=legacy_date_names
        from parallel_completion_legacy_projection import install
        partition=install(db,gateway)
        partition.pop('identity_by_progress')
        compatibility.append(partition)
    from learner_api import canonical_learning as canonical
    from learner_api.journal_sources import learner_journal_reads
    dev=json.loads((OUT/'development-evidence.private.json').read_text())
    prod=json.loads((OUT/'production-evidence.private.json').read_text())
    shared={o['uuid'] for o in dev['owners']} & {o['uuid'] for o in prod['owners']}
    owners=[o for o in (dev if environment=='development' else prod)['owners'] if o['uuid'] in shared]
    # Capture exact projected seconds before API rounding, in the same snapshot.
    # Do not alter the returned application metric calculations.
    actual_metrics=canonical.metrics_from_records
    def with_exact_evidence(records,monthly_targets,**kwargs):
        records=list(records)
        is_free_record=lambda r: bool(r.get('free_course_ref') or r.get('free_component_ref') or r.get('id') in free_identity)
        value=actual_metrics([r for r in records if not is_free_record(r)] if retained else records,monthly_targets,**kwargs)
        monthly=defaultdict(Decimal)
        accepted=[]
        main=Decimal(0);free=Decimal(0)
        for record in records:
            if not canonical.counts_as_actual(record): continue
            seconds=Decimal(str(canonical.recorded_seconds(record)))
            is_free=is_free_record(record)
            if is_free: free+=seconds
            else:
                main+=seconds
                for part in canonical.allocations(record):
                    monthly[str(part.get('reporting_month'))]+=Decimal(str(canonical.recorded_seconds(part)))
            accepted.append({key:record.get(key) for key in ('id','module_ref','week_ref','free_course_ref','free_component_ref','sources','historical_components')})
            accepted[-1].update(seconds=str(seconds),is_free=is_free,months=[dict(month=str(part.get('reporting_month')),seconds=str(canonical.recorded_seconds(part))) for part in canonical.allocations(record)])
        value['_audit_exact']=dict(main_seconds=str(main),free_seconds=str(free),monthly_seconds={m:str(s) for m,s in monthly.items()},accepted_records=accepted,
            free_partition='canonical' if not retained else 'retained_source_identity_partition')
        return value
    canonical.metrics_from_records=with_exact_evidence
    result=dict(environment=environment,population=len(owners),captured_at=datetime.now(timezone.utc).isoformat(),
                same_current_canonical_rules=not retained,read_only=True,owners=owners,
                retained_schema_reader=retained,snapshot=snapshot)
    try:
        with learner_journal_reads():
            result['metrics']={}
            identities=[o['enrolment_id'] for o in owners if o['enrolment_id'] is not None]
            for offset in range(0,len(identities),25):
                batch=identities[offset:offset+25]
                result['metrics'].update(canonical.metrics_bulk(batch,learner_workspace=True,include_ksb_points=True))
                print(json.dumps(dict(environment=environment,processed_enrolments=min(offset+25,len(identities)),population=len(owners))),flush=True)
        result['status']='projected'
    except Exception as exc:
        result.update(status='blocked',error=type(exc).__name__,message=str(exc),
            frames=[dict(file=Path(f.filename).name,line=f.lineno) for f in traceback.extract_tb(exc.__traceback__)[-8:]],
            last_sql=gateway.last_query)
    result['gateway']=dict(gateway.calls)
    result['read_only_column_aliases']=compatibility
    (OUT/(f'{environment}-bulk'+('-retained' if retained else '')+'.private.json')).write_text(json.dumps(result,default=str),encoding='utf-8')
    print(json.dumps({k:result.get(k) for k in ('environment','population','status','error','message','frames','gateway')}),flush=True)
    db.close()


if __name__=='__main__':main(sys.argv[1])
