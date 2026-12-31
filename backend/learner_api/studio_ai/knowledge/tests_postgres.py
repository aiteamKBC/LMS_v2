"""Synthetic integration cases. Run only through the verified disposable runner."""
import importlib
import io
import json
import math
from pathlib import Path
import statistics
import threading
import tempfile
import time
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch
from concurrent.futures import ThreadPoolExecutor
from django.conf import settings
from django.db import connection, connections, IntegrityError, DatabaseError
from django.db.migrations.state import ProjectState
from django.test import override_settings
from .catalog import Catalog, withheld
from .extraction import NativeFiles, NeedsReview
from .indexing import Indexer, LeaseLost, profile
from .integration import HybridRetriever, make_retriever
from .provider import OpenAIEmbeddings, ProviderDisabled
from .search import rrf, retrieve, scope_params
from .store import Store, decoded
from .text import digest, normalize, chunks, tokens

STORE = Store()
MIGRATION = importlib.import_module('studio_knowledge_index.migrations.0001_initial')


def install():
    STORE.rows('''CREATE SCHEMA curriculum; CREATE SCHEMA "Learner";
      CREATE TABLE curriculum.modules(module_catalogue_id varchar PRIMARY KEY,title text,deleted_at timestamptz,deleted_via_parent text);
      CREATE TABLE curriculum.weeks(id varchar PRIMARY KEY,module_catalogue_id varchar REFERENCES curriculum.modules(module_catalogue_id),
        title text,deleted_at timestamptz,deleted_via_parent text,summary text,learning_outcomes jsonb,UNIQUE(id,module_catalogue_id));
      CREATE TABLE curriculum.components(id varchar PRIMARY KEY,module_catalogue_id varchar REFERENCES curriculum.modules(module_catalogue_id),
        week_id varchar REFERENCES curriculum.weeks(id),type text,title text,deleted_at timestamptz,deleted_via_parent text,description text,settings_json jsonb,display_order integer DEFAULT 0);
      CREATE TABLE curriculum.web_week_points(week_id text PRIMARY KEY,module_id text,points_json text,revision integer);
      CREATE TABLE "Learner".learner_training_plan_modules(id bigint PRIMARY KEY,learner_id bigint,curriculum_module_id varchar,module_ref text,free_course_ref varchar);
      CREATE TABLE "Learner".learner_training_plan_weeks(id bigint PRIMARY KEY,plan_module_id bigint,curriculum_week_id varchar,week_ref text,free_week_ref varchar);
      CREATE TABLE "Learner".learner_training_plan_components(id bigint PRIMARY KEY,plan_week_id bigint,curriculum_component_id varchar,component_ref text,free_component_ref varchar);
      CREATE TABLE "Learner".protected_calculations(id integer PRIMARY KEY,page_seconds integer,tab_seconds integer,otjh numeric,grade numeric);
      INSERT INTO "Learner".protected_calculations VALUES(1,123,456,7.5,88);''')
    with connection.schema_editor() as editor:
        MIGRATION.Migration('0001_initial','studio_knowledge_index').apply(ProjectState(),editor)


def reset():
    # Exclusively synthetic tables inside the verified fresh container.
    STORE.rows('''TRUNCATE studio_knowledge.index_jobs,studio_knowledge.embeddings,studio_knowledge.embedding_profiles,
      studio_knowledge.source_associations,studio_knowledge.chunk_occurrences,studio_knowledge.chunk_texts,
      studio_knowledge.document_versions,studio_knowledge.extractions,studio_knowledge.documents,
      curriculum.components,curriculum.weeks,curriculum.modules,curriculum.web_week_points,
      "Learner".learner_training_plan_components,"Learner".learner_training_plan_weeks,"Learner".learner_training_plan_modules CASCADE;
      INSERT INTO curriculum.modules(module_catalogue_id,title) VALUES('M1','Risk'),('M2','Stakeholder');
      INSERT INTO curriculum.weeks(id,module_catalogue_id,title,summary,learning_outcomes) VALUES('W1','M1','Selected','', '[]'),('W2','M2','Other','','[]');
      INSERT INTO "Learner".learner_training_plan_modules VALUES(1,101,'M1'),(2,202,'M2');
      INSERT INTO "Learner".learner_training_plan_weeks VALUES(1,1,'W1'),(2,2,'W2');''')


def assigned_fixture(kind, enrolment_id, module_id, week_id):
    """Disposable fixture behind main's assignment adapter; never a runtime reader."""
    from old_otjh.service import ServiceError
    if kind != 'commercial':
        raise ServiceError('Learner not found.', 'not_found', 404)
    membership = STORE.rows('''SELECT 1 FROM "Learner".learner_training_plan_modules pm
        JOIN "Learner".learner_training_plan_weeks pw ON pw.plan_module_id=pm.id
        WHERE pm.learner_id=%s AND pm.curriculum_module_id=%s AND pw.curriculum_week_id=%s
          AND to_jsonb(pm)->>'retired_at' IS NULL''', [enrolment_id, module_id, week_id])
    if len(membership) != 1:
        raise ServiceError('Week not found.', 'not_found', 404)
    return [r['id'] for r in STORE.rows('''SELECT pc.curriculum_component_id AS id
        FROM "Learner".learner_training_plan_modules pm
        JOIN "Learner".learner_training_plan_weeks pw ON pw.plan_module_id=pm.id
        JOIN "Learner".learner_training_plan_components pc ON pc.plan_week_id=pw.id
        WHERE pm.learner_id=%s GROUP BY pc.curriculum_component_id
        HAVING count(*)=1 AND min(pm.curriculum_module_id)=%s AND min(pw.curriculum_week_id)=%s''',
        [enrolment_id, module_id, week_id])]


def profile_fixture(sql, params=()):
    if sql.startswith('SELECT enrolment_id,learner_type FROM "Learner".learners WHERE id='):
        return [dict(enrolment_id=params[0], learner_type='commercial')] if params[0] in (101, 202) else []
    return STORE.rows(sql, params)


def component(cid='C1',text='Residual risk remains after controls.',module='M1',week='W1',owner=1,settings_json=None):
    STORE.rows('INSERT INTO curriculum.components(id,module_catalogue_id,week_id,type,title,description,settings_json) VALUES(%s,%s,%s,%s,%s,%s,%s::jsonb)',
        [cid,module,week,'reading',cid+' reading','',json.dumps(settings_json or {'readingContent':text})])
    number = STORE.one('SELECT coalesce(max(id),0)+1 AS n FROM "Learner".learner_training_plan_components')['n']
    STORE.rows('INSERT INTO "Learner".learner_training_plan_components VALUES(%s,%s,%s)',[number,owner,cid])


def context(module='M1',week='W1',ids=None):
    ids = ids or ['C1']
    return dict(moduleId=module,moduleTitle=module,weekId='slot:'+week,weekTitle=week,weekNumber=1,_physicalWeekId=week,activeActivityId=None,
        learningPoints=[dict(id='P1',title='Learning Point',number=1,componentIds=ids)],
        activities=[dict(id=cid,type='reading',title=cid+' reading',available=True,isQuiz=False) for cid in ids])


def tools(ctx=None,owner=101,kind='commercial',role='learner'):
    return NS(context=ctx or context(),account=NS(role=role,subject_id=owner),kind=kind,pk=owner)


