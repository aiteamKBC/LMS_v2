"""The learner app's live listening: a short-lived OpenAI secret, isolated from Django and OpenAI."""
import ast
import hashlib
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

ROOT = Path(__file__).parent
MODULE = 'voice_live.py'
CONSTANTS = {'DEFAULT_MODEL', 'SECRET_SECONDS', 'SAMPLE_RATE'}


def load(client, api_key='synthetic', model=''):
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
        'hashlib': hashlib, 'logger': MagicMock(),
        'settings': SimpleNamespace(OPENAI_API_KEY=api_key, OPENAI_LIVE_TRANSCRIPTION_MODEL=model),
        '_openai_client': lambda: client,
        'expected_words': lambda value: [w.strip() for w in str(value or '').split(',') if w.strip()],
        'JsonResponse': lambda payload: {'status': 200, **payload},
        '_error': lambda message, status, code: {'status': status, 'code': code, 'error': message},
    }
    exec(compile(ast.Module(body=body, type_ignores=[]), MODULE, 'exec'), scope)
    return scope


def request(expected='Alpha, Bravo, start', account=7):
    return SimpleNamespace(POST={'expected': expected},
                           login_account=SimpleNamespace(id=account) if account is not None else None)


def openai(value='ek_synthetic', expires_at=1_800_000_000):
    client = MagicMock()
    client.realtime.client_secrets.create.return_value = SimpleNamespace(value=value, expires_at=expires_at)
    return client


class VoiceLiveTests(unittest.TestCase):
    def test_a_short_lived_secret_for_one_transcription_session(self):
        client = openai()
        result = load(client)['live_session'](request())
        self.assertEqual(result['status'], 200)
        self.assertEqual(result['secret'], 'ek_synthetic')
        self.assertEqual(result['expiresAt'], 1_800_000_000)
        self.assertEqual(result['model'], 'gpt-live-transcribe')
        self.assertEqual(result['sampleRate'], 24000)
        self.assertEqual(result['Cache-Control'], 'no-store')
        options = client.realtime.client_secrets.create.call_args.kwargs
        session = options['session']
        self.assertEqual(session['type'], 'transcription')
        self.assertEqual(session['audio']['input']['format'], {'type': 'audio/pcm', 'rate': 24000})
        self.assertEqual(session['audio']['input']['transcription'],
                         {'model': 'gpt-live-transcribe', 'language': 'en', 'keywords': ['Alpha', 'Bravo', 'start']})
        self.assertEqual(options['expires_after'], {'anchor': 'created_at', 'seconds': 60})

    def test_openai_is_told_who_by_a_hash_only(self):
        client = openai()
        load(client)['live_session'](request(account=42))
        header = client.realtime.client_secrets.create.call_args.kwargs['extra_headers']['OpenAI-Safety-Identifier']
        self.assertEqual(header, hashlib.sha256(b'kbc-learner-42').hexdigest())

    def test_no_expected_words_no_keywords(self):
        client = openai()
        load(client)['live_session'](request(expected=''))
        transcription = client.realtime.client_secrets.create.call_args.kwargs['session']['audio']['input']['transcription']
        self.assertNotIn('keywords', transcription)

    def test_the_model_can_be_set_on_the_server(self):
        client = openai()
        result = load(client, model='gpt-realtime-whisper')['live_session'](request())
        self.assertEqual(result['model'], 'gpt-realtime-whisper')

    def test_signed_out_gets_nothing_and_costs_nothing(self):
        client = openai()
        result = load(client)['live_session'](request(account=None))
        self.assertEqual(result['status'], 401)
        client.realtime.client_secrets.create.assert_not_called()

    def test_not_configured(self):
        client = openai()
        self.assertEqual(load(client, api_key='')['live_session'](request())['code'], 'openai_not_configured')
        self.assertEqual(load(None)['live_session'](request())['code'], 'openai_package_missing')

    def test_openai_fails_or_returns_no_secret_a_clear_502(self):
        client = MagicMock()
        client.realtime.client_secrets.create.side_effect = RuntimeError('synthetic outage')
        self.assertEqual(load(client)['live_session'](request())['code'], 'voice_live_failed')
        self.assertEqual(load(openai(value=''))['live_session'](request())['code'], 'voice_live_failed')

    def test_the_secret_is_never_logged(self):
        client = openai(value='ek_never_logged')
        scope = load(client)
        scope['live_session'](request())
        logged = ' '.join(str(c) for c in scope['logger'].mock_calls)
        self.assertNotIn('ek_never_logged', logged)


if __name__ == '__main__':
    unittest.main()
