"""Content-versus-navigation regression, including the reported verbatim turn."""
import json
from pathlib import Path
from unittest.mock import MagicMock, patch
from django.test import SimpleTestCase, RequestFactory, override_settings
from . import intelligence, views, sources
from .content_question import is_content_question
from .routing import educational_query, platform_features
from .tests import account, toolset
from .tests_content import row, stream, chunk

CASES = json.loads((Path(__file__).resolve().parents[3] /
    'frontend/src/features/studio/ai/contentQuestionCases.json').read_text(encoding='utf-8'))


class ContentRoutingTests(SimpleTestCase):
    def test_shared_teaching_examples_do_not_load_private_facts(self):
        for text in CASES['teaching']:
            with self.subTest(text=text):
                self.assertTrue(is_content_question(text))
                self.assertEqual(intelligence.intents(text), [])
                self.assertEqual(platform_features(text), [])
                self.assertEqual(educational_query([{'role': 'user', 'content': text}]), text)
                with patch.object(intelligence, 'Reader') as reader:
                    self.assertIsNone(intelligence.answer(None, account(), 'commercial', 7, None,
                        [{'role': 'user', 'content': text}]))
                reader.assert_not_called()

    def test_personal_mixed_and_navigation_requests_retain_existing_routes(self):
        for text in CASES['personal'] + CASES['navigation']:
            with self.subTest(text=text):
                self.assertFalse(is_content_question(text))
                if text in CASES['personal']:
                    self.assertTrue(intelligence.intents(text))

    @override_settings(STUDIO_KNOWLEDGE_MODE='legacy', STUDIO_AI_CONTENT_PROVIDER_ENABLED=True)
    def test_endpoint_retrieves_before_generation_and_returns_citations_for_both_kinds(self):
        text = CASES['teaching'][0]
        for kind in ('commercial', 'apprenticeship'):
            with self.subTest(kind=kind):
                tools = toolset(kind)
                selection = {key: tools.context[key] for key in ('moduleId', 'weekId')}
                client = MagicMock(); client.with_options.return_value = client
                evidence = 'Synthetic case: silence may reflect workload, confusion or concern. Check understanding.'
                def respond(**request):
                    self.assertIn(evidence, json.dumps(request['messages']))
                    self.assertNotIn('tools', request)
                    self.assertFalse(request['store'])
                    self.assertNotIn('PRIVATE FACT', json.dumps(request['messages']))
                    return stream([chunk('The synthetic case describes three possibilities [S1].'), chunk(finish='stop')])
                client.chat.completions.create.side_effect = respond
                request = RequestFactory().post('/ai/', json.dumps({'selection': selection, 'messages': [
                    {'role': 'user', 'content': 'What are my hours?'},
                    {'role': 'assistant', 'content': 'PRIVATE FACT'},
                    {'role': 'user', 'content': text}]}), content_type='application/json')
                request._dont_enforce_csrf_checks = True
                with patch.object(views, 'authenticate_request', return_value=account()), \
                     patch.object(views, 'allowed', return_value=True), \
                     patch('learner_api.studio_eligibility.require_studio_module', return_value='M1') as gate, \
                     patch.object(views, 'configured_client', return_value=(client, 'scripted-provider')), \
                     patch.object(views, 'resolve', return_value=tools.context), \
                     patch.object(sources, 'read_rows', return_value=[row(text=evidence)]) as read, \
                     patch.object(intelligence, 'Reader') as facts:
                    response = views.chat(request, kind, 7)
                    events = [json.loads(line) for line in b''.join(response.streaming_content).splitlines()]
                gate.assert_not_called()  # Preserve dev access; context still checks assignment ownership.
                facts.assert_not_called(); read.assert_called_once()
                client.chat.completions.create.assert_called_once()
                done = events[-1]
                self.assertEqual(done['type'], 'done')
                self.assertEqual(done['sources'][0]['componentId'], 'reading')
                self.assertEqual(done['sources'][0]['weekId'], selection['weekId'])
                self.assertNotIn('Suggested next activity', json.dumps(events))
                self.assertFalse(done.get('privateFacts', False))
