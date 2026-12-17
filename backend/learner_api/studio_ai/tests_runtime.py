"""Focused runtime-only checks; no external I/O or previously completed suites."""
import threading
import time
from unittest.mock import MagicMock,patch
from django.test import SimpleTestCase,override_settings
from .tests_education import toolset,row,stream,chunk
from .agent import stream_answer
from .routing import teaching_query
from .knowledge.integration import identity_stamps
from . import sources

class RuntimeTests(SimpleTestCase):
    def test_teaching_does_not_replace_an_unassigned_point_with_the_week(self):
        from .routing import prepare
        tools=toolset();tools.context['_teachingOnly']=True
        with patch.object(tools,'execute') as retrieve:
            result=prepare(tools,[{'role':'user','content':'Explain learning point 999.'}])
        retrieve.assert_not_called()
        self.assertIn('not uniquely verified',result)

    @override_settings(STUDIO_KNOWLEDGE_ALLOW_PAID='1',STUDIO_AI_CONTENT_PROVIDER_ENABLED=True,STUDIO_AI_API_KEY='synthetic-test-key')
    def test_query_embedding_reuses_client_without_closing_generation_transport(self):
        from types import SimpleNamespace as NS
        from .knowledge.provider import OpenAIEmbeddings
        client=MagicMock()
        client.embeddings.create.return_value=NS(model='text-embedding-3-small',
            data=[NS(index=0,embedding=[1.0]+[0.0]*1535)],usage=NS(total_tokens=3))
        embedding=OpenAIEmbeddings(dict(provider='openai',model='text-embedding-3-small',
            dimensions=1536,model_revision='test'),client=client,compact=True)
        vectors,usage=embedding.embed(['What is PMO?'])
        self.assertEqual((len(vectors[0]),usage),(1536,3))
        self.assertNotIn('encoding_format',client.embeddings.create.call_args.kwargs)
        client.close.assert_not_called()
        client.__exit__.assert_not_called()

    def test_teaching_evidence_keeps_each_readings_citation_boundary(self):
        from .agent import history_for
        tools=toolset();tools.context['_teachingOnly']=True
        tools.prepared_evidence={'retrieval':{'status':'searched'},'sources':[
            {'id':'S1','title':'Listening','excerpt':'Listening evidence [1].'},
            {'id':'S2','title':'Dashboards','excerpt':'Dashboard evidence [1].'}]}
        evidence=history_for(tools,[{'role':'user','content':'Compare these readings.'}])[-1]['content']
        self.assertIn('BEGIN SOURCE [S1]',evidence)
        self.assertIn('Listening evidence [1].\nEND SOURCE [S1]',evidence)
        self.assertIn('Dashboard evidence [1].\nEND SOURCE [S2]',evidence)
        followup=history_for(tools,[{'role':'user','content':'What is PMO?'},
            {'role':'assistant','content':'Earlier explanation.'},
            {'role':'user','content':'Could you give a practical example?'}])
        self.assertEqual(followup[-1]['role'],'system')
        self.assertIn('Do not attach any [S...] citations',followup[-1]['content'])

    @override_settings(STUDIO_AI_CONTENT_PROVIDER_ENABLED=True)
    def test_teaching_comparison_summary_and_followup_use_one_stream(self):
        for question in ['Compare listening with dashboards.','Summarize this week\'s learning material.']:
            tools=toolset();tools.context['_teachingOnly']=True
            client=MagicMock();client.with_options.return_value=client
            client.chat.completions.create.return_value=stream([chunk('Supported teaching [S1].'),chunk(finish='stop')])
            with patch.object(sources,'read_rows',return_value=[row(text='This week learning material explains listening and dashboards supporting communication.')]):
                events=list(stream_answer(client,'gpt-5.4-mini',tools,[{'role':'user','content':question}]))
            self.assertEqual(events[-1]['type'],'done')
            self.assertEqual(client.chat.completions.create.call_count,1)
            request=client.chat.completions.create.call_args.kwargs
            self.assertNotIn('tools',request)
            self.assertEqual(request['reasoning_effort'],'low')
        history=[{'role':'user','content':'Compare listening with dashboards.'},{'role':'assistant','content':'Earlier unsupported content.'},
            {'role':'user','content':'Could you give a practical example?'}]
        self.assertEqual(teaching_query(history),history[0]['content'])
        self.assertIsNone(teaching_query([{'role':'user','content':'Where is my KBC Book Reading?'}]))

    def test_file_identities_are_parallel_fresh_and_fail_closed(self):
        class Files:
            active=0;peak=0;calls=0;lock=threading.Lock()
            def stamp(self,source):
                with self.lock:self.active+=1;self.peak=max(self.peak,self.active);self.calls+=1
                time.sleep(.01)
                with self.lock:self.active-=1
                if source['key']=='bad':raise ValueError('Unavailable')
                return 'current'
        files=Files()
        self.assertEqual(identity_stamps(files,['a','b','a','bad']),{'a':'current','b':'current','bad':None})
        self.assertGreater(files.peak,1)
        identity_stamps(files,['a']);self.assertEqual(files.calls,4)

    @override_settings(STUDIO_KNOWLEDGE_MODE='hybrid')
    def test_hybrid_teaching_endpoint_skips_full_plan_and_preserves_stream(self):
        import json
        from django.test import RequestFactory
        from . import views
        from .tests import account
        request=RequestFactory().post('/ai/commercial/7/',json.dumps({
            'selection':{'moduleId':'M1','weekId':'slot:M1:2'},
            'messages':[{'role':'user','content':'Compare listening with dashboards.'}]}),content_type='application/json')
        request._dont_enforce_csrf_checks=True
        client=MagicMock()
        with patch.object(views,'authenticate_request',return_value=account()),patch.object(views,'allowed',return_value=True), \
             patch.object(views,'configured_client',return_value=(client,'mock')),patch.object(views,'resolve') as full, \
             patch('learner_api.studio_ai.teaching_context.resolve_teaching',return_value=dict(toolset().context,_teachingOnly=True)) as teaching, \
             patch.object(views,'stream_answer',return_value=(e for e in [{'type':'delta','text':'Grounded answer.'},{'type':'done','sources':[],'actions':[]}])):
            response=views.chat(request,'commercial',7)
            events=[json.loads(line) for line in b''.join(response.streaming_content).splitlines()]
        teaching.assert_called_once();full.assert_not_called()
        self.assertEqual([e['type'] for e in events],['status','delta','done'])
        client.close.assert_called_once()
