"""Fresh symmetric Free partition using canonical lineage, never numeric parity."""
import ast
from collections import defaultdict
from decimal import Decimal
import json
from pathlib import Path
import sys
from psycopg import sql
from psycopg.rows import tuple_row

ROOT=Path(__file__).resolve().parents[3]
OUT=ROOT/'backend/.qa-tmp/parallel-completion-20270102'
sys.path.insert(0,str(ROOT/'.local/db04-e3-b-20261207'))
from inspect_source import connect

def open_snapshot(environment):
    spec=json.loads((OUT/(environment+'-population-snapshot.private.json')).read_text())
    db=connect(environment);db.rollback()
    db.execute('BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY')
    db.execute(sql.SQL('SET TRANSACTION SNAPSHOT {}').format(sql.Literal(spec['snapshot'])))
    return db,spec

def metadata(db,owners,environment):
    records=defaultdict(dict)
    for offset in range(0,len(owners),25):
        uuids=[o['uuid'] for o in owners[offset:offset+25]]
        free='p.free_course_ref,p.free_component_ref' if environment=='development' else 'NULL::text AS free_course_ref,NULL::text AS free_component_ref'
        rows=db.execute('''SELECT l.uuid::text owner_uuid,p.id,p.module_ref,p.week_ref,p.component_ref,
            p.component_title,p.module_title,p.source_system,p.source_activity_id,p.source_attempt_key,
            p.canonical_activity_key,p.accepted,'''+free+'''
            FROM "Learner".learner_progress_entries p JOIN "Learner".learners l ON l.id=p.learner_id
            WHERE l.uuid::text=ANY(%s) AND p.deleted_at IS NULL''',[uuids]).fetchall()
        by_id={r['id']:r for r in rows}
        for row in rows:
            row['source_courses']=set()
            records[row['owner_uuid']][str(row['id'])]=row
        for item in db.execute('''SELECT s.canonical_progress_id id,s.source_course_ref
            FROM "Learner".learner_activity_sources s JOIN "Learner".learners l ON l.id=s.learner_id
            WHERE l.uuid::text=ANY(%s) AND s.deleted_at IS NULL AND s.source_course_ref IS NOT NULL
            UNION SELECT link.progress_id,h.source_course_ref
            FROM "Learner".learner_progress_historical_components link
            JOIN "Learner".learner_progress_entries p ON p.id=link.progress_id
            JOIN "Learner".learners l ON l.id=p.learner_id
            JOIN curriculum.historical_components h ON h.id=link.historical_component_ref
            WHERE l.uuid::text=ANY(%s) AND h.source_system='old_lms' AND h.source_course_ref IS NOT NULL''',[uuids,uuids]):
            if item['id'] in by_id:by_id[item['id']]['source_courses'].add(str(item['source_course_ref']))
    return records

def event_key(row):
    if row.get('source_system') and row.get('source_activity_id'):
        return (row['source_system'],row['source_activity_id'],row.get('source_attempt_key') or '',row.get('canonical_activity_key') or '')
    return None

