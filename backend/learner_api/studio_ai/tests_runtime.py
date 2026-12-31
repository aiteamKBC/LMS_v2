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
    def setUp(self):
        self.enterContext(patch('learner_api.studio_eligibility.require_studio_module', return_value='M1'))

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

    def test_long_evidence_repeats_its_own_identity_without_changing_source_text(self):
        from .agent import labelled_excerpt
        for sid in ('S2','S4'):
            text=' '.join(f'The synthetic observation number {i} has its own conditions.' for i in range(60))
            source={'id':sid,'excerpt':text,'reference':'PDF page 9'}
            marker='\nEVIDENCE CONTINUED FROM ['+sid+'] ONLY\n'
            rendered=labelled_excerpt(source)
            self.assertIn(marker,rendered)
            self.assertEqual(' '.join(rendered.replace(marker,' ').split()),' '.join(text.split()))
            self.assertEqual(source['excerpt'],text)
            self.assertEqual(source['reference'],'PDF page 9')

    def test_invented_quote_is_not_emitted_and_gets_one_bounded_retry(self):
        from .agent import Turn,generate_answer
        from .provider import ProviderUnavailable
        for repaired in (True,False):
            with self.subTest(repaired=repaired):
                tools=toolset();tools.context['_teachingOnly']=True
                tools.prepared_evidence={'sources':[{'id':'S1','title':'Synthetic authority',
                    'excerpt':'Control remains with the named owner.'}]}
                tools.retriever.citations={'S1':{'reference':'PDF page 9'}}
                invalid='The source says “Everyone automatically receives approval.” [S1]'
                valid='The source says “Control remains with the named owner.” [S1]'
                client=MagicMock();client.with_options.return_value=client
                client.chat.completions.create.side_effect=[
                    stream([chunk(invalid),chunk(finish='stop')]),
                    stream([chunk(valid if repaired else invalid),chunk(finish='stop')])]
                events=[];turn=Turn(tools,[{'role':'user','content':'Who controls the decision?'}])
                if repaired:
                    events=list(generate_answer(client,'gpt-5.4-mini',turn))
                    self.assertEqual(events[-1]['metrics']['providerRequests'],2)
                    self.assertEqual(''.join(e.get('text','') for e in events),valid)
                else:
                    events=list(generate_answer(client,'gpt-5.4-mini',turn))
                    self.assertTrue(turn.quotation_abstained)
                    self.assertEqual(events[-1]['sources'],[])
                    self.assertEqual(''.join(e.get('text','') for e in events),
                        "I couldn't verify a source-supported answer against the retrieved passages.")
                self.assertEqual(client.chat.completions.create.call_count,2)
                self.assertNotIn('automatically receives',str(events))
                repair_evidence=client.chat.completions.create.call_args.kwargs['messages'][-2]
                self.assertEqual(repair_evidence['role'],'user')
                self.assertIn('Control remains with the named owner.',repair_evidence['content'])
                self.assertNotIn('Everyone automatically receives approval',repair_evidence['content'])

    def test_exact_quote_must_belong_to_its_cited_page(self):
        from .agent import Turn
        tools=toolset();tools.context['_teachingOnly']=True
        tools.prepared_evidence={'sources':[
            {'id':'S1','title':'First reading','excerpt':'The review records observations.'},
            {'id':'S2','title':'Second reading','excerpt':'The owner approves the change.'}]}
        tools.retriever.citations={'S1':{'reference':'PDF page 3'},'S2':{'reference':'PDF page 8'}}
        turn=Turn(tools,[])
        self.assertIsNone(turn.accept_draft('“The owner approves the change.” [S1]'))
        self.assertEqual(turn.text,'')
        self.assertEqual(turn.cited,set())
        self.assertEqual(turn.accept_draft('“The owner approves the change.” [S2]'),
            '“The owner approves the change.” [S2]')
        self.assertEqual(turn.done()['sources'][0]['reference'],'PDF page 8')
        tools.prepared_evidence['sources'][0]['excerpt']='The observed count was 118 and the allowance was 40,000.'
        turn=Turn(tools,[])
        self.assertIsNone(turn.accept_draft('The count was “18”. [S1]'))
        self.assertIsNone(turn.accept_draft('The allowance was “40”. [S1]'))
        tools.prepared_evidence['sources'][0]['reference']='PDF page 3'
        self.assertEqual(turn.accept_draft('See “PDF page 3”. [S1]'),'See “PDF page 3”. [S1]')
        turn=Turn(tools,[{'role':'user','content':'Could you give a practical example?'}])
        example='Hypothetical example: a colleague says “Please check the new drawing.”'
        self.assertEqual(turn.accept_draft(example),example)

    async def test_async_teaching_holds_unverified_text_until_the_retry_succeeds(self):
        from unittest.mock import AsyncMock
        from .agent import stream_answer_async
        tools=toolset();tools.context['_teachingOnly']=True
        tools.prepared_evidence={'sources':[{'id':'S1','title':'Synthetic approval',
            'excerpt':'The named owner records the decision.'}]}
        tools.retriever.citations={'S1':{'reference':'PDF page 4'}}
        def async_stream(text):
            result=MagicMock();result.__aenter__=AsyncMock(return_value=result)
            result.__aexit__=AsyncMock(return_value=False)
            async def iterate():
                yield chunk(text)
                yield chunk(finish='stop')
            result.__aiter__.side_effect=iterate
            return result
        client=MagicMock()
        client.chat.completions.create=AsyncMock(side_effect=[
            async_stream("'Approval is automatic.' [S1]"),
            async_stream('‘The named owner records the decision.’ [S1]')])
        with patch('learner_api.studio_ai.agent.prepare',return_value=None):
            events=[event async for event in stream_answer_async(client,'gpt-5.4-mini',tools,
                [{'role':'user','content':'Who records the decision?'}])]
        self.assertEqual(client.chat.completions.create.await_count,2)
        self.assertNotIn('automatic',str(events))
        self.assertEqual(events[-1]['sources'][0]['reference'],'PDF page 4')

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
            # Grounded teaching keeps one request, with room to check every
            # requested part and its supporting citation before answering.
            self.assertEqual(request['reasoning_effort'],'medium')
            self.assertEqual(request['max_completion_tokens'],2048)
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
