"""Exercise real AI callers with synthetic dependencies, without Django or services."""
import __future__
import ast
import json
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch


BACKEND = Path(__file__).resolve().parents[1]


def functions(path, names, namespace):
    namespace.setdefault('__name__', path.removesuffix('.py').replace('/', '.'))
    namespace.setdefault('__package__', namespace['__name__'].rpartition('.')[0])
    tree = ast.parse((BACKEND / path).read_text(encoding='utf-8-sig'))
    nodes = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in names]
    if {node.name for node in nodes} != set(names):
        raise AssertionError('Expected caller functions were not found.')
    for node in nodes:
        node.decorator_list = []
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(path), 'exec',
                 flags=__future__.annotations.compiler_flag), namespace)
    return namespace


def fake_openai(client):
    module = ModuleType('openai')
    module.OpenAI = lambda *args, **kwargs: client
    module.Timeout = lambda *args, **kwargs: None
    client.__enter__.return_value = client
    context = ModuleType('coach_api.meeting_summary_context')
    context.context_for_calendar_record = lambda _record: {}
    return patch.dict(sys.modules, {'openai': module, 'coach_api.meeting_summary_context': context})


def chat_result(payload):
    return SimpleNamespace(choices=[SimpleNamespace(
        finish_reason='stop', message=SimpleNamespace(content=json.dumps(payload), refusal=None))])


class TranscriptionMigrationTests(unittest.TestCase):
    def namespace(self, model, client):
        return functions('learner_api/reflection_ai.py',
                         {'_transcription_language_options', 'transcribe_reflection'}, {
            'settings': SimpleNamespace(OPENAI_API_KEY='synthetic', OPENAI_TRANSCRIPTION_MODEL=model,
                OPENAI_REFLECTION_MODEL='gpt-6.1-terra', OPENAI_MODERATION_MODEL='omni-moderation-latest'),
            'MAX_AUDIO_BYTES': 15 * 1024 * 1024, 'ALLOWED_CONTENT_TYPES': {'audio/wav'},
            '_openai_client': lambda: client, '_moderation_flagged': lambda *_args: False,
            'REFLECTION_SCHEMA': {}, 'json': json, 'logger': MagicMock(),
            'JsonResponse': lambda payload: payload,
            '_error': lambda message, status, code: {'status': status, 'code': code, 'error': message},
        })

    def request(self):
        audio = SimpleNamespace(name='synthetic.wav', size=100, content_type='audio/wav',
                                seek=lambda *_args: None, read=lambda: b'synthetic audio')
        return SimpleNamespace(FILES={'audio': audio}, POST={})

    def test_current_and_legacy_transcription_requests_preserve_the_ui_contract(self):
        for model in ('gpt-transcribe', 'gpt-4o-mini-transcribe', 'gpt-4o-transcribe'):
            with self.subTest(model=model):
                client = MagicMock()
                client.audio.transcriptions.create.return_value = SimpleNamespace(text='Synthetic learning statement.')
                client.responses.create.return_value = SimpleNamespace(output_text=json.dumps(
                    {'accepted': True, 'clean_text': 'Synthetic learning statement.'}))
                result = self.namespace(model, client)['transcribe_reflection'](self.request())
                options = client.audio.transcriptions.create.call_args.kwargs
                self.assertEqual(options['model'], model)
                if model == 'gpt-transcribe':
                    self.assertNotIn('language', options)
                    self.assertEqual(options['extra_body'], {'languages': ['en']})
                else:
                    self.assertEqual(options['language'], 'en')
                    self.assertNotIn('extra_body', options)
                self.assertEqual(result['text'], 'Synthetic learning statement.')
                self.assertEqual(result['language'], 'en-GB')
                self.assertEqual(result['models']['transcription'], model)
                self.assertEqual(result['models']['review'], 'gpt-6.1-terra')
                self.assertEqual(client.responses.create.call_args.kwargs['model'], 'gpt-6.1-terra')

    def test_failed_audio_call_remains_a_visible_failure(self):
        client = MagicMock()
        client.audio.transcriptions.create.side_effect = RuntimeError('synthetic provider failure')
        result = self.namespace('gpt-transcribe', client)['transcribe_reflection'](self.request())
        self.assertEqual((result['status'], result['code']), (502, 'voice_processing_failed'))
        client.responses.create.assert_not_called()


