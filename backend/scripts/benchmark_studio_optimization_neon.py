"""AI-08.09 Neon SQL-only benchmark. Read-only connection; no learner rows used.

Only the owned/owned_week CTEs are supplied synthetic assignments for the already
approved capsule identities. All source revision, visibility, rights, extraction
and chunk scope checks remain real. This is NOT authenticated learner acceptance.
"""
import importlib
import json
from pathlib import Path
import sys
import time
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/'backend'),str(ROOT/'backend/tmp/hybrid-rag-tools')]
from audit_hybrid_rag_inventory import connection
from benchmark_studio_optimization import compare, summary, OUT, PRIVATE

def main():
    from django.apps import AppConfig
    from django.conf import settings
    apps=['quiz_api','coach_api','learner_api','audit_api','manual_audit_api','curriculum_api','engagement_api','enrolment_api',
          'progress_reviews_api','knowledge_base','mobile_comms','studio_community','integrations','read_models','mcp_api','login','qms_api']
    settings.configure(SECRET_KEY='readonly-synthetic-benchmark',USE_TZ=True,DEFAULT_AUTO_FIELD='django.db.models.BigAutoField',
        INSTALLED_APPS=['django.contrib.admin.apps.SimpleAdminConfig','django.contrib.auth','django.contrib.contenttypes','django.contrib.sessions']+
        [AppConfig(a,importlib.import_module(a)) for a in apps],DATABASES={'default':{'ENGINE':'django.db.backends.dummy'},'enrolment':{'ENGINE':'django.db.backends.dummy'}},
        STUDIO_KNOWLEDGE_MODE='legacy',STUDIO_KNOWLEDGE_ALLOW_PAID=False,STUDIO_AI_CONTENT_PROVIDER_ENABLED=False,
        STUDIO_KNOWLEDGE_NAMESPACE='neon-development:br-raspy-sky-abvs8lq9')
    import django
    django.setup()
    from django.db.backends.base.base import BaseDatabaseWrapper
    from learner_api.studio_ai.knowledge.search import retrieve,scope_params
    capsule=json.loads((PRIVATE/'persisted-pilot-capsule.json').read_text(encoding='utf-8'))
    module,week=capsule['module']['module_catalogue_id'],capsule['week']['id']
    class ReadOnlyStore:
        def __init__(self,conn):self.conn,self.captures,self.last=conn,[],[]
        def rows(self,sql,params=()):
            if sql.startswith('WITH owned AS MATERIALIZED ('):
                assert params[0]==params[2]==800000001
                sql='''WITH owned AS MATERIALIZED (SELECT unnest(%s::text[]) AS id,%s::text AS wid,%s::text AS mid),
                    owned_week AS MATERIALIZED (SELECT %s::text AS wid,%s::text AS mid), authorized AS MATERIALIZED ('''+sql.split('), authorized AS MATERIALIZED (',1)[1]
                params=[params[1],week,module,week,module]+list(params[3:])
            assert 'learner_training_plan' not in sql and '"Learner"' not in sql
            # Profile remains candidate on Neon; simulate activation only for this SELECT.
            sql=sql.replace("p.state='active'","p.state IN ('active','candidate')")
            start=time.perf_counter();rows=self.conn.execute(sql,params).fetchall()
            self.captures.append((time.perf_counter()-start)*1000);self.last.append((sql,params))
            return rows
        def one(self,sql,params=()):
            rows=self.rows(sql,params);return rows[0] if rows else None
    with connection() as conn,patch.object(BaseDatabaseWrapper,'ensure_connection',side_effect=AssertionError('Django DB forbidden')):
        store=ReadOnlyStore(conn)
        before=conn.execute('SELECT count(*) AS n,md5(string_agg(md5(vector::text||created_at::text),\'\' ORDER BY chunk_text_id)) AS signature FROM studio_knowledge.embeddings').fetchone()
        assert before['n']==103
        ping=[]
        for _ in range(11):
            start=time.perf_counter();conn.execute('SELECT 1').fetchone();ping.append((time.perf_counter()-start)*1000)
        report=compare(capsule,store=store,neon=True)
        report['scope']='Actual Neon Development read-only SQL, synthetic owned/owned_week CTE; no learner account/profile/assignment queried, no production. Profile not activated. Not end-to-end learner authorization evidence.'
        report['round_trip_select_1']=summary(ping[1:])
        p=conn.execute('SELECT * FROM studio_knowledge.embedding_profiles').fetchone()
        assert p['state']=='candidate' and p['dimensions']==1536
        vector=json.loads(conn.execute('SELECT vector::text AS vector FROM studio_knowledge.embeddings ORDER BY chunk_text_id LIMIT 1').fetchone()['vector'])
        params=scope_params(800000001,settings.STUDIO_KNOWLEDGE_NAMESPACE,{'moduleId':module,'_physicalWeekId':week},[c['id'] for c in capsule['components']],True)
        ids=[s['id'] for s in capsule['index']['source_associations']]
        times=[]
        for _ in range(11):
            store.last=[];store.captures=[]
            start=time.perf_counter();rows,limits=retrieve(store,params,ids,'stakeholder engagement',p,vector);times.append((time.perf_counter()-start)*1000)
            assert rows and not limits
        plans=[]
        for sql,args in store.last:
            plan=conn.execute('EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) '+sql,args).fetchone()['QUERY PLAN'][0]
            plans.append({k:plan[k] for k in ('Planning Time','Execution Time')})
        report['vector_sql']={'scope':'Actual persisted 1536-dimensional vector reused as a query: database cost only, not semantic question recall.',**summary(times[1:]),'statements':len(store.last),'plans':plans,'query_embedding_calls':0}
        after=conn.execute('SELECT count(*) AS n,md5(string_agg(md5(vector::text||created_at::text),\'\' ORDER BY chunk_text_id)) AS signature FROM studio_knowledge.embeddings').fetchone()
        assert after==before
        report['unchanged_embedding_count']=after['n'];report['shared_writes']=0
        (OUT/'optimization-neon.json').write_text(json.dumps(report,indent=2,default=str),encoding='utf-8')
        print(json.dumps({'summary':report['summary'],'round_trip':report['round_trip_select_1'],'vector_sql':report['vector_sql']}),flush=True)

if __name__=='__main__':main()
