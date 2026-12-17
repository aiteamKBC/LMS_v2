"""Measure the current content SELECT on Dev, without learner/profile bodies.

This is SQL-only evidence, not an authenticated request or provider benchmark.
Extract the SELECT directly from current sources.py so its query is not copied.
"""
import ast
import json
from pathlib import Path
import time
from audit_hybrid_rag_inventory import connection, PRIVATE, OUT, ROOT
from learner_api.studio_ai.sources import TEXT_KEYS, RESOURCE_KEYS, SAFE_TYPES
from learner_api.module_placement_sql import current_module_sql
from curriculum_api.week_visibility import visible_child_sql, visible_week_sql


def run():
    source=ROOT/'backend/learner_api/studio_ai/sources.py'
    tree=ast.parse(source.read_text(encoding='utf-8'))
    function=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='read_rows')
    call=next(n.value for n in function.body if isinstance(n,ast.Assign) and isinstance(n.value,ast.Call)
        and isinstance(n.value.func,ast.Attribute) and n.value.func.attr=='query')
    keys=(*TEXT_KEYS,*RESOURCE_KEYS,'source_content_type','contentType','weeklyRole')
    fields=','.join(f"'{key}', left(c.settings_json->>'{key}',60000)" for key in keys)
    sql=eval(compile(ast.Expression(call.args[0]),str(source),'eval'),
        dict(fields=fields,current_module_sql=current_module_sql,visible_child_sql=visible_child_sql,visible_week_sql=visible_week_sql))
    data=json.loads((PRIVATE/'eligible-source-input.json').read_text(encoding='utf-8'))
    results=[]
    with connection() as conn:
        for module in data['modules']:
            candidates=conn.execute('''SELECT pm.learner_id,pw.curriculum_week_id AS week_id,count(*) AS components
                FROM "Learner".learner_training_plan_modules pm
                JOIN "Learner".learner_training_plan_weeks pw ON pw.plan_module_id=pm.id
                JOIN "Learner".learner_training_plan_components pc ON pc.plan_week_id=pw.id
                WHERE pm.curriculum_module_id=%s GROUP BY pm.learner_id,pw.curriculum_week_id
                ORDER BY count(*) DESC LIMIT 1''',[module['id']]).fetchone()
            if not candidates:
                results.append({'module_id':module['id'],'status':'no_normalized_assignment'});continue
            cids=[r['id'] for r in data['rows'] if r['module_id']==module['id'] and r['week_id']==candidates['week_id']][:24]
            params=[candidates['learner_id'],module['id'],candidates['week_id'],cids,list(SAFE_TYPES)]
            runs=[]
            for _ in range(3):
                start=time.perf_counter();rows=conn.execute(sql,params).fetchall()
                runs.append({'sql_calls':1,'rows':len(rows),'elapsed_ms':round((time.perf_counter()-start)*1000,2)})
                del rows
            plan=conn.execute('EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) '+sql,params).fetchone()['QUERY PLAN'][0]
            results.append({'module_id':module['id'],'week_id':candidates['week_id'],'status':'measured',
                'candidate_components':len(cids),'runs':runs,'plan_summary':{key:plan.get(key) for key in ('Planning Time','Execution Time')},
                'returned_rows':plan['Plan']['Actual Rows'],'shared_hit_blocks':plan['Plan'].get('Shared Hit Blocks'),
                'shared_read_blocks':plan['Plan'].get('Shared Read Blocks')})
    evidence={'scope':'Exact current sources.read_rows content SELECT only; excludes profile SQL, context resolution, extraction, ranking, HTTP and provider. Discovery queries excluded. All SQL read-only; no learner identifier or body saved.',
        'results':results}
    (OUT/'sql-measurements.json').write_text(json.dumps(evidence,indent=2),encoding='utf-8')
    print(json.dumps(evidence,indent=2))


if __name__=='__main__':
    try:run()
    except Exception as error:
        print(json.dumps({'failed':type(error).__name__}));raise SystemExit(1)