class ReasoningMigrationTests(unittest.TestCase):
    def assert_reasoning(self, options, model):
        self.assertEqual(options['model'], model)
        self.assertEqual(options['response_format'], {'type': 'json_object'})
        self.assertIn('max_completion_tokens', options)
        self.assertNotIn('max_tokens', options)
        self.assertNotIn('temperature', options)
        if model.startswith(('gpt-5', 'gpt-6')):
            self.assertEqual(options['reasoning_effort'], 'low')
        else:
            self.assertNotIn('reasoning_effort', options)

    def test_meeting_summary_retains_low_reasoning_and_budget_on_the_new_model(self):
        for model in ('gpt-6.1-terra', 'gpt-5-mini', 'gpt-4o-mini'):
            with self.subTest(model=model):
                client = MagicMock()
                client.chat.completions.create.return_value = chat_result({
                    'title': 'Synthetic review', 'overview': 'Synthetic recap.', 'agreedTargets': [],
                    'strengths': [], 'developmentAreas': [], 'previousTargets': [], 'support': [], 'actions': []})
                namespace = functions('coach_api/views.py', {'openai_meeting_summary'}, {
                    'settings': SimpleNamespace(OPENAI_API_KEY='synthetic'), 'json': json,
                    'COACH_MEETING_SUMMARY_MODEL': model,
                    'resolve_review_display_title': lambda *_args: 'Meeting',
                    'clean_text': lambda value: str(value or '').strip(),
                    'meeting_summary_transcript_excerpt': lambda text: (text, False),
                    'normalize_meeting_summary_payload': lambda payload, _kind: payload,
                })
                record = SimpleNamespace(event_type='mcr', review_template_id='synthetic',
                                         learner_name='Synthetic Learner', owner_name='Synthetic Coach')
                with fake_openai(client):
                    result, returned_model = namespace['openai_meeting_summary'](record, 'Synthetic transcript.')
                self.assertEqual((result['overview'], returned_model), ('Synthetic recap.', model))
                options = client.chat.completions.create.call_args.kwargs
                self.assert_reasoning(options, model)
                self.assertEqual(options['max_completion_tokens'], 4000)

    def test_evidence_classification_keeps_its_request_and_result_contract(self):
        for model in ('gpt-6.1-terra', 'gpt-5-mini', 'gpt-4o-mini'):
            with self.subTest(model=model):
                client = MagicMock()
                client.chat.completions.create.return_value = chat_result(
                    {'category': 'other', 'confidence': 0.8, 'matches_slot': True, 'reason': 'Synthetic.'})
                namespace = functions('audit_api/evidence_classifier.py', {'_llm_classify'},
                                      {'json': json, '_PROMPT': 'Synthetic policy.', 'CATEGORIES': {'other'}})
                result = namespace['_llm_classify'](client, model, 'Synthetic slot', 'synthetic.txt', 'Synthetic text.')
                self.assertEqual(result, ('other', 0.8, True, 'Synthetic.'))
                self.assert_reasoning(client.chat.completions.create.call_args.kwargs, model)

    def test_recording_quality_retains_verified_output_and_new_model_metadata(self):
        for model in ('gpt-6.1-terra', 'gpt-5-mini', 'gpt-4o-mini'):
            with self.subTest(model=model):
                client = MagicMock()
                client.chat.completions.create.return_value = chat_result({'types': [], 'uncertainty': 'Synthetic.'})
                namespace = functions('coach_api/recordings_quality.py', {'analyse', 'validate_suggestion'},
                                      {'json': json, 'settings': SimpleNamespace(OPENAI_API_KEY='synthetic')})
                analysis = {'model': model, 'title': 'Synthetic meeting', 'transcript': 'Synthetic transcript.',
                            'references': [], 'sampled': False, 'unlinkedTranscriptExcluded': False}
                with fake_openai(client):
                    result = namespace['analyse'](analysis)
                self.assertEqual(result['model'], model)
                self.assertTrue(result['reviewOnly'])
                self.assert_reasoning(client.chat.completions.create.call_args.kwargs, model)


if __name__ == '__main__':
    unittest.main()