class MockEmbeddings:
    provider,model,dims,revision = 'mock','mock-concepts',256,'fixture-v1'
    def __init__(self,fail_at=None,delay=0):
        self.calls,self.successful,self.fail_at,self.delay = [],[],fail_at,delay
        self.lock = threading.Lock()
    def embed(self,texts):
        with self.lock:
            self.calls.append(list(texts))
            number = len(self.calls)
        if self.delay:
            time.sleep(self.delay)
        if number==self.fail_at:
            raise TimeoutError('synthetic provider timeout')
        vectors=[]
        for text in texts:
            lower=text.lower()
            vector=[0.0]*self.dims
            if any(term in lower for term in ('residual','remaining','leftover')):
                vector[0]=1
            elif any(term in lower for term in ('stakeholder','interested people','engagement')):
                vector[1]=1
            elif 'risk appetite framework' in lower or 'raf' in lower:
                vector[2]=1
            else:
                vector[3]=1
            vectors.append(vector)
        self.successful.extend(texts)
        return vectors,sum(map(tokens,texts))


class MemoryFiles:
    def __init__(self,data):
        self.data,self.reads,self.stamp_value=data,0,'fixture:v1'
    def stamp(self,source):
        return self.stamp_value
    def read(self,source):
        self.reads+=1
        return self.data


def pdf():
    import fitz
    with fitz.open() as doc:
        doc.new_page().insert_text((72,72),'Residual risk remains after controls.')
        doc.new_page().insert_text((72,72),'Unapproved chapter with secret material.')
        return doc.tobytes()


def approve_all(indexer,module='M1',external=True,file_scope=None):
    entries=[]
    for row in STORE.rows('SELECT * FROM studio_knowledge.source_associations WHERE module_id=%s',[module]):
        if row['state']=='quarantined':
            continue
        scope = file_scope if row['source_kind']=='file' else {'spans':[{'section':row['field_locator'],'char_start':0,'char_end':10000000}]}
        entries.append(dict(source_id=str(row['id']),revision=bytes(row['canonical_revision_sha256']).hex(),storage_stamp=row['storage_stamp'],
            scope=scope,approval_ref='synthetic-owner-review',external_processing=external))
    indexer.approve(entries)


def drain(indexer,provider):
    result=[]
    for _ in range(100):
        value=indexer.run_one(provider)
        if value is None:
            return result
        result.append(value)
    raise AssertionError('Non-terminating job queue')


