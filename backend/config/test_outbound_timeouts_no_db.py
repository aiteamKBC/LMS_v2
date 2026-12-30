"""Every outbound call in the app has a time limit (improvement plan REL-8).

A call with no time limit can hold a web worker thread, and often a pooled
database connection, for as long as the other side stays silent. CloudFront
gives up on the browser after 60 seconds, but the server keeps waiting.

Two kinds of check:

* The OpenAI clients that had no limit now pass ``Timeout(75, connect=5.0)``:
  75 s per attempt, the value learner_api.reflection_ai already uses (library
  default: 600 s), while connect keeps the library's 5 s. A bare
  ``timeout=75`` would raise the connect limit from 5 s to 75 s too.
* A source scan of the app packages (not tests, migrations or ``scripts/``):
  every OpenAI client, ``requests`` call, ``urlopen`` and blocking
  ``subprocess`` call names a timeout, so a new call without one fails here.
  httpx is not checked: it applies a 5-second default by itself.
"""
import ast
import functools
import json
from pathlib import Path
from unittest import mock

from django.test import SimpleTestCase, override_settings
from openai import Timeout

BACKEND = Path(__file__).resolve().parents[1]
EXPECTED_AI_TIMEOUT = Timeout(75, connect=5.0)
# The clients REL-8 bounded. Each must keep the library's 5 s connect limit.
REL8_CLIENTS = (
    'coach_api/marking/api/ai_marking.py',  # was coach_api/ai_marking.py
    'coach_api/ai_feedback/infrastructure/openai_calls.py',  # was coach_api/marking/api/ai_marking.py
    'coach_api/meetings/application/summaries.py',  # was coach_api/views.py
    'engagement_api/ai.py',
    'quiz_api/views.py',
)
REQUESTS_VERBS = {'get', 'post', 'put', 'patch', 'delete', 'head', 'options', 'request'}
BLOCKING_SUBPROCESS = {'run', 'call', 'check_call', 'check_output'}


def _app_sources():
    """Production modules only: app packages, without tests, migrations or scripts."""
    for path in sorted(BACKEND.rglob('*.py')):
        relative = path.relative_to(BACKEND)
        parts = relative.parts
        if len(parts) == 1:  # loose developer tools in the backend root
            continue
        if parts[0] in {'scripts', 'node_modules', '.venv', 'venv'} or 'migrations' in parts or any(part == 'tests' or part.startswith('tests_') or part.endswith('_tests') for part in parts):
            continue
        name = path.name
        if name.startswith('test') or name.endswith('tests.py') or name.startswith('settings_'):
            continue
        yield relative, path


def _dotted(node):
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
    elif isinstance(node, ast.Call):  # build_opener(...).open
        parts.append(_dotted(node.func) + '()')
    return '.'.join(reversed(parts))


def _has_timeout(call, positional_index=None):
    if any(keyword.arg == 'timeout' for keyword in call.keywords):
        return True
    if any(keyword.arg is None for keyword in call.keywords):
        return True  # **options: the caller passes it through
    return positional_index is not None and len(call.args) > positional_index


@functools.lru_cache(maxsize=1)
def _calls():
    found = []
    for relative, path in _app_sources():
        source = path.read_text(encoding='utf-8-sig')
        if not any(word in source for word in ('OpenAI', 'requests', 'urlopen', 'opener', 'subprocess')):
            continue  # parsing every large view module would only slow the test down
        for node in ast.walk(ast.parse(source, filename=str(relative))):
            if isinstance(node, ast.Call):
                found.append((f'{relative.as_posix()}:{node.lineno}', _dotted(node.func), node))
    return tuple(found)


class OpenAIClientTimeoutTests(SimpleTestCase):
    @override_settings(OPENAI_API_KEY='test-key')
    def test_coach_marking_client_is_bounded(self):
        from coach_api.ai_marking import _openai_client

        with mock.patch('openai.OpenAI') as client_class:
            _openai_client()

        client_class.assert_called_once_with(api_key='test-key', timeout=EXPECTED_AI_TIMEOUT)

    @override_settings(OPENAI_API_KEY='test-key', OPENAI_MODEL='test-model')
    def test_flash_card_generation_client_is_bounded(self):
        from engagement_api.ai import generate_flashcards

        with mock.patch('openai.OpenAI') as client_class:
            client_class.return_value.responses.create.return_value.output_text = json.dumps(
                {'cards': [{'question': 'What is a KSB?', 'answer': 'Knowledge, skills and behaviours.'}]}
            )
            cards = generate_flashcards('Source text', topic='Topic', count=1)

        client_class.assert_called_once_with(api_key='test-key', timeout=EXPECTED_AI_TIMEOUT)
        self.assertEqual(cards[0]['question'], 'What is a KSB?')


class OutboundCallSourceScanTests(SimpleTestCase):
    def test_rel8_openai_clients_keep_the_short_connect_limit(self):
        seen = []
        for where, name, call in _calls():
            if name.split('.')[-1] != 'OpenAI' or not where.startswith(REL8_CLIENTS):
                continue
            seen.append(where)
            timeout = next(keyword.value for keyword in call.keywords if keyword.arg == 'timeout')
            self.assertEqual(
                ast.unparse(timeout), 'Timeout(75, connect=5.0)',
                f'{where}: a bare number also raises the connect limit from 5 s',
            )
        self.assertEqual(len(seen), 5, seen)


    def test_scan_finds_the_app_sources(self):
        names = {relative.as_posix() for relative, _ in _app_sources()}
        self.assertIn('coach_api/marking/api/ai_marking.py', names)
        self.assertIn('curriculum_api/bunny_stream.py', names)
        self.assertNotIn('config/test_outbound_timeouts_no_db.py', names)

    def test_every_openai_client_sets_a_timeout(self):
        found, missing = 0, []
        for where, name, call in _calls():
            if name.split('.')[-1] in {'OpenAI', 'AsyncOpenAI', 'AzureOpenAI'}:
                found += 1
                if not _has_timeout(call):
                    missing.append(where)
        self.assertGreaterEqual(found, 10, 'the scan no longer sees the OpenAI clients')
        self.assertEqual(missing, [], 'OpenAI client without timeout= (library default is 600 s)')

    def test_every_requests_call_sets_a_timeout(self):
        found, missing = 0, []
        for where, name, call in _calls():
            if name.startswith('requests.') and name.split('.')[-1] in REQUESTS_VERBS:
                found += 1
                if not _has_timeout(call):
                    missing.append(where)
        self.assertGreaterEqual(found, 5, 'the scan no longer sees the requests calls')
        self.assertEqual(missing, [], 'requests call without timeout= (requests has no default)')

    def test_every_urlopen_sets_a_timeout(self):
        found, missing = 0, []
        for where, name, call in _calls():
            # urlopen(url, data, timeout) and opener.open(url, data, timeout)
            is_urlopen = name.split('.')[-1] == 'urlopen' and not name.startswith('pool')
            is_opener = name.endswith('.open') and 'opener' in name.lower()
            if is_urlopen or is_opener:
                found += 1
                if not _has_timeout(call, positional_index=2):
                    missing.append(where)
        self.assertGreaterEqual(found, 10, 'the scan no longer sees the urlopen calls')
        self.assertEqual(missing, [], 'urlopen without timeout (urllib has no default)')

    def test_every_blocking_subprocess_call_sets_a_timeout(self):
        missing = [
            where for where, name, call in _calls()
            if name.startswith('subprocess.') and name.split('.')[-1] in BLOCKING_SUBPROCESS
            and not _has_timeout(call)
        ]
        self.assertEqual(missing, [], 'subprocess call without timeout= can block forever')
