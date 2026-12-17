"""Disposable-only exact/HNSW experiment; no application index is added."""
import json
import math
import random
import statistics
import time
from django.conf import settings
from django.db import connections
from .store import Store
from .performance_review import OUT


def review():
    assert settings.DATABASES['enrolment']['NAME'].startswith('studio_rag_')
    store=Store()
    store.rows('CREATE TEMP TABLE studio_vector_probe(id integer PRIMARY KEY,embedding vector(1536))')
    rng=random.Random(808)
    vectors=[]
    for _ in range(5000):
        row=[rng.gauss(0,1) for _ in range(1536)]
        norm=math.sqrt(sum(v*v for v in row))
        vectors.append('['+','.join(format(v/norm,'.7g') for v in row)+']')
    with connections['enrolment'].connection.cursor().copy('COPY studio_vector_probe(id,embedding) FROM STDIN') as copy:
        for number,value in enumerate(vectors,1):copy.write_row((number,value))
    started=time.perf_counter()
    store.rows('CREATE INDEX studio_vector_probe_hnsw ON studio_vector_probe USING hnsw(embedding vector_cosine_ops)')
    build_ms=(time.perf_counter()-started)*1000
    store.rows('ANALYZE studio_vector_probe')
    output=dict(scope='5000 deterministic random unit vectors at 1536 dimensions; synthetic authorized ID subsets; no model-quality claim. Default HNSW and iterative HNSW both filter before returning results. Exact remains production implementation.',build_ms=build_ms,
        bytes=store.one("SELECT pg_table_size('studio_vector_probe') AS table_bytes,pg_relation_size('studio_vector_probe_hnsw') AS hnsw_bytes"),cases={})
    for size in (40,340,2210):
        # Shuffled authorization identities avoid any locality advantage.
        allowed=rng.sample(range(1,5001),size)
        queries=[vectors[4700+i] for i in range(5)]
        def measured(mode):
            rows=[];elapsed=[];plans=[]
            for vector in queries:
                if mode=='exact':
                    sql='WITH authorized AS MATERIALIZED (SELECT id,embedding FROM studio_vector_probe WHERE id=ANY(%s)) SELECT id FROM authorized ORDER BY embedding <=> %s::vector,id LIMIT 10'
                    params=[allowed,vector]
                else:
                    # The normal predicate chooses the cheaper PK-filtered exact
                    # plan even with HNSW present. Disable that access path ONLY
                    # in this experiment so ANN costs/underfill are measurable.
                    sql='SELECT id FROM studio_vector_probe WHERE (id+0)=ANY(%s) ORDER BY embedding <=> %s::vector LIMIT 10'
                    params=[allowed,vector]
                with store.atomic():
                    if mode!='exact':
                        # Force the experimental ANN path, not a mislabeled exact plan.
                        store.rows('SET LOCAL enable_seqscan=off')
                        store.rows('SET LOCAL enable_bitmapscan=off')
                        store.rows('SET LOCAL enable_sort=off')
                        store.rows("SET LOCAL hnsw.ef_search=40")
                        store.rows("SET LOCAL hnsw.iterative_scan="+('strict_order' if mode=='hnsw_iterative' else 'off'))
                    started=time.perf_counter();result=store.rows(sql,params);elapsed.append((time.perf_counter()-started)*1000)
                    rows.append([r['id'] for r in result])
                    plan=store.one('EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) '+sql,params)['QUERY PLAN'][0]
                    def names(node):return [node.get('Index Name')]+[name for child in node.get('Plans',[]) for name in names(child)]
                    if mode!='exact':assert 'studio_vector_probe_hnsw' in names(plan['Plan']),plan
                    plans.append(plan)
            return dict(median_ms=statistics.median(elapsed),rows=rows,plans=plans)
        exact=measured('exact');modes={'exact':exact}
        for mode in ('hnsw_default','hnsw_iterative'):
            value=measured(mode)
            value['mean_recall_at_10']=statistics.mean(len(set(a)&set(b))/len(a) for a,b in zip(exact['rows'],value['rows']))
            value['result_counts']=[len(row) for row in value['rows']]
            modes[mode]=value
        output['cases'][str(size)]=modes
    (OUT/'readiness-vector-comparison.json').write_text(json.dumps(output,indent=2),encoding='utf-8')
    print(json.dumps({k:{mode:{x:y for x,y in value.items() if x not in ('rows','plans')} for mode,value in v.items()} for k,v in output['cases'].items()}))