def main():
    data={e:json.loads((OUT/(e+'-bulk'+('-retained' if e=='production' else '')+'.private.json')).read_text()) for e in ('development','production')}
    assert all(d['status']=='projected' for d in data.values())
    dbs={};snapshots={};meta={}
    try:
        for e in data:
            dbs[e],snapshots[e]=open_snapshot(e)
            assert snapshots[e]['as_of']==data[e]['snapshot']['as_of']
            meta[e]=metadata(dbs[e],data[e]['owners'],e)
            print(json.dumps(dict(environment=e,phase='owned_source_metadata',owners=len(meta[e]))),flush=True)
        text=(ROOT/'backend/learner_api/my_learning.py').read_text(encoding='utf-8-sig')
        function=next(n for n in ast.parse(text).body if isinstance(n,ast.FunctionDef) and n.name=='free_course_exclusions')
        scope={};exec(compile(ast.Module(body=[function],type_ignores=[]),'<canonical-free-exclusions>','exec'),scope)
        owners={e:{o['uuid']:o for o in data[e]['owners']} for e in data}
        rows=[]
        for index,uuid in enumerate(sorted(owners['development']),1):
            owner=owners['development'][uuid]
            ds=list(meta['development'][uuid].values())
            identities={str(r[k]) for r in ds for k in ('module_ref','week_ref') if r.get(k)}
            refs={ref for r in ds for ref in r['source_courses']}
            with dbs['development'].cursor(row_factory=tuple_row) as cur:
                free_ids,free_refs=scope['free_course_exclusions'](cur,owner['id'],identities,refs)
            explicit=defaultdict(list)
            for r in ds:
                if r.get('free_course_ref') and event_key(r): explicit[event_key(r)].append(r)
            result=dict(uuid=uuid,enrolment_id=owner['enrolment_id'],free_identities=sorted(free_ids),free_source_courses=sorted(free_refs),environments={})
            for environment in data:
                metric=data[environment]['metrics'].get(str(owners[environment][uuid]['enrolment_id']))
                if metric is None:
                    result['environments'][environment]=dict(status='NO_ENROLMENT_PROJECTION');continue
                free=set();reasons={};mixed=[]
                for ident,r in meta[environment][uuid].items():
                    reason=None
                    if r.get('free_course_ref'):reason='Stored canonical Free identity'
                    elif {str(r.get('module_ref') or ''),str(r.get('week_ref') or '')}&free_ids:reason='Canonical Free identity exclusion'
                    elif r['source_courses'] and r['source_courses']<=free_refs:reason='Canonical assigned Free source lineage'
                    elif r['source_courses']&free_refs:mixed.append(ident)
                    if not reason and environment=='production' and event_key(r) and len(explicit[event_key(r)])==1:
                        matches=[x for x in meta[environment][uuid].values() if event_key(x)==event_key(r)]
                        if len(matches)==1 and matches[0]['source_courses']==explicit[event_key(r)][0]['source_courses']:
                            reason='Exact owned source, attempt, canonical event and lineage match to stored Dev Free identity'
                    if reason:free.add(ident);reasons[ident]=reason
                main=Decimal(0);free_seconds=Decimal(0);months=defaultdict(Decimal);excluded=[]
                for r in metric['_audit_exact']['accepted_records']:
                    ident=str(r['id']);seconds=Decimal(r['seconds'])
                    if r['is_free'] or ident in free:
                        free.add(ident);free_seconds+=seconds
                        excluded.append(dict(id=ident,seconds=str(seconds),reason=reasons.get(ident,'Retained Production historical Free rule')))
                    else:
                        main+=seconds
                        for part in r['months']:months[part['month']]+=Decimal(part['seconds'])
                points=[p for p in metric['ksb']['points'] if str(p['activityId']) not in free]
                result['environments'][environment]=dict(status='PROJECTED',main_seconds=str(main),free_seconds=str(free_seconds),
                    monthly_seconds={m:str(s) for m,s in sorted(months.items())},ksb_completed=sum(p.get('completed') is True for p in points),
                    ksb_total=len(points),excluded_records=excluded,mixed_main_free_kept_once=mixed)
            rows.append(result)
            if index%50==0:print(json.dumps(dict(phase='canonical_free_partition',processed=index,population=539)),flush=True)
        (OUT/'population-free-normalized.private.json').write_text(json.dumps(dict(read_only=True,snapshots=snapshots,rows=rows),default=lambda value:sorted(value) if isinstance(value,set) else str(value),indent=2))
        # Names/titles remain in this private evidence map for the final report.
        (OUT/'population-source-metadata.private.json').write_text(json.dumps(meta,default=lambda value:sorted(value) if isinstance(value,set) else str(value)))
        print(json.dumps(dict(status='PROJECTED',population=len(rows))),flush=True)
    finally:
        for db in dbs.values():db.close()

if __name__=='__main__':main()