class Integration(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch('learner_api.studio_scope.assigned_component_ids', side_effect=assigned_fixture))
        self.enterContext(patch('learner_api.canonical_learning.query', side_effect=profile_fixture))
        reset()
        self.indexer=Indexer()
        self.provider=MockEmbeddings()
        self.profile=profile(STORE,provider='mock',model=self.provider.model,dimensions=256,revision=self.provider.revision)
        STORE.rows("UPDATE studio_knowledge.embedding_profiles SET state='active' WHERE id=%s",[self.profile['id']])
    def tearDown(self):
        self.assertEqual(STORE.rows('SELECT * FROM "Learner".protected_calculations'),[dict(id=1,page_seconds=123,tab_seconds=456,otjh=7.5,grade=88)])
    def build(self,module='M1',external=True,file_scope=None):
        self.indexer.reconcile(module)
        approve_all(self.indexer,module,external,file_scope)
        self.indexer.enqueue(module,self.profile)
        result=drain(self.indexer,self.provider)
        self.assertTrue(result and set(result)=={'complete'},(result,STORE.rows('SELECT last_error_code FROM studio_knowledge.index_jobs')))
    def search(self,question='remaining exposure',ctx=None,owner=101,kind='commercial',role='learner',provider=None):
        retriever=HybridRetriever(tools(ctx,owner,kind,role),files=self.indexer.files,provider_factory=lambda p:provider or self.provider)
        with override_settings(STUDIO_KNOWLEDGE_QUERY_PROFILE=str(self.profile['id'])),patch('learner_api.canonical_learning.require_profile',return_value={'id':owner,'learner_type':kind}):
            result=retriever.search(question)
        return retriever,result

    def test_exact_dedup_across_versions_preserves_associations(self):
        component();component('C2',module='M2',week='W2',owner=2)
        self.build();self.build('M2')
        self.assertEqual(STORE.one('SELECT count(*) AS n FROM studio_knowledge.chunk_texts')['n'],1)
        self.assertEqual(STORE.one('SELECT count(*) AS n FROM studio_knowledge.extractions')['n'],1)
        self.assertEqual(STORE.one('SELECT count(*) AS n FROM studio_knowledge.source_associations')['n'],2)
        self.assertEqual(len(self.provider.calls),1)
        self.assertEqual(self.search()[1]['sources'][0]['componentId'],'C1')
        self.assertEqual(self.search(ctx=context('M2','W2',['C2']),owner=202)[1]['sources'][0]['componentId'],'C2')

    def test_unchanged_reconciliation_and_questions_never_reembed_documents(self):
        component();self.build()
        before=STORE.rows('SELECT * FROM studio_knowledge.embeddings')
        self.indexer.reconcile('M1',self.profile)
        self.assertEqual(drain(self.indexer,self.provider),[])
        with patch('learner_api.studio_ai.knowledge.extraction.extract',side_effect=AssertionError('request extraction forbidden')),patch('learner_api.studio_ai.sources.sections',side_effect=AssertionError('legacy parsing forbidden')):
            retriever,result=self.search()
        self.assertTrue(result['sources'],result)
        self.assertEqual(self.provider.calls[-1],['remaining exposure'])
        self.assertEqual(len(self.provider.calls),2)
        self.assertEqual(STORE.rows('SELECT * FROM studio_knowledge.embeddings'),before)

    def test_operator_reuse_proof_is_target_checked_and_blocks_provider_calls(self):
        from .activation_review import snapshot,prove_reuse
        component();self.build()
        spec=dict(database=settings.DATABASES['enrolment']['NAME'],branch_id=None,selection={'moduleId':'M1'},component_id='C1',profile_id=str(self.profile['id']))
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'synthetic-review.json';path.write_text(json.dumps(spec),encoding='utf-8')
            with patch('builtins.print'):
                before=snapshot(path);prove_reuse(path)
            self.assertEqual(before['embeddings'],1)
            spec['branch_id']='wrong-branch';path.write_text(json.dumps(spec),encoding='utf-8')
            with self.assertRaisesRegex(ValueError,'target mismatch'):snapshot(path)

    def test_semantic_only_keyword_acronym_and_rrf(self):
        component();component('C3','The Risk Appetite Framework provides tolerance boundaries.')
        self.build()
        _,semantic=self.search('remaining exposure',context(ids=['C1','C3']))
        self.assertEqual(semantic['sources'][0]['componentId'],'C1')
        _,keyword=self.search('Residual risk',context(ids=['C1','C3']))
        self.assertEqual(keyword['sources'][0]['componentId'],'C1')
        with override_settings(STUDIO_KNOWLEDGE_QUERY_PROFILE=''):
            retriever=HybridRetriever(tools(context(ids=['C1','C3'])))
            with patch('learner_api.canonical_learning.require_profile',return_value={'id':101,'learner_type':'commercial'}):
                acronym=retriever.search('RAF')
        self.assertEqual(acronym['sources'][0]['componentId'],'C3')
        self.assertEqual(rrf([['a','b'],['b','c']])[0],'b')

    def test_combined_ranking_matches_independent_lanes_and_omits_search_vectors(self):
        from .search import authorized_cte,CANDIDATES
        from ..retrieval import query_matcher
        component();component('C3','The Risk Appetite Framework provides tolerance boundaries.');component('C4')
        self.build()
        params=scope_params(101,self.indexer.namespace,context(ids=['C1','C3','C4']),['C1','C3','C4'],True)
        ids=[r['id'] for r in STORE.rows(authorized_cte()+' SELECT id FROM authorized',params)]
        prefix=authorized_cte()+CANDIDATES
        for question in ('residual risk','RAF','remaining exposure'):
            vector=self.provider.embed([question])[0][0]
            args=params+[ids]
            lexical=STORE.rows(prefix+'''SELECT chunk_text_id,ts_rank_cd(tsv_english,websearch_to_tsquery('english',%s))+
              ts_rank_cd(tsv_simple,websearch_to_tsquery('simple',%s)) AS score
              FROM unique_text u JOIN studio_knowledge.chunk_texts t ON t.id=u.chunk_text_id
              WHERE tsv_english@@websearch_to_tsquery('english',%s) OR tsv_simple@@websearch_to_tsquery('simple',%s)
              ORDER BY score DESC,chunk_text_id LIMIT 64''',args+[{'residual risk':'residual OR risk','RAF':'raf','remaining exposure':'exposure OR remaining'}[question]]*4)
            semantic=STORE.rows(prefix+'''SELECT t.chunk_text_id,1-(e.vector<=>%s::vector) AS score FROM unique_text t
              JOIN studio_knowledge.embeddings e ON e.chunk_text_id=t.chunk_text_id AND e.profile_id=%s
              AND e.input_sha256=t.text_sha256 AND e.dimensions=256 ORDER BY e.vector<=>%s::vector,t.chunk_text_id LIMIT 64''',
              args+[json.dumps(vector),self.profile['id'],json.dumps(vector)])
            texts=STORE.rows(prefix+'''SELECT chunk_text_id,text,string_agg(DISTINCT source_title,' ') AS titles
              FROM candidates GROUP BY chunk_text_id,text ORDER BY chunk_text_id LIMIT 1001''',args)
            matcher=query_matcher(question)
            terms=sorted([(matcher(r['text']+' '+r['titles']),r['chunk_text_id']) for r in texts if matcher(r['text']+' '+r['titles'])],key=lambda r:(-r[0],str(r[1])))
            expected=rrf([[r['chunk_text_id'] for r in lexical],[r['chunk_text_id'] for r in semantic if r['score']>0],[r[1] for r in terms]])
            with patch.object(STORE,'rows',wraps=STORE.rows) as queries:
                rows,_=retrieve(STORE,params,ids,question,self.profile,vector)
            self.assertEqual(queries.call_count,1)
            self.assertEqual(list(dict.fromkeys(r['chunk_text_id'] for r in rows)),expected)
            self.assertTrue(all('tsv_english' not in r and 'tsv_simple' not in r for r in rows))

    def test_acronyms_after_old_scan_budget_and_expanded_queries(self):
        component(text=('Unrelated teaching passage. ' * 7000) +
            ' Project Management Office coordinates governance. Responsible Accountable Consulted Informed clarifies roles.'
            ' Project Risk Analysis and Management assesses uncertainty.')
        component('C3', 'WBS organises deliverables.')
        self.build()
        with override_settings(STUDIO_KNOWLEDGE_QUERY_PROFILE=''), patch('learner_api.canonical_learning.require_profile',return_value={'id':101,'learner_type':'commercial'}):
            for question in ('PMO', 'RACI', 'PRAM', 'pmo'):
                answer=HybridRetriever(tools()).search(question)
                self.assertTrue(answer['sources'],answer)
                self.assertNotIn('acronym_scan_limit',answer['limitations'])
            answer=HybridRetriever(tools(context(ids=['C3']))).search('Work Breakdown Structure')
            self.assertIn('WBS',answer['sources'][0]['excerpt'])

    def test_deduplicated_hydration_keeps_winning_source_windows(self):
        from .search import retrieve,scope_params,authorized_cte
        component(text=('Project risk management controls uncertainty. '*1000))
        self.build()
        params=scope_params(101,self.indexer.namespace,context(),['C1'],True)
        ids=[r['id'] for r in STORE.rows(authorized_cte()+' SELECT id FROM authorized',params)]
        original,_=retrieve(STORE,params,ids,'project risk')
        reduced,_=retrieve(STORE,params,ids,'project risk',deduplicate_sources=True)
        winners={}
        for row in original:
            key=tuple(row[k] for k in ('source_id','locator_kind','page_start','page_end','section_path'))
            winners.setdefault(key,row)
        self.assertGreater(len(original),len(reduced))
        self.assertEqual(reduced,list(winners.values()))

    def test_binary_vector_copy_preserves_pgvector_float32_values(self):
        import struct
        component(text='Synthetic vector transport check.')
        self.provider.dims=1536
        self.profile=profile(STORE,provider='mock',model=self.provider.model,dimensions=1536,revision=self.provider.revision)
        self.build()
        row=STORE.one('SELECT e.*,t.text FROM studio_knowledge.embeddings e JOIN studio_knowledge.chunk_texts t ON t.id=e.chunk_text_id')
        vector=self.provider.embed([row['text']])[0][0]
        from .provider import validate_vectors
        vector=validate_vectors([vector],1,1536)[0]
        reference=STORE.one('SELECT %s::vector AS value',[json.dumps(vector)])['value']
        self.assertEqual(row['vector'],reference)
        self.assertEqual(row['dimensions'],1536)

    def test_compact_query_vector_preserves_exact_pgvector_values(self):
        import random,math
        from .search import query_vector_text
        rng=random.Random(810)
        vector=[rng.uniform(-1,1) for _ in range(1536)]
        norm=math.sqrt(sum(v*v for v in vector));vector=[v/norm for v in vector]
        compact=query_vector_text(vector)
        self.assertTrue(STORE.one('SELECT %s::vector=%s::vector AS same',[json.dumps(vector),compact])['same'])
        self.assertLess(len(compact),len(json.dumps(vector)))

    def test_large_page_manifest_transfer_keeps_exact_ranked_evidence_and_gaps(self):
        import fitz
        from .search import retrieve,scope_params,authorized_cte
        with fitz.open() as document:
            for page in range(1,101):
                text='Unapproved secret page.' if page in (2,50) else f'Residual risk remains after controls. Page {page}.'
                document.new_page().insert_text((72,72),text)
            raw=document.tobytes()
        self.indexer=Indexer(files=MemoryFiles(raw))
        component(settings_json={'resourceUrl':'/curriculum_api/curriculum/uploads/synthetic.pdf'})
        scope={'spans':[dict(section='pdf',page_start=p,page_end=p,char_start=0,char_end=10000)
            for p in range(1,101) if p not in (2,50)]}
        self.build(file_scope=scope)
        params=scope_params(101,self.indexer.namespace,context(),['C1'],True)
        ids=[r['id'] for r in STORE.rows(authorized_cte()+" SELECT id FROM authorized WHERE resolver_kind='curriculum_upload'",params)]
        full,_=retrieve(STORE,params,ids,'residual risk',deduplicate_sources=True,compact_scope=False)
        compact,_=retrieve(STORE,params,ids,'residual risk',deduplicate_sources=True)
        self.assertTrue(compact)
        self.assertEqual([{k:v for k,v in r.items() if k!='scope_manifest'} for r in full],
            [{k:v for k,v in r.items() if k!='scope_manifest'} for r in compact])
        self.assertLess(len(json.dumps(compact,default=str)),len(json.dumps(full,default=str))/4)
        self.assertTrue(all(len(decoded(r['scope_manifest'])['spans'])==1 for r in compact))
        self.assertTrue(all(r['page_start'] not in (2,50) and 'secret' not in r['text'] for r in compact))

    def test_context_expansion_keeps_complete_definition_and_approved_boundaries(self):
        text=('Background sentence. ' * 65)+'PMO means Project Management Office. It coordinates governance and reporting.'
        component(text=text);self.build()
        _,answer=self.search('PMO')
        self.assertIn('It coordinates governance and reporting.',answer['sources'][0]['excerpt'])
        self.assertGreater(len(answer['sources'][0]['excerpt']),1000)
        self.assertIn(answer['sources'][0]['excerpt'],text)

    def test_rights_revocation_during_question_embedding_denies_expansion(self):
        component();self.build()
        original=self.provider.embed
        def revoked(texts):
            STORE.rows("UPDATE studio_knowledge.source_associations SET external_processing_state='denied'")
            return original(texts)
        with patch.object(self.provider,'embed',side_effect=revoked):
            self.assertFalse(self.search()[1]['sources'])

    def test_comparison_preserves_both_authorized_topics(self):
        component(text='Listening resolves conflict through facilitation.')
        component('C3', 'Dashboards communicate evidence for their audience.')
        component('C4', 'Communication reaches an audience. '*150)
        STORE.rows("UPDATE curriculum.components SET title='Listening and facilitation' WHERE id='C1'")
        STORE.rows("UPDATE curriculum.components SET title='Tailored dashboards' WHERE id='C3'")
        self.build()
        _,answer=self.search('Compare listening and facilitation with dashboards for their audience.',context(ids=['C1','C3','C4']))
        self.assertTrue({'C1','C3'} <= {s['componentId'] for s in answer['sources']})

    def test_standard_search_is_two_index_statements_with_separate_embedding_timing(self):
        component();self.build()
        with patch.object(STORE,'rows',wraps=STORE.rows) as calls:
            retriever=HybridRetriever(tools(),store=STORE,provider_factory=lambda _:self.provider)
            with override_settings(STUDIO_KNOWLEDGE_QUERY_PROFILE=str(self.profile['id'])),patch('learner_api.canonical_learning.require_profile',return_value={'id':101,'learner_type':'commercial'}):
                answer=retriever.search('remaining exposure')
        self.assertTrue(answer['sources'])
        self.assertEqual(calls.call_count,2)  # Canonical profile is the third service query.
        self.assertGreaterEqual(answer['queryEmbeddingMs'],0)

    def test_point_recheck_uses_canonical_assignment_projection_and_rejects_moves(self):
        component();component('C3',owner=2)
        self.build()
        authored=[dict(id='P1',title='Learning Point',componentIds=['C1','C3'])]
        STORE.rows('INSERT INTO curriculum.web_week_points VALUES(%s,%s,%s,1)',
            ['W1','M1',json.dumps(authored)])
        retriever=HybridRetriever(tools(),store=STORE,provider_factory=lambda _:self.provider)
        self.assertTrue(retriever.point_current(context()['learningPoints'][0]))
        with patch('learner_api.canonical_learning.require_profile',return_value={'id':101,'learner_type':'commercial'}):
            result=retriever.search('remaining exposure',point_id='P1')
        self.assertEqual({s['componentId'] for s in result['sources']},{'C1'})
        authored.insert(0,dict(id='P2',title='Moved group',componentIds=['C1']))
        STORE.rows('UPDATE curriculum.web_week_points SET points_json=%s',[json.dumps(authored)])
        self.assertFalse(retriever.point_current(context()['learningPoints'][0]))
        authored.pop(0)
        STORE.rows('UPDATE curriculum.web_week_points SET points_json=%s',[json.dumps(authored)])
        STORE.rows('DELETE FROM "Learner".learner_training_plan_components WHERE curriculum_component_id=%s',['C1'])
        with patch('learner_api.canonical_learning.require_profile',return_value={'id':101,'learner_type':'commercial'}):
            self.assertFalse(HybridRetriever(tools(),store=STORE).search('remaining exposure',point_id='P1')['sources'])

    def test_runtime_teaching_projection_is_owned_compact_and_revocation_safe(self):
        from ..teaching_context import resolve_teaching
        from .. import context as canonical_context
        from unittest.mock import Mock
        from old_otjh.service import ServiceError
        component(settings_json={'readingContent': 'Visible curriculum text.'})
        component('C3', owner=2)
        def weekly(source, pk, **kwargs):
            ids = assigned_fixture('commercial', pk, 'M1', 'W1')
            return dict(modules=[dict(id='M1', title='Module')],
                weeks=[dict(id='M1:1', moduleId='M1', weekId='W1', kind='live-session', slotNumber=1, weekNumber=1, title='Week')],
                selectedWeek=dict(weekId='M1:1', activities=[dict(id=cid, title='Assigned reading', type='reading',
                    status='not-started', contentAvailable=True, pointNumber=3, expectedHours=1,
                    contentHtml='Visible curriculum text.') for cid in ids]))
        with patch.object(canonical_context, 'SOURCE_MODELS', {'commercial': Mock()}), \
             patch.object(canonical_context, 'read_dashboard_weekly', side_effect=weekly), \
             patch.object(canonical_context, 'read_configurations', return_value={}), \
             patch('learner_api.canonical_learning.require_profile', return_value={'id':101,'learner_type':'commercial'}):
            selection = {'moduleId':'M1','weekId':'slot:M1:1'}
            result = resolve_teaching(tools().account,'commercial',101,selection)
            self.assertEqual([a['id'] for a in result['activities']], ['C1'])
            self.assertTrue(result['activities'][0]['available'])
            self.assertEqual(result['activities'][0]['pointNumber'], 3)
            self.assertNotIn('Visible curriculum text', json.dumps(result))
            STORE.rows('DELETE FROM "Learner".learner_training_plan_components WHERE curriculum_component_id=%s', ['C1'])
            self.assertEqual(resolve_teaching(tools().account,'commercial',101,selection)['activities'], [])
            STORE.rows('DELETE FROM "Learner".learner_training_plan_weeks WHERE plan_module_id=1')
            with self.assertRaises(ServiceError):
                resolve_teaching(tools().account,'commercial',101,selection)
            with self.assertRaises(ServiceError):
                resolve_teaching(tools().account,'commercial',202,selection)

    def test_runtime_deferred_identity_rechecks_stale_winner_before_provider_context(self):
        self.indexer=Indexer(files=MemoryFiles(pdf()))
        component(settings_json={'resourceUrl':'/curriculum_api/curriculum/uploads/synthetic.pdf'})
        self.build(file_scope={'spans':[dict(section='pdf',page_start=1,page_end=1,char_start=0,char_end=10000)]})
        ctx=dict(context(),_teachingOnly=True)
        self.indexer.files.stamp_value='changed'
        retriever=HybridRetriever(tools(ctx),files=self.indexer.files,provider_factory=lambda p:self.provider)
        with override_settings(STUDIO_KNOWLEDGE_QUERY_PROFILE=str(self.profile['id'])),patch('learner_api.canonical_learning.require_profile',return_value={'id':101,'learner_type':'commercial'}):
            answer=retriever.search('Residual risk')
        self.assertEqual(answer['sources'],[])
        self.assertIn('document_changed_during_search',answer['limitations'])

    def test_runtime_bounded_transfer_preserves_final_diverse_sources(self):
        for i in range(1,10):component('C'+str(i),('Project risk management controls uncertainty. '*100)+str(i))
        self.build()
        ctx=context(ids=['C'+str(i) for i in range(1,10)])
        full=self.search('Explain project risk.',ctx)[1]
        bounded=self.search('Explain project risk.',dict(ctx,_teachingOnly=True))[1]
        self.assertEqual(full['sources'],bounded['sources'])
        self.assertEqual(len(bounded['sources']),4)

    def test_selected_week_learner_and_duplicate_assignment_isolation(self):
        component();component('C2','Stakeholder secret.',module='M2',week='W2',owner=2)
        self.build();self.build('M2')
        self.assertFalse(self.search(ctx=context('M2','W2',['C2']),owner=101)[1]['sources'])
        self.assertFalse(self.search(ctx=context(ids=['C2']))[1]['sources'])
        STORE.rows("INSERT INTO \"Learner\".learner_training_plan_components VALUES(99,1,'C1')")
        self.assertFalse(self.search()[1]['sources'])

    def test_candidate_id_filter_still_rejects_duplicate_assignment_in_another_week(self):
        component();self.build()
        STORE.rows('INSERT INTO "Learner".learner_training_plan_modules VALUES(3,101,\'M2\')')
        STORE.rows('INSERT INTO "Learner".learner_training_plan_weeks VALUES(3,3,\'W2\')')
        STORE.rows('INSERT INTO "Learner".learner_training_plan_components VALUES(3,3,\'C1\')')
        self.assertFalse(self.search()[1]['sources'])

    def test_revocation_and_canonical_edits_block_before_reconciliation(self):
        component();self.build()
        STORE.rows("UPDATE curriculum.components SET settings_json='{\"readingContent\":\"New changed text\"}' WHERE id='C1'")
        before=len(self.provider.calls)
        self.assertFalse(self.search()[1]['sources'])
        self.assertEqual(len(self.provider.calls),before)
        self.indexer.reconcile('M1',self.profile)
        self.assertEqual(drain(self.indexer,self.provider),[])
        self.assertEqual(STORE.one('SELECT local_index_state FROM studio_knowledge.source_associations')['local_index_state'],'pending')
        self.build()
        STORE.rows('DELETE FROM "Learner".learner_training_plan_components')
        self.assertFalse(self.search()[1]['sources'])

    def test_deletion_and_reassignment_detected_without_touching_canonical_data(self):
        component();self.build()
        STORE.rows("UPDATE curriculum.components SET week_id='W2',module_catalogue_id='M2' WHERE id='C1'")
        self.assertFalse(self.search()[1]['sources'])
        self.indexer.reconcile('M1');self.indexer.reconcile('M2')
        self.assertEqual({r['state'] for r in STORE.rows('SELECT state FROM studio_knowledge.source_associations')},{'withdrawn','stale'})
        STORE.rows("DELETE FROM curriculum.components WHERE id='C1'")
        self.assertEqual(STORE.one('SELECT count(*) AS n FROM studio_knowledge.source_associations')['n'],0)

    def test_licensing_and_page_scope_only_persist_approved_text(self):
        self.indexer=Indexer(files=MemoryFiles(pdf()))
        component(settings_json={'resourceUrl':'/curriculum_api/curriculum/uploads/synthetic.pdf'})
        self.indexer.reconcile('M1',self.profile)
        self.assertEqual(drain(self.indexer,self.provider),[])
        self.assertEqual(self.indexer.files.reads,0)
        scope={'spans':[dict(section='pdf',page_start=1,page_end=1,char_start=0,char_end=10000)]}
        self.build(file_scope=scope)
        text=' '.join(r['text'] for r in STORE.rows('SELECT text FROM studio_knowledge.chunk_texts'))
        self.assertNotIn('Unapproved',text)
        _,result=self.search()
        self.assertEqual(result['sources'][0]['reference'],'PDF page 1')
        before=self.indexer.files.reads
        self.indexer.reconcile('M1',self.profile);drain(self.indexer,self.provider)
        self.assertEqual(self.indexer.files.reads,before)
        self.indexer.files.stamp_value='fixture:v2'
        self.assertFalse(self.search()[1]['sources'])

    def test_external_denial_allows_local_text_only_but_not_provider_excerpts(self):
        component();self.build(external=False)
        self.assertEqual(self.provider.calls,[])
        self.assertEqual(STORE.one('SELECT count(*) AS n FROM studio_knowledge.chunk_texts')['n'],1)
        self.assertFalse(self.search()[1]['sources'])

    def test_withheld_all_25_refuse_before_storage(self):
        self.assertEqual(len(withheld()),25)
        for value in withheld():
            with self.subTest(path_hash=value),patch('learner_api.studio_ai.knowledge.extraction.digest',return_value=bytes.fromhex(value)):
                with self.assertRaisesRegex(NeedsReview,'withheld_source'):
                    NativeFiles().stamp({'key':'synthetic.pdf'})

    def test_concurrent_jobs_share_one_embedding(self):
        component();component('C3')
        self.indexer.reconcile('M1');approve_all(self.indexer);self.indexer.enqueue('M1',self.profile)
        barrier=threading.Barrier(2)
        self.provider.delay=.05
        def worker(_):
            try:
                barrier.wait(timeout=10)
                return Indexer().run_one(self.provider)
            finally:
                connections.close_all()
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(worker,range(2)))
        self.assertEqual(results,['complete','complete'])
        self.assertEqual(len(self.provider.calls),1)

    def test_batch_retry_resume_reuses_committed_embeddings(self):
        component(text=' '.join(f'word{i}' for i in range(18000)))
        self.indexer.reconcile('M1');approve_all(self.indexer);self.indexer.enqueue('M1',self.profile)
        self.provider.fail_at=2
        self.assertEqual(self.indexer.run_one(self.provider),'retry')
        first=list(self.provider.successful)
        self.assertEqual(len(first),64)
        STORE.rows("UPDATE studio_knowledge.index_jobs SET next_attempt_at=now() WHERE state='retry'")
        self.provider.fail_at=None
        self.assertEqual(self.indexer.run_one(self.provider),'complete')
        for text in first:
            self.assertEqual(self.provider.successful.count(text),1)
        self.assertTrue(all(len(batch)<=64 for batch in self.provider.calls))

    def test_model_dimension_versioning_and_fenced_expired_lease(self):
        component();self.build()
        self.assertEqual(len(self.provider.calls),1)
        second=MockEmbeddings();second.revision='fixture-v2';second.dims=512
        new=profile(STORE,provider='mock',model=second.model,dimensions=512,revision=second.revision)
        self.indexer.enqueue('M1',new)
        job=self.indexer.claim()
        STORE.rows("UPDATE studio_knowledge.index_jobs SET lease_expires_at=now()-interval '1 second' WHERE id=%s",[job['id']])
        replacement=self.indexer.claim()
        self.assertNotEqual(job['lease_id'],replacement['lease_id'])
        with self.assertRaises(LeaseLost):self.indexer.fence(job)
        self.indexer.build(replacement,second)
        self.assertEqual(len(second.calls),1)
        self.assertEqual(STORE.one('SELECT count(*) AS n FROM studio_knowledge.embeddings')['n'],2)

    def test_profile_kind_and_role_boundaries(self):
        from old_otjh.service import ServiceError
        component();self.build()
        self.assertTrue(self.search(kind='apprenticeship',role='staff')[1]['sources'])
        retriever=HybridRetriever(tools(owner=202))
        retriever.tools.pk=101
        with self.assertRaises(ServiceError):retriever.search('risk')
        with self.assertRaises(ServiceError):self.search(role='employer')
        with patch('learner_api.canonical_learning.require_profile',return_value={'id':101,'learner_type':'apprenticeship'}):
            self.assertFalse(HybridRetriever(tools()).search('risk')['sources'])

    def test_scope_and_hash_constraints_reject_bad_rows(self):
        component();self.build()
        with self.assertRaises(IntegrityError),STORE.atomic():
            STORE.rows("UPDATE studio_knowledge.chunk_texts SET text='Changed without new identity'")
        with self.assertRaises(IntegrityError),STORE.atomic():
            STORE.rows('UPDATE studio_knowledge.embeddings SET dimensions=512')
        row=STORE.one('SELECT * FROM studio_knowledge.source_associations')
        with self.assertRaises(NeedsReview):
            self.indexer.approve([dict(source_id=str(row['id']),revision='00'*32,scope={'spans':[dict(section='readingContent',char_start=0,char_end=100)]},
                approval_ref='synthetic',external_processing=True,storage_stamp=None)])

    def test_protected_content_and_contact_sections_do_not_persist(self):
        component(text='Correct answers: private solution.')
        self.indexer.reconcile('M1');approve_all(self.indexer);self.indexer.enqueue('M1',self.profile)
        self.assertEqual(self.indexer.run_one(self.provider),'needs_review')
        self.assertEqual(STORE.one('SELECT count(*) AS n FROM studio_knowledge.chunk_texts')['n'],0)
        component('C3','Contact a.person@example.test for answers')
        self.indexer.reconcile('M1');approve_all(self.indexer);self.indexer.enqueue('M1',self.profile)
        self.assertIn('needs_review',drain(self.indexer,self.provider))
        self.assertEqual(self.provider.calls,[])

    def test_exact_unicode_chunks_and_legacy_fallback_configuration(self):
        value=normalize('<p>Risk 日本語 العربية.</p>'*400,html=True)
        for chunk in chunks(value):
            self.assertEqual(chunk['text'],value[chunk['char_start']:chunk['char_end']])
            self.assertEqual(chunk['text_sha256'],digest(chunk['text']))
        from ..retrieval import Retriever
        with override_settings(STUDIO_KNOWLEDGE_MODE='legacy'):
            self.assertIsInstance(make_retriever(tools(),Retriever),Retriever)
        with self.assertRaises(ProviderDisabled):OpenAIEmbeddings(dict(provider='openai',model='text-embedding-3-small',dimensions=1536,model_revision='v1')).embed(['synthetic'])

    def test_incremental_metadata_change_reuses_text_and_new_content_embeds_once(self):
        component();self.build()
        with patch.object(self.indexer.catalog,'components',wraps=self.indexer.catalog.components) as reads:
            self.indexer.reconcile('M1',self.profile)
        self.assertEqual(reads.call_args.kwargs.get('skip',reads.call_args.args[-1]),{'C1'})
        STORE.rows("UPDATE curriculum.components SET title='Renamed authorized reading',settings_json='{\"readingContent\":\"<p>Residual risk remains after controls.</p>\"}' WHERE id='C1'")
        self.assertFalse(self.search()[1]['sources'])
        self.build()
        self.assertEqual(len(self.provider.calls),1)
        STORE.rows("UPDATE curriculum.components SET settings_json='{\"readingContent\":\"Stakeholder engagement needs communication.\"}' WHERE id='C1'")
        self.build()
        self.assertEqual(len(self.provider.calls),2)
        self.assertEqual(self.search('interested people')[1]['sources'][0]['excerpt'],'Stakeholder engagement needs communication.')

    def test_same_pdf_different_page_approvals_keep_independent_citations(self):
        self.indexer=Indexer(files=MemoryFiles(pdf()))
        component(settings_json={'resourceUrl':'/curriculum_api/curriculum/uploads/synthetic.pdf'})
        component('C3',settings_json={'resourceUrl':'/curriculum_api/curriculum/uploads/synthetic.pdf'})
        self.indexer.reconcile('M1')
        entries=[]
        for row in STORE.rows('SELECT * FROM studio_knowledge.source_associations'):
            page=1 if row['component_id']=='C1' else 2
            entries.append(dict(source_id=str(row['id']),revision=bytes(row['canonical_revision_sha256']).hex(),storage_stamp=row['storage_stamp'],
                scope={'spans':[dict(section='pdf',page_start=page,page_end=page,char_start=0,char_end=10000)]},
                approval_ref='synthetic-chapter-rights',external_processing=True))
        self.indexer.approve(entries);self.indexer.enqueue('M1',self.profile)
        self.assertEqual(drain(self.indexer,self.provider),['complete','complete'])
        self.assertEqual(STORE.one('SELECT count(*) AS n FROM studio_knowledge.document_versions')['n'],1)
        self.assertEqual(STORE.one('SELECT count(DISTINCT current_extraction_id) AS n FROM studio_knowledge.source_associations')['n'],2)
        _,first=self.search(ctx=context(ids=['C1']))
        self.assertEqual(first['sources'][0]['reference'],'PDF page 1')
        _,second=self.search('chapter',ctx=context(ids=['C3']))
        self.assertEqual(second['sources'][0]['reference'],'PDF page 2')
        self.assertNotIn('Residual',second['sources'][0]['excerpt'])

    def test_character_scope_clips_before_persistence_and_embedding(self):
        component(text='Residual risk. Licensed appendix excluded.')
        self.indexer.reconcile('M1')
        row=STORE.one('SELECT * FROM studio_knowledge.source_associations')
        self.indexer.approve([dict(source_id=str(row['id']),revision=bytes(row['canonical_revision_sha256']).hex(),storage_stamp=None,
            scope={'spans':[dict(section='readingContent',char_start=0,char_end=14)]},approval_ref='synthetic-excerpt',external_processing=True)])
        self.indexer.enqueue('M1',self.profile);drain(self.indexer,self.provider)
        self.assertEqual(self.provider.calls,[['Residual risk.']])
        self.assertEqual(STORE.one('SELECT text FROM studio_knowledge.chunk_texts')['text'],'Residual risk.')

    def test_changes_during_query_embedding_cannot_return_old_content(self):
        component();self.build()
        original=self.provider.embed
        def changed(texts):
            STORE.rows("UPDATE curriculum.components SET deleted_at=now(),deleted_via_parent=NULL WHERE id='C1'")
            return original(texts)
        with patch.object(self.provider,'embed',side_effect=changed):
            self.assertFalse(self.search()[1]['sources'])

    def test_storage_change_during_query_embedding_is_rechecked_without_reading_bytes(self):
        self.indexer=Indexer(files=MemoryFiles(pdf()))
        component(settings_json={'resourceUrl':'/curriculum_api/curriculum/uploads/synthetic.pdf'})
        self.build(file_scope={'spans':[dict(section='pdf',page_start=1,page_end=1,char_start=0,char_end=10000)]})
        original=self.provider.embed
        reads=self.indexer.files.reads
        def changed(texts):
            self.indexer.files.stamp_value='fixture:v2'
            return original(texts)
        with patch.object(self.provider,'embed',side_effect=changed):
            result=self.search()[1]
        self.assertFalse(result['sources'])
        self.assertIn('document_changed_during_search',result['limitations'])
        self.assertEqual(self.indexer.files.reads,reads)

    def test_rights_revoked_during_embedding_never_activate_source(self):
        component();self.indexer.reconcile('M1');approve_all(self.indexer);self.indexer.enqueue('M1',self.profile)
        original=self.provider.embed
        def revoked(texts):
            STORE.rows("UPDATE studio_knowledge.source_associations SET external_processing_state='denied'")
            return original(texts)
        with patch.object(self.provider,'embed',side_effect=revoked):
            self.assertEqual(self.indexer.run_one(self.provider),'needs_review')
        self.assertEqual(STORE.one('SELECT state FROM studio_knowledge.source_associations')['state'],'stale')
        self.assertFalse(self.search()[1]['sources'])

    def test_profile_identity_immutable_retirement_and_worker_scope(self):
        component();component('C2',module='M2',week='W2',owner=2)
        self.indexer.reconcile('M1');self.indexer.reconcile('M2')
        approve_all(self.indexer);approve_all(self.indexer,'M2')
        self.indexer.enqueue('M1',self.profile);self.indexer.enqueue('M2',self.profile)
        scoped=Indexer(modules=['M1'])
        self.assertEqual(scoped.run_one(self.provider),'complete')
        self.assertIsNone(scoped.run_one(self.provider))
        with self.assertRaises(DatabaseError),STORE.atomic():
            STORE.rows("UPDATE studio_knowledge.embedding_profiles SET model_revision='tampered'")
        STORE.rows("UPDATE studio_knowledge.embedding_profiles SET state='retired'")
        self.assertEqual(self.indexer.run_one(self.provider),'needs_review')
        self.assertEqual(len(self.provider.calls),1)

    def test_scoped_summary_transcript_and_point_membership_contracts(self):
        component(settings_json={'readingContent':'Residual risk remains after controls.','transcript':'The spoken lesson explains risk.'})
        STORE.rows("INSERT INTO curriculum.web_week_points VALUES('W1','M1',%s,1)",[json.dumps([dict(id='P1',title='Learning Point',componentIds=['C1'])])])
        self.build()
        retriever=HybridRetriever(tools(),provider_factory=lambda p:self.provider)
        before=len(self.provider.calls)
        with override_settings(STUDIO_KNOWLEDGE_QUERY_PROFILE=str(self.profile['id'])),patch('learner_api.canonical_learning.require_profile',return_value={'id':101,'learner_type':'commercial'}):
            summary=retriever.search('Give me a summary',component_id='C1')
            transcript=retriever.search('transcript',component_id='C1')
        self.assertTrue(summary['sources'])
        self.assertEqual(len(self.provider.calls),before+1)
        self.assertEqual([s['reference'] for s in transcript['sources']],['Transcript'])
        STORE.rows("UPDATE curriculum.web_week_points SET points_json='[]',revision=2")
        with patch('learner_api.canonical_learning.require_profile',return_value={'id':101,'learner_type':'commercial'}):
            self.assertEqual(HybridRetriever(tools()).search('summary',point_id='P1')['retrieval']['status'],'invalid_scope')

    def test_weekly_sources_require_owned_week_and_all_point_members(self):
        component();component('C3')
        STORE.rows("UPDATE curriculum.weeks SET summary='Risk week introduction',learning_outcomes='[\"Understand residual risk\"]' WHERE id='W1'")
        STORE.rows("INSERT INTO curriculum.web_week_points VALUES('W1','M1',%s,1)",[json.dumps([dict(id='P1',title='Residual risk point',componentIds=['C1','C3'])])])
        self.build()
        _,result=self.search('introduction',context(ids=['C1','C3']))
        self.assertIn('Introduction',[s['reference'] for s in result['sources']])
        STORE.rows('DELETE FROM "Learner".learner_training_plan_weeks WHERE id=1')
        self.assertFalse(self.search('risk',context(ids=['C1','C3']))[1]['sources'])

    def test_lease_expiry_during_failure_is_fenced_and_exhaustion_is_dead(self):
        component();self.indexer.reconcile('M1');approve_all(self.indexer);self.indexer.enqueue('M1',self.profile)
        def failed(job,provider):
            STORE.rows("UPDATE studio_knowledge.index_jobs SET lease_expires_at=now()-interval '1 second' WHERE id=%s",[job['id']])
            raise TimeoutError('synthetic')
        with patch.object(self.indexer,'build',side_effect=failed):
            self.assertEqual(self.indexer.run_one(self.provider),'lease_lost')
        STORE.rows('UPDATE studio_knowledge.index_jobs SET attempts=max_attempts')
        self.assertIsNone(self.indexer.claim())
        self.assertEqual(STORE.one('SELECT state FROM studio_knowledge.index_jobs')['state'],'dead')

    def test_multiple_pdfs_same_page_number_retain_distinct_verified_references(self):
        self.indexer=Indexer(files=MemoryFiles(pdf()))
        component(settings_json={'readingContent':'<iframe src="/curriculum_api/curriculum/uploads/first.pdf"></iframe><iframe src="/curriculum_api/curriculum/uploads/second.pdf"></iframe>'})
        self.indexer.reconcile('M1')
        rows=STORE.rows("SELECT * FROM studio_knowledge.source_associations WHERE source_kind='file'")
        self.indexer.approve([dict(source_id=str(r['id']),revision=bytes(r['canonical_revision_sha256']).hex(),storage_stamp=r['storage_stamp'],
            scope={'spans':[dict(section='pdf',page_start=1,page_end=1,char_start=0,char_end=10000)]},approval_ref='synthetic',external_processing=True) for r in rows])
        self.indexer.enqueue('M1',self.profile);self.assertEqual(drain(self.indexer,self.provider),['complete','complete'])
        result=self.search()[1]
        references=[s['reference'] for s in result['sources']]
        self.assertEqual(len(references),2)
        self.assertTrue(any('first.pdf' in value for value in references))
        self.assertTrue(any('second.pdf' in value for value in references))
        self.assertEqual(len(self.provider.calls),2)  # one unique body + one question

    def test_pptx_only_approved_slide_text_is_indexed(self):
        from pptx import Presentation
        from pptx.util import Inches
        slides=Presentation()
        for text in ('Residual risk remains.','Excluded slide.'):
            slide=slides.slides.add_slide(slides.slide_layouts[6])
            slide.shapes.add_textbox(Inches(1),Inches(1),Inches(6),Inches(1)).text=text
            slide.notes_slide.notes_text_frame.text='Unapproved speaker notes.'
        buffer=io.BytesIO();slides.save(buffer)
        self.indexer=Indexer(files=MemoryFiles(buffer.getvalue()))
        component(settings_json={'presentationUrl':'/curriculum_api/curriculum/uploads/synthetic.pptx'})
        self.build(file_scope={'spans':[dict(section='slide',page_start=1,page_end=1,char_start=0,char_end=10000)]})
        self.assertEqual(self.provider.calls,[['Residual risk remains.']])
        self.assertEqual(self.search()[1]['sources'][0]['reference'],'Slide 1')

    def test_streamed_agent_retains_verified_citations_and_model_contract(self):
        from unittest.mock import MagicMock
        from ..agent import stream_answer
        from ..tools import AuthorizedTools
        component();self.build()
        actual=AuthorizedTools(NS(role='learner',subject_id=101),'commercial',101,context())
        actual.retriever=HybridRetriever(actual,provider_factory=lambda p:self.provider)
        client=MagicMock()
        client.with_options.return_value=client
        client.chat.completions.create.return_value.__enter__.return_value=iter([NS(usage=None,choices=[NS(finish_reason=None,
            delta=NS(content='Residual risk remains after controls. [S1]',tool_calls=None))])])
        with override_settings(STUDIO_KNOWLEDGE_QUERY_PROFILE=str(self.profile['id'])),patch('learner_api.canonical_learning.require_profile',return_value={'id':101,'learner_type':'commercial'}):
            events=list(stream_answer(client,'gpt-5.4-mini',actual,[dict(role='user',content='What is residual risk?')]))
        self.assertEqual(client.chat.completions.create.call_args.kwargs['model'],'gpt-5.4-mini')
        self.assertEqual(events[-1]['sources'][0]['componentId'],'C1')
        self.assertEqual(events[-1]['sources'][0]['reference'],'Reading')
        self.assertEqual(events[-1]['sources'][0]['action']['componentId'],'C1')

    def test_z_migration_reverse_forward_preserves_canonical_tables(self):
        component()
        before=STORE.rows('SELECT * FROM curriculum.components')
        with connection.schema_editor() as editor:
            migration=MIGRATION.Migration('0001_initial','studio_knowledge_index')
            migration.unapply(ProjectState(),editor)
            migration.apply(ProjectState(),editor)
        self.assertEqual(STORE.rows('SELECT * FROM curriculum.components'),before)


