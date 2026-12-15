"""The learner app's spoken quiz answers, isolated from Django, the cache and OpenAI."""
import ast
import time
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

ROOT = Path(__file__).parent
MODULE = 'voice_answer.py'
CONSTANTS = {'UK', 'MAX_AUDIO_BYTES', 'DAILY_LIMIT', 'ALLOWED_CONTENT_TYPES', 'CONTEXTS',
             'MAX_EXPECTED_WORDS', 'MAX_EXPECTED_WORD_CHARS'}


class FakeCache:
    def __init__(self, broken=False):
        self.values, self.broken = {}, broken

    def add(self, key, value, timeout=None):
        if self.broken:
            raise ConnectionError('synthetic cache outage')
        self.values.setdefault(key, value)

    def incr(self, key):
        self.values[key] += 1
        return self.values[key]


def load(client, cache=None, api_key='synthetic'):
    """The module's own functions and constants, with stand-ins for Django."""
    tree = ast.parse((ROOT / MODULE).read_text(encoding='utf-8'))
    body = []
    for node in tree.body:
        if isinstance(node, ast.FunctionDef):
            node.decorator_list = []
            body.append(node)
        elif isinstance(node, ast.Assign) and {t.id for t in node.targets if isinstance(t, ast.Name)} & CONSTANTS:
            body.append(node)
    scope = {
        'ZoneInfo': ZoneInfo, 'datetime': datetime, 'time': time, 'logger': MagicMock(),
        'cache': cache or FakeCache(),
        'settings': SimpleNamespace(OPENAI_API_KEY=api_key, OPENAI_TRANSCRIPTION_MODEL='gpt-transcribe'),
        '_openai_client': lambda: client,
        '_transcription_language_options': lambda model: {'extra_body': {'languages': ['en']}},
        'JsonResponse': lambda payload: {'status': 200, **payload},
        '_error': lambda message, status, code: {'status': status, 'code': code, 'error': message},
    }
    exec(compile(ast.Module(body=body, type_ignores=[]), MODULE, 'exec'), scope)
    return scope


def request(size=3000, content_type='audio/mp4', expected='option A, option B, option C', account=7, audio=True):
    upload = SimpleNamespace(name='answer.m4a', size=size, content_type=content_type,
                             seek=lambda *_args: None, read=lambda: b'synthetic audio')
    return SimpleNamespace(FILES={'audio': upload} if audio else {},
                           POST={'expected': expected, 'context': 'quiz_answer'},
                           login_account=SimpleNamespace(id=account) if account is not None else None)


def openai(text='Option B.'):
    client = MagicMock()
    client.audio.transcriptions.create.return_value = SimpleNamespace(text=text)
    return client


class VoiceAnswerTests(unittest.TestCase):
    def test_a_short_answer_comes_back_as_text_from_one_transcription_call(self):
        client = openai('  Option   B. ')
        result = load(client)['transcribe_voice_answer'](request())
        self.assertEqual(result, {'status': 200, 'text': 'Option B.', 'language': 'en-GB'})
        options = client.audio.transcriptions.create.call_args.kwargs
        self.assertEqual(options['model'], 'gpt-transcribe')
        self.assertIn('Expected words: option A, option B, option C.', options['prompt'])
        # One call only: no moderation, no reflection review.
        client.moderations.create.assert_not_called()
        client.responses.create.assert_not_called()

    def test_recordings_the_endpoint_refuses_cost_nothing(self):
        cases = [
            (dict(audio=False), 400, 'missing_audio'),
            (dict(size=0), 400, 'empty_audio'),
            (dict(size=400 * 1024 + 1), 413, 'audio_too_large'),
            (dict(content_type='video/mp4'), 415, 'unsupported_audio'),
            (dict(account=None), 401, 'unauthenticated'),
        ]
        for kwargs, status, code in cases:
            with self.subTest(code=code):
                client = openai()
                result = load(client)['transcribe_voice_answer'](request(**kwargs))
                self.assertEqual((result['status'], result['code']), (status, code))
                client.audio.transcriptions.create.assert_not_called()

    def test_not_configured_and_silence_are_clear(self):
        result = load(openai(), api_key='')['transcribe_voice_answer'](request())
        self.assertEqual((result['status'], result['code']), (503, 'openai_not_configured'))
        result = load(openai('  '))['transcribe_voice_answer'](request())
        self.assertEqual((result['status'], result['code']), (422, 'no_speech'))

    def test_a_provider_failure_is_a_visible_failure(self):
        client = openai()
        client.audio.transcriptions.create.side_effect = RuntimeError('synthetic provider failure')
        result = load(client)['transcribe_voice_answer'](request())
        self.assertEqual((result['status'], result['code']), (502, 'voice_processing_failed'))

    def test_two_hundred_answers_a_day_per_account_then_429(self):
        cache = FakeCache()
        scope = load(openai(), cache)
        for _ in range(200):
            self.assertEqual(scope['transcribe_voice_answer'](request())['status'], 200)
        refused = scope['transcribe_voice_answer'](request())
        self.assertEqual((refused['status'], refused['code']), (429, 'voice_limit_reached'))
        # Another learner is counted apart.
        self.assertEqual(scope['transcribe_voice_answer'](request(account=8))['status'], 200)

    def test_the_day_is_the_uk_day(self):
        scope = load(openai())
        before = datetime(2026, 6, 1, 22, 30, tzinfo=ZoneInfo('UTC')).timestamp()  # 23:30 in London
        after = datetime(2026, 6, 1, 23, 30, tzinfo=ZoneInfo('UTC')).timestamp()  # 00:30 next day
        self.assertEqual(scope['daily_key']('a7', before), 'voice-answer:a7:20260601')
        self.assertEqual(scope['daily_key']('a7', after), 'voice-answer:a7:20260602')

    def test_a_cache_outage_never_stops_a_quiz(self):
        result = load(openai(), FakeCache(broken=True))['transcribe_voice_answer'](request())
        self.assertEqual(result['status'], 200)

    def test_expected_words_are_short_printable_and_few(self):
        words = load(openai())['expected_words']
        self.assertEqual(words(' option A ,option  B,, yes, option A '), ['option A', 'option B', 'yes'])
        self.assertEqual(words(None), [])
        self.assertEqual(words('x' * 81 + ', ok\x07, fine'), ['fine'])
        self.assertEqual(len(words(','.join(f'w{i}' for i in range(50)))), 30)


if __name__ == '__main__':
    unittest.main()
