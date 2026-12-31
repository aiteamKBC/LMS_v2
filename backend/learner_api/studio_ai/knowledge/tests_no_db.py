"""Network-denied provider/dispatch and deterministic-capability regressions."""
from types import SimpleNamespace as NS
from unittest.mock import MagicMock, patch
from django.test import SimpleTestCase, override_settings, RequestFactory
from .integration import HybridRetriever
from .provider import OpenAIEmbeddings, ProviderDisabled
from .text import validate_scope
from ..tests import toolset
from ..agent import stream_answer


class Boundaries(SimpleTestCase):
    def test_large_extraction_hashes_the_file_once_and_preserves_occurrence_identity(self):
        from . import extraction
        from .text import digest, canonical
        raw=('Synthetic curriculum teaching passage. '*500).encode()
        scope={'spans':[dict(section='readingContent',char_start=0,char_end=len(raw))]}
        with patch.object(extraction,'digest',wraps=digest) as hashed:
            rows,_=extraction.extract(raw,{'resolver':'inline','field':'readingContent','value':raw.decode()},scope,b'recipe')
        self.assertGreater(len(rows),1)
        self.assertEqual(sum(c.args[0] is raw for c in hashed.call_args_list),1)
        for row in rows:
            section={k:row[k] for k in ('section_path','page_start','page_end','locator_kind','printed_label')}
            self.assertEqual(row['stable_occurrence_sha256'],digest(canonical([digest(raw).hex(),
                b'recipe'.hex(),section,row['char_start'],row['char_end'],row['text_sha256'].hex()])))

    def test_text_only_pdf_extraction_preserves_text_and_visual_gap_status(self):
        import fitz
        from knowledge_base.extract import extract_page
        from .extraction import sections
        from .text import normalize
        pixmap = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 2, 2), False)
        pixmap.clear_with(255)
        with fitz.open() as document:
            page = document.new_page()
            page.insert_text((40, 40), 'Synthetic complete definition.')
            page.insert_image(fitz.Rect(40, 80, 60, 100), stream=pixmap.tobytes('png'))
            document.new_page().insert_image(fitz.Rect(40, 80, 60, 100), stream=pixmap.tobytes('png'))
            document.new_page()
            expected = [extract_page(document[n], n+1) for n in range(3)]
            raw = document.tobytes()
        actual = list(sections(raw, {'resolver':'curriculum_upload','key':'synthetic.pdf'},
            {'spans':[dict(section='pdf',page_start=1,page_end=3,char_start=0,char_end=500)]}))
        self.assertEqual([p['status'] for p in actual], ['text','image_only','blank'])
        self.assertEqual([(p['text'],p['printed_label']) for p in actual],
            [(normalize(p.text),p.printed_label) for p in expected])

    def test_named_case_scope_preserves_comparisons_and_ambiguity(self):
        from .integration import named_case_activities
        rows = {'case': {'title': 'Week 13 - The Room Divided'},
            'chapter': {'title': 'Stakeholder engagement'}}
        self.assertEqual(list(named_case_activities('What does The Room Divided case illustrate?', rows)), ['case'])
        displayed = {**rows, 'case': {'title': 'Reading — Week 13 - The Room Divided'}}
        self.assertEqual(list(named_case_activities('What does The Room Divided case illustrate?', displayed)), ['case'])
        canonical = {**rows, 'case': {'title': 'Reading \u00b7 Week 13 - The Room Divided'}}
        self.assertEqual(list(named_case_activities('What does The Room Divided case illustrate?', canonical)), ['case'])
        self.assertEqual(named_case_activities('Compare The Room Divided case with stakeholder engagement.', displayed), displayed)
        self.assertEqual(named_case_activities('Compare The Room Divided case with stakeholder engagement.', rows), rows)
        self.assertEqual(named_case_activities('Explain an unfamiliar case.', rows), rows)
        ambiguous = {**rows, 'duplicate': rows['case']}
        # Retain both matching resources without reopening an unrelated chapter.
        self.assertEqual(named_case_activities('Explain The Room Divided case.', ambiguous),
            {key: ambiguous[key] for key in ('case','duplicate')})
        self.assertEqual(named_case_activities('Explain The Room Divided case.', {}), {})

    def test_expansion_does_not_bridge_an_unapproved_character_gap(self):
        from .search import expand_context
        def part(start,text):
            return dict(char_start=start,char_end=start+len(text),text=text,section_path='readingContent',page_start=None,page_end=None)
        before=part(0,'Separate approved paragraph.')
        anchor=part(100,'Boundary fragment. PMO coordinates governance.')
        row={**anchor,'scope_manifest':{'spans':[dict(section='readingContent',char_start=0,char_end=30),
            dict(section='readingContent',char_start=100,char_end=200)]},'context_parts':[before,anchor], 'section_complete':True}
        expanded=expand_context(row)
        self.assertEqual(expanded['text'],'PMO coordinates governance.')
        self.assertFalse(expanded['context_complete'])

    def test_expanded_evidence_fits_token_budget_without_losing_source_text(self):
        from ..agent import Turn
        actual=toolset()
        excerpt='Project Management Office coordinates governance. '*100
        actual.prepared_evidence={'sources':[dict(id='S1',excerpt=excerpt,contextComplete=True)]}
        turn=Turn(actual,[dict(role='user',content='What is PMO?')])
        request=turn.request('mock',0)
        self.assertIn(excerpt,request['messages'][-1]['content'])
        self.assertLess(turn.input_bound,16000)
        self.assertNotIn('reasoning_effort',request)
        self.assertEqual(Turn(actual,[]).request('gpt-5.4-mini',0)['reasoning_effort'],'medium')
        with patch('learner_api.studio_ai.knowledge.text.tokens',side_effect=RuntimeError('missing local tokenizer')):
            self.assertTrue(Turn(toolset(),[]).request('mock',0))

    @override_settings(STUDIO_KNOWLEDGE_MODE='hybrid')
    def test_platform_navigation_and_screen_guidance_remain_zero_provider_calls(self):
        # These are existing registry features, not new catch-all routing intents.
        for question in ('Where is the Reading Room?', 'How do I use Page Time?', 'How do I switch week?'):
            with self.subTest(question=question),patch.object(HybridRetriever,'search',side_effect=AssertionError('Guidance must not retrieve')),patch.object(OpenAIEmbeddings,'embed',side_effect=AssertionError('No guidance embeddings')):
                client=MagicMock()
                client.chat.completions.create.side_effect=AssertionError('No guidance chat calls')
                events=list(stream_answer(client,'gpt-5.4-mini',toolset(),[{'role':'user','content':question}]))
                self.assertEqual(events[-1]['metrics']['providerRequests'],0)
                client.chat.completions.create.assert_not_called()

    @override_settings(STUDIO_KNOWLEDGE_MODE='hybrid')
    def test_canonical_learner_statistics_remain_zero_provider_calls(self):
        from .. import intelligence
        from ..tests_intelligence import OWNER, ACCOUNT, canonical_fixture
        with patch.object(intelligence.canonical,'require_profile',return_value=OWNER),patch.object(intelligence.canonical,'metrics',return_value=canonical_fixture()),patch.object(HybridRetriever,'search',side_effect=AssertionError('No facts retrieval')),patch.object(OpenAIEmbeddings,'embed',side_effect=AssertionError('No facts embeddings')):
            events=intelligence.answer(RequestFactory().get('/synthetic'),ACCOUNT,'commercial',7,None,[{'role':'user','content':'What are my progress, hours and KSB achievements?'}])
        self.assertEqual(events[-1]['metrics']['providerRequests'],0)

    @override_settings(STUDIO_KNOWLEDGE_MODE='invalid')
    def test_invalid_optional_mode_does_not_break_guidance(self):
        tools=toolset()
        result=tools.retriever.search('risk')
        self.assertEqual(result['retrieval']['status'],'unavailable')
        client=MagicMock()
        events=list(stream_answer(client,'gpt-5.4-mini',tools,[{'role':'user','content':'Where is the Reading Room?'}]))
        self.assertEqual(events[-1]['metrics']['providerRequests'],0)

    @override_settings(STUDIO_KNOWLEDGE_ALLOW_PAID=True,STUDIO_AI_CONTENT_PROVIDER_ENABLED=True,STUDIO_AI_API_KEY='synthetic-key')
    def test_small_model_dimensions_batch_and_response_order_with_mocked_sdk(self):
        for dimensions in (256,512,1024,1536):
            provider=OpenAIEmbeddings(dict(provider='openai',model='text-embedding-3-small',dimensions=dimensions,model_revision='fixture'))
            first=[1.0]+[0.0]*(dimensions-1);second=[0.0,1.0]+[0.0]*(dimensions-2)
            response=NS(model=provider.model,data=[NS(index=1,embedding=second),NS(index=0,embedding=first)],usage=NS(total_tokens=2))
            with patch('openai.OpenAI') as sdk:
                sdk.return_value.__enter__.return_value.embeddings.create.return_value=response
                vectors,usage=provider.embed(['risk','people'])
            self.assertEqual(vectors,[first,second]);self.assertEqual(usage,2)
            self.assertEqual(sdk.call_args.kwargs['max_retries'],0)
            self.assertEqual(sdk.return_value.__enter__.return_value.embeddings.create.call_args.kwargs,
                dict(model='text-embedding-3-small',dimensions=dimensions,encoding_format='float',input=['risk','people']))

    @override_settings(STUDIO_KNOWLEDGE_ALLOW_PAID=False,STUDIO_AI_CONTENT_PROVIDER_ENABLED=True)
    def test_embedding_gate_precedes_sdk_and_rejects_invalid_profile(self):
        with patch('openai.OpenAI') as sdk:
            with self.assertRaises(ProviderDisabled):
                OpenAIEmbeddings(dict(provider='openai',model='text-embedding-3-small',dimensions=1536,model_revision='test')).embed(['risk'])
            sdk.assert_not_called()
        with self.assertRaises(ValueError):
            OpenAIEmbeddings(dict(provider='mock',model='mock-concepts',dimensions=256,model_revision='test'))

    @override_settings(STUDIO_KNOWLEDGE_ALLOW_PAID=True,STUDIO_AI_CONTENT_PROVIDER_ENABLED=True,STUDIO_AI_API_KEY='synthetic-key')
    def test_malformed_provider_response_is_not_persistable_success(self):
        provider=OpenAIEmbeddings(dict(provider='openai',model='text-embedding-3-small',dimensions=256,model_revision='test'))
        for response in (NS(model=provider.model,data=[],usage=NS(total_tokens=0)),
                NS(model='wrong',data=[NS(index=0,embedding=[1.0]+[0.0]*255)],usage=NS(total_tokens=1)),
                NS(model=provider.model,data=[NS(index=0,embedding=[0.0]*256)],usage=NS(total_tokens=1))):
            with patch('openai.OpenAI') as sdk,self.assertRaises(ValueError):
                sdk.return_value.__enter__.return_value.embeddings.create.return_value=response
                provider.embed(['risk'])

    def test_page_manifest_requires_explicit_valid_intervals(self):
        for scope in ({},{'spans':[]},{'spans':[dict(section='pdf',char_start=0,char_end=5)]},
                {'spans':[dict(section='pdf',char_start=True,char_end=5,page_start=1,page_end=1)]},
                {'spans':[dict(section='pdf',char_start=0,char_end=5,page_start=2,page_end=1)]}):
            with self.subTest(scope=scope),self.assertRaises(ValueError):validate_scope(scope,file=True)

    def test_legacy_fallback_cannot_read_withheld_document(self):
        from .. import sources
        from .catalog import withheld
        with patch('learner_api.studio_ai.knowledge.text.digest',return_value=bytes.fromhex(next(iter(withheld())))),patch.object(sources,'read_upload') as read:
            sections,gaps=sources.sections(dict(type='reading',title='Synthetic',settings={'resourceUrl':'/curriculum_api/curriculum/uploads/synthetic.pdf'}))
        self.assertEqual(gaps,['withheld_document']);read.assert_not_called()

    def test_worker_dispatch_does_not_start_staff_provider_for_studio_options(self):
        from knowledge_base.management.commands.process_knowledge_jobs import Command
        from django.core.management.base import CommandError
        with patch('knowledge_base.management.commands.process_knowledge_jobs.get_embedding_provider') as provider:
            with self.assertRaises(CommandError):Command().handle(studio=False,studio_module=['M1'])
            with patch('learner_api.studio_ai.knowledge.worker.run') as worker:
                Command().handle(studio=True,studio_module=['M1'])
                worker.assert_called_once()
            provider.assert_not_called()

    def test_native_embedded_pdf_reuses_verified_resolver_and_rejects_bad_bytes(self):
        from .catalog import storage_path
        from .extraction import NativeFiles, NeedsReview
        from .text import digest
        from curriculum_api import upload_storage
        from learner_api.reading_document_identity import verified_pdf_version
        url='/curriculum_api/curriculum/uploads/synthetic.pdf'
        raw=b'%PDF-synthetic-complete-identity-fixture'
        source=dict(key=storage_path(url),embedded=True,expected=[digest(raw).hex()],reading={
            'contentHtml':f'<iframe src="{url}"></iframe>','notebookSourceFiles':[dict(url=url,sha256=digest(raw).hex())]})
        def opened(*args,**kwargs):return iter([raw]),len(raw),'application/pdf'
        with patch.object(upload_storage,'content_stamp',return_value='fixture:1'),patch.object(upload_storage,'open_stream',side_effect=opened),patch('learner_api.reading_document_identity.verified_pdf_version',wraps=verified_pdf_version) as verified:
            self.assertEqual(NativeFiles().read(source),raw)
            verified.assert_called_once_with(source['reading'],url)
        plain=dict(source,embedded=False,expected=['0'*64])
        with patch.object(upload_storage,'content_stamp',return_value='fixture:1'),patch.object(upload_storage,'open_stream',side_effect=opened),self.assertRaisesRegex(NeedsReview,'checksum_mismatch'):
            NativeFiles().read(plain)
        with patch.object(upload_storage,'content_stamp',return_value='fixture:1'),patch.object(upload_storage,'open_stream',return_value=(iter([raw]),len(raw)+1,'application/pdf')),self.assertRaisesRegex(NeedsReview,'incomplete_document'):
            NativeFiles().read(dict(plain,expected=[]))