def benchmark_case(file=False):
    """Reproducible mock-provider comparison; not semantic quality or production p95."""
    reset()
    if file:
        import fitz
        with fitz.open() as document:
            document.new_page().insert_text((72,72),'Residual risk remains after controls.')
            raw=document.tobytes()
        component(settings_json={'resourceUrl':'/curriculum_api/curriculum/uploads/synthetic.pdf'})
        files=MemoryFiles(raw)
    else:
        component();files=None;raw=None
    component('C3','The Risk Appetite Framework sets tolerance limits.')
    indexer=Indexer(files=files);provider=MockEmbeddings()
    p=profile(STORE,provider='mock',model=provider.model,dimensions=256,revision=provider.revision)
    STORE.rows("UPDATE studio_knowledge.embedding_profiles SET state='active' WHERE id=%s",[p['id']])
    started=time.perf_counter();indexer.reconcile('M1')
    approve_all(indexer,file_scope={'spans':[dict(section='pdf',page_start=1,page_end=1,char_start=0,char_end=10000)]} if file else None)
    indexer.enqueue('M1',p)
    assert set(drain(indexer,provider))=={'complete'}
    indexing_ms=(time.perf_counter()-started)*1000
    document_calls=len(provider.calls)
    from ..retrieval import Retriever
    from .. import sources
    cases=['residual risk','RAF','remaining exposure']
    measurements={}
    for name,klass in [('legacy',Retriever),('hybrid',HybridRetriever)]:
        samples=[];queries=[];hits={};extract_calls=0;pdf_calls=0;embedding_start=len(provider.calls)
        original=sources.sections
        from knowledge_base import extract as pdf_extract
        original_page=pdf_extract.extract_page
        def counted(*args,**kwargs):
            nonlocal extract_calls
            extract_calls+=1
            return original(*args,**kwargs)
        def counted_page(*args,**kwargs):
            nonlocal pdf_calls
            pdf_calls+=1
            return original_page(*args,**kwargs)
        for question in cases:
            for _ in range(10):
                count=0
                def counter(execute,sql,params,many,context):
                    nonlocal count
                    count+=1
                    return execute(sql,params,many,context)
                retriever=klass(tools(context(ids=['C1','C3']))) if name=='legacy' else klass(tools(context(ids=['C1','C3'])),files=files,provider_factory=lambda profile:provider)
                with override_settings(STUDIO_KNOWLEDGE_QUERY_PROFILE=str(p['id'])),patch('learner_api.canonical_learning.require_profile',return_value={'id':101,'learner_type':'commercial'}),patch.object(sources,'sections',side_effect=counted),patch.object(sources,'read_upload',return_value=raw),patch.object(pdf_extract,'extract_page',side_effect=counted_page),connections['enrolment'].execute_wrapper(counter):
                    start=time.perf_counter();result=retriever.search(question);samples.append((time.perf_counter()-start)*1000)
                queries.append(count);hits[question]=[s['componentId'] for s in result['sources']]
        measurements[name]=dict(requests=len(samples),median_ms=statistics.median(samples),p95_ms=sorted(samples)[math.ceil(.95*len(samples))-1],
            sql_calls=queries,section_extractions=extract_calls,pdf_page_extractions=pdf_calls,
            question_embedding_calls=len(provider.calls)-embedding_start,
            question_embedding_input_tokens=sum(tokens(t) for batch in provider.calls[embedding_start:] for t in batch),citations=hits)
    count=STORE.one('SELECT count(*) AS chunks,sum(token_count) AS input_tokens,sum(octet_length(text)) AS text_bytes FROM studio_knowledge.chunk_texts')
    count.update(STORE.one('SELECT sum(vector_dims(vector)*4+8) AS vector_payload_bytes FROM studio_knowledge.embeddings'))
    sizes=STORE.rows("SELECT relname,pg_table_size(relid) AS table_bytes,pg_indexes_size(relid) AS index_bytes,pg_total_relation_size(relid) AS total_bytes FROM pg_stat_user_tables WHERE schemaname='studio_knowledge' ORDER BY relname")
    return dict(scope='Synthetic 2-component '+('PDF + inline' if file else 'inline')+' fixture; real PostgreSQL/pgvector and mocked concept vectors. Excludes full context/profile, real storage and provider latency. No model-quality claim.',
        indexing_ms=indexing_ms,corpus=count,embedding_document_calls=document_calls,measurements=measurements,relations=sizes)


