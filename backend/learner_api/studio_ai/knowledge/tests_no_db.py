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