def benchmark():
    directory=Path(__file__).resolve().parents[4]/'docs/frontend-features/studio-ai/hybrid-rag'
    directory.mkdir(parents=True,exist_ok=True)
    output={name:benchmark_case(file) for name,file in [('inline',False),('pdf',True)]}
    (directory/'implementation-benchmark.json').write_text(json.dumps(output,indent=2,default=str),encoding='utf-8')
    print(json.dumps(output,default=str))
    schema={
        'database':STORE.one("SELECT current_setting('server_version') AS postgres,(SELECT extversion FROM pg_extension WHERE extname='vector') AS pgvector"),
        'columns':STORE.rows("""SELECT c.relname AS table_name,a.attnum AS ordinal,a.attname AS column_name,
          format_type(a.atttypid,a.atttypmod) AS data_type,a.attnotnull AS not_null,a.attgenerated AS generated,
          pg_get_expr(d.adbin,d.adrelid) AS default_or_expression FROM pg_attribute a
          JOIN pg_class c ON c.oid=a.attrelid JOIN pg_namespace n ON n.oid=c.relnamespace
          LEFT JOIN pg_attrdef d ON d.adrelid=a.attrelid AND d.adnum=a.attnum
          WHERE n.nspname='studio_knowledge' AND c.relkind='r' AND a.attnum>0 AND NOT a.attisdropped ORDER BY c.relname,a.attnum"""),
        'constraints':STORE.rows("""SELECT c.relname AS table_name,x.conname AS name,pg_get_constraintdef(x.oid) AS definition
          FROM pg_constraint x JOIN pg_class c ON c.oid=x.conrelid JOIN pg_namespace n ON n.oid=c.relnamespace
          WHERE n.nspname='studio_knowledge' ORDER BY c.relname,x.conname"""),
        'indexes':STORE.rows("SELECT tablename,indexname,indexdef FROM pg_indexes WHERE schemaname='studio_knowledge' ORDER BY tablename,indexname"),
        'functions':STORE.rows("SELECT proname,pg_get_functiondef(p.oid) AS definition FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname='studio_knowledge' ORDER BY proname"),
        'triggers':STORE.rows("""SELECT c.relname AS table_name,t.tgname,pg_get_triggerdef(t.oid) AS definition
          FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid JOIN pg_namespace n ON n.oid=c.relnamespace
          WHERE n.nspname='studio_knowledge' AND NOT t.tgisinternal ORDER BY c.relname,t.tgname""")}
    (directory/'implementation-schema.json').write_text(json.dumps(schema,indent=2,default=str),encoding='utf-8')
