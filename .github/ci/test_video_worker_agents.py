"""Agents transport tests use synthetic Git blobs and an in-memory API only."""
from copy import deepcopy
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

import video_worker_agents as agents


SOURCE = 'backend/curriculum_api/recording_backoff.py'


class FakeClient:
    def __init__(self, base, **options):
        self.base, self.options, self.calls = base, options, []

    def request(self, method, path, data=None):
        self.calls.append((method, path, deepcopy(data)))
        if method == 'POST' and path == '/agents/sessions':
            if self.options.get('create_failure'):
                raise agents.AgentsFailure('Create response unavailable')
            return self.session(initial=True)
        if method == 'GET' and path == '/agents/sessions/sess_test':
            return self.session()
        if method == 'POST' and path.endswith('/events'):
            return {}
        if method == 'DELETE':
            return {'deleted': not self.options.get('cleanup_failure', False)}
        if '/turns?' in path:
            return {'data': [{'id': 'turn_test', 'subagent_id': None,
                'status': self.options.get('turn_status', 'completed')}], 'has_more': False}
        if '/turns/turn_test/items?' in path:
            value = {'outcome': 'needs_human', 'base_commit': self.base, 'patch': '',
                     'summary': 'Synthetic result', 'reason': 'Synthetic test', 'checks': []}
            value.update(self.options.get('result', {}))
            content = self.options.get('text', json.dumps(value))
            return {'data': [{'type': 'message', 'role': 'assistant',
                'content': [{'type': 'output_text', 'text': content}]}],
                'has_more': self.options.get('truncated', False)}
        raise AssertionError((method, path))

    def session(self, initial=False):
        actions = []
        if initial and self.options.get('read_tool'):
            actions = [{'type': 'function_call', 'turn_id': 'turn_test', 'call_id': 'call_test',
                        'name': 'read_worker_source', 'arguments': {
                            'path': SOURCE, 'revision': 'candidate', 'start_line': 1, 'max_lines': 10}}]
        if initial and self.options.get('bad_tool'):
            actions = [{'type': 'shell_command', 'name': 'exec', 'arguments': {'command': 'exit'}}]
        return {'id': 'sess_test', 'status': 'requires_action' if actions else 'idle',
                'required_actions': actions,
                'spend_control': {'limit': None if self.options.get('no_budget') else agents.SESSION_CENTS,
                                  'consumed': self.options.get('final_spend', 1) if not initial else 1},
                'usage': {'input_tokens': 100, 'output_tokens': 10,
                          'total_tokens': self.options.get('total_tokens', 110) if initial else
                              self.options.get('final_total_tokens', self.options.get('total_tokens', 110))}}


class SourceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.repo = Path(self.temp.name)
        self.cmd('init', '-q')
        self.cmd('config', 'user.name', 'Synthetic tests')
        self.cmd('config', 'user.email', 'synthetic@example.test')
        for name, content in {
            SOURCE: 'def retry_delay():\n    return 60\n',
            'AGENTS.md': 'Synthetic instructions.\n',
            '.env': 'not_a_real_secret=synthetic\n',
            'backend/curriculum_api/test_recording_backoff.py': '# synthetic regression\n',
            'backend/unrelated.py': 'value = 7\n',
        }.items():
            target = self.repo / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content)
        self.cmd('add', '.')
        self.cmd('commit', '-qm', 'Synthetic snapshot')
        self.head = self.cmd('rev-parse', 'HEAD').strip()
        self.source = agents.SourceReader(self.repo, {'base_commit': self.head, 'smoke': True}, 'smoke')

    def cmd(self, *args):
        return subprocess.check_output(['git', *args], cwd=self.repo, stderr=subprocess.DEVNULL).decode()

    def read(self, **overrides):
        args = {'path': SOURCE, 'revision': 'candidate', 'start_line': 1, 'max_lines': 10}
        args.update(overrides)
        return self.source.read(args)

    def test_working_tree_changes_and_untracked_credentials_are_never_read(self):
        (self.repo / SOURCE).write_text('unrelated current edits\n')
        self.assertIn('return 60', self.read()['content'])
        for path in ('.env', 'backend/unrelated.py', '../outside.py', SOURCE + ':HEAD'):
            with self.subTest(path=path), self.assertRaises(agents.AgentsFailure):
                self.read(path=path)

    def test_only_approved_regular_git_blobs_enter_the_manifest(self):
        self.cmd('update-index', '--chmod=+x', SOURCE)
        self.cmd('commit', '-qm', 'Synthetic mode change')
        head = self.cmd('rev-parse', 'HEAD').strip()
        reader = agents.SourceReader(self.repo, {'base_commit': head}, 'repair')
        self.assertNotIn(SOURCE, reader.paths['candidate'])

    def test_bad_slice_and_revision_values_are_rejected(self):
        for changed in ({'revision': 'HEAD~1'}, {'start_line': 0}, {'start_line': True},
                        {'max_lines': 251}, {'path': {}}, {'revision': []}):
            with self.subTest(changed=changed), self.assertRaises(agents.AgentsFailure):
                self.read(**changed)

    def test_wrong_packet_revision_is_rejected(self):
        with self.assertRaises(agents.AgentsFailure):
            agents.SourceReader(self.repo, {'base_commit': 'a' * 40}, 'repair')

    def test_read_budgets_do_not_expand_with_model_requests(self):
        self.source.calls = agents.MAX_TOOL_CALLS
        with self.assertRaises(agents.AgentsFailure):
            self.read()
        self.source.calls = 0
        self.source.bytes = agents.MAX_SOURCE_BYTES
        with self.assertRaises(agents.AgentsFailure):
            self.read()

    def test_long_documents_are_paged_by_bytes_without_aborting_a_valid_read(self):
        (self.repo / 'AGENTS.md').write_text('\n'.join('line%04d ' % n + 'x' * 100 for n in range(400)))
        self.cmd('add', 'AGENTS.md')
        self.cmd('commit', '-qm', 'Synthetic long instructions')
        head = self.cmd('rev-parse', 'HEAD').strip()
        self.source = agents.SourceReader(self.repo, {'base_commit': head}, 'repair')
        first = self.read(path='AGENTS.md', max_lines=250)
        self.assertTrue(first['truncated'])
        self.assertLessEqual(len(first['content'].encode()), 16384)
        second = self.read(path='AGENTS.md', start_line=first['next_line'], max_lines=250)
        self.assertNotEqual(first['content'].splitlines()[-1], second['content'].splitlines()[0])
        self.assertEqual(len(first['content'].splitlines()) + 1, second['start_line'])

    def test_secret_shaped_source_is_rejected_before_disclosure(self):
        (self.repo / SOURCE).write_text('value = "sk-proj-' + 'x' * 40 + '"\n')
        self.cmd('add', SOURCE)
        self.cmd('commit', '-qm', 'Synthetic secret shape')
        head = self.cmd('rev-parse', 'HEAD').strip()
        self.source = agents.SourceReader(self.repo, {'base_commit': head}, 'repair')
        with self.assertRaises(agents.AgentsFailure):
            self.read()

    def test_duplicate_pending_call_is_cached_and_arguments_cannot_change(self):
        action = {'type': 'function_call', 'name': 'read_worker_source', 'turn_id': 'turn_x',
                  'call_id': 'call_x', 'arguments': {
                      'path': SOURCE, 'revision': 'candidate', 'start_line': 1, 'max_lines': 10}}
        first = self.source.tool_result(action)
        self.assertEqual(first, self.source.tool_result(action))
        self.assertEqual(self.source.calls, 1)
        action['arguments'] = {**action['arguments'], 'start_line': 2}
        with self.assertRaises(agents.AgentsFailure):
            self.source.tool_result(action)

    def test_turn_ids_may_be_uuid_strings_without_an_example_prefix(self):
        action = {'type': 'function_call', 'name': 'read_worker_source',
                  'turn_id': '019ab123-4567-7890-abcd-000000000001', 'call_id': 'call_test',
                  'arguments': {'path': SOURCE, 'revision': 'candidate', 'start_line': 1, 'max_lines': 10}}
        self.assertEqual(self.source.tool_result(action)['turn_id'], action['turn_id'])
        action['call_id'] = '../unsafe'
        with self.assertRaises(agents.AgentsFailure):
            self.source.tool_result(action)

    def test_request_has_no_sandbox_vault_credentials_or_execution_tools(self):
        body = self.body()
        self.assertEqual(body['environment'], {'type': 'none'})
        self.assertEqual(body['vault_ids'], [])
        self.assertFalse(body['agent']['multi_agent']['enabled'])
        self.assertEqual([t['name'] for t in body['agent']['tools']], ['read_worker_source'])
        self.assertEqual(body['spend_control']['limit'], agents.SESSION_CENTS)
        self.assertEqual(body['metadata']['attempt'], '1')
        self.assertNotIn('OPENAI_API_KEY', json.dumps(body))
        with self.assertRaises(agents.AgentsFailure):
            self.body(model='unknown-unbounded-model')

    def body(self, model='gpt-6.1-sol'):
        return agents.request_body(self.source, 'Synthetic instructions', {}, model, '123')

    def run_fake(self, **options):
        fake = FakeClient(self.head, **{'read_tool': True, **options})
        journal = self.repo / 'journal.json'
        ticks = iter(range(1000))
        result = agents.run_session(fake, self.body(), self.source, journal,
                                   clock=lambda: next(ticks), sleep=lambda seconds: None)
        return result, fake, json.loads(journal.read_text())

    def test_success_requires_completed_root_valid_json_and_confirmed_cleanup(self):
        result, client, proof = self.run_fake(read_tool=True)
        self.assertEqual(result['outcome'], 'needs_human')
        self.assertTrue(proof['success'] and proof['root_turn_completed'] and proof['session_deleted'])
        self.assertEqual(proof['source_reads'], 1)
        self.assertEqual(proof['workflow_attempt'], '1')
        self.assertEqual(sum(m == 'POST' and p == '/agents/sessions' for m, p, _ in client.calls), 1)
        returned = [d for m, p, d in client.calls if m == 'POST' and p.endswith('/events')]
        self.assertTrue(any(v['events'][0].get('call_id') == 'call_test' for v in returned))

    def test_smoke_cannot_pass_without_an_actual_source_tool_call(self):
        self.run_fake(read_tool=True)
        with self.assertRaises(agents.AgentsFailure):
            self.run_fake(read_tool=False)

    def test_idle_failed_and_cancelled_turns_cannot_be_reported_as_success(self):
        for status in ('in_progress', 'failed', 'cancelled'):
            with self.subTest(status=status), patch.object(agents, 'SESSION_SECONDS', 3), \
                    self.assertRaises(agents.AgentsFailure):
                self.run_fake(turn_status=status)
            self.assertTrue(json.loads((self.repo / 'journal.json').read_text())['session_deleted'])

    def test_cumulative_tool_context_is_allowed_but_has_a_fixed_token_ceiling(self):
        result, _, _ = self.run_fake(total_tokens=100000)
        self.assertEqual(result['patch'], '')
        with self.assertRaises(agents.AgentsFailure):
            self.run_fake(total_tokens=agents.MAX_SESSION_TOKENS + 1)

    def test_final_usage_accounting_is_checked_before_accepting_a_completed_result(self):
        with self.assertRaises(agents.AgentsFailure):
            self.run_fake(final_total_tokens=agents.MAX_SESSION_TOKENS + 1)
        proof = json.loads((self.repo / 'journal.json').read_text())
        self.assertFalse(proof['success'])
        self.assertTrue(proof['session_deleted'])

    def test_late_recorded_spend_is_enforced_even_if_session_status_is_idle(self):
        with self.assertRaises(agents.AgentsFailure):
            self.run_fake(final_spend=agents.SESSION_CENTS)
        self.assertTrue(json.loads((self.repo / 'journal.json').read_text())['session_deleted'])

    def test_unavailable_budget_unknown_actions_and_truncated_output_stop_execution(self):
        for options in ({'no_budget': True}, {'bad_tool': True}, {'truncated': True}):
            with self.subTest(options=options), self.assertRaises(agents.AgentsFailure):
                self.run_fake(**options)
            self.assertTrue(json.loads((self.repo / 'journal.json').read_text())['session_deleted'])

    def test_bad_results_and_invented_test_execution_never_reach_publisher(self):
        for options in ({'text': 'not JSON'}, {'result': {'base_commit': 'f' * 40}},
                        {'result': {'checks': [{'command': 'invented command', 'result': 'passed'}]}},
                        {'result': {'outcome': 'patch', 'patch': 'fake patch'}}):
            with self.subTest(options=options), self.assertRaises((ValueError, agents.AgentsFailure)):
                self.run_fake(**options)

    def test_cleanup_failure_is_recorded_and_prevents_a_successful_result(self):
        with self.assertRaises(agents.AgentsFailure):
            self.run_fake(cleanup_failure=True)
        proof = json.loads((self.repo / 'journal.json').read_text())
        self.assertFalse(proof['success'])
        self.assertFalse(proof['session_deleted'])

    def test_ambiguous_create_is_not_repeated(self):
        client = FakeClient(self.head, create_failure=True)
        with self.assertRaises(agents.AgentsFailure):
            agents.run_session(client, self.body(), self.source, self.repo / 'journal.json')
        self.assertEqual(len(client.calls), 1)

    def test_review_is_bound_to_exact_diff_and_independent_candidate_revisions(self):
        base = self.head
        (self.repo / SOURCE).write_text('def retry_delay():\n    return 61\n')
        self.cmd('add', SOURCE)
        self.cmd('commit', '-qm', 'Synthetic candidate')
        head = self.cmd('rev-parse', 'HEAD').strip()
        self.source = agents.SourceReader(self.repo, {'base_commit': base, 'head_commit': head}, 'review')
        body = self.body()
        self.assertIn('+    return 61', json.loads(body['input'])['candidate_diff'])
        result = {'base_commit': base, 'head_commit': head, 'findings': []}
        fake = FakeClient(head, text=json.dumps(result))
        actual = agents.run_session(fake, body, self.source, self.repo / 'journal.json', sleep=lambda _: None)
        self.assertEqual(actual, result)
        wrong = FakeClient(head, text=json.dumps({**result, 'head_commit': base}))
        with self.assertRaises(agents.AgentsFailure):
            agents.run_session(wrong, body, self.source, self.repo / 'journal.json', sleep=lambda _: None)


class ClientTests(unittest.TestCase):
    def test_provider_body_and_key_never_appear_in_error_text(self):
        secret = 'sk-proj-' + 'x' * 40
        client = agents.AgentsClient(secret)
        failure = HTTPError('https://api.openai.com', 403, 'secret message ' + secret, {},
                            io.BytesIO(json.dumps({'error': {'message': secret, 'code': 'missing_scope'}}).encode()))
        with patch.object(client._opener, 'open', side_effect=failure), \
                self.assertRaises(agents.AgentsFailure) as captured:
            client.request('GET', '/agents/sessions?limit=1')
        self.assertNotIn(secret, str(captured.exception))
        self.assertIn('403', str(captured.exception))

    def test_invalid_routes_and_transport_errors_are_not_retried(self):
        client = agents.AgentsClient('synthetic-' + 'x' * 40)
        for path in ('https://other.example', '/models', '/agents/sessions\nHost: other'):
            with self.assertRaises(agents.AgentsFailure):
                client.request('GET', path)
        with patch.object(client._opener, 'open', side_effect=URLError('synthetic failure')) as call, \
                self.assertRaises(agents.AgentsFailure):
            client.request('POST', '/agents/sessions', {})
        self.assertEqual(call.call_count, 1)

    def test_redirects_cannot_forward_a_key(self):
        self.assertIsNone(agents.NoRedirect().redirect_request(None, None, 302, '', {}, 'https://other.example'))

    def test_empty_delete_acknowledgement_requires_confirmed_absence(self):
        class Client:
            def request(self, method, path, data=None):
                if method == 'GET':
                    raise agents.AgentsFailure('Absent', 404)
                return {}
        self.assertTrue(agents.cleanup_session(Client(), 'sess_owned', lambda _: None))

    def test_new_and_legacy_model_job_names_share_the_monthly_budget(self):
        from datetime import datetime, timezone
        from video_worker_github import model_budget
        class GH:
            def pages(self, path, key=None):
                if '/jobs?' in path:
                    return [{'name': name, 'started_at': datetime.now(timezone.utc).isoformat(), 'conclusion': 'success'}
                            for name in ('Codex repair', 'Agent repair', 'Independent numeric review')]
                return [{'id': 1, 'display_title': 'Video worker repair #7'}] if 'repair.yml' in path else []
        value = model_budget(GH(), 7)
        self.assertEqual(value['used'], 3)
        self.assertFalse(value['allowed'])

    def test_orphan_cleanup_never_touches_foreign_active_or_unbound_sessions(self):
        class Client:
            def __init__(self): self.deleted = []
            def request(self, method, path, data=None):
                if method == 'GET':
                    return {'data': [
                        {'id': 'sess_other', 'metadata': {'integration': 'other'}},
                        {'id': 'sess_active', 'metadata': {'integration': agents.INTEGRATION, 'repository': agents.REPOSITORY, 'run': '1', 'attempt': '1'}},
                        {'id': 'sess_done', 'metadata': {'integration': agents.INTEGRATION, 'repository': agents.REPOSITORY, 'run': '2', 'attempt': '1'}},
                        {'id': 'sess_branch', 'metadata': {'integration': agents.INTEGRATION, 'repository': agents.REPOSITORY, 'run': '3'}},
                    ], 'has_more': False}
                if method == 'DELETE':
                    self.deleted.append(path); return {'deleted': True}
                return {}
        class GH:
            def request(self, method, path):
                run = path.rsplit('/', 1)[1]
                return {'status': 'in_progress' if run == '1' else 'completed', 'run_attempt': 1,
                        'head_branch': 'feature' if run == '3' else 'main',
                        'path': '.github/workflows/video-worker-repair.yml@main'}
        client = Client()
        self.assertEqual(agents.cleanup_orphans(client, GH()), 1)
        self.assertEqual(client.deleted, ['/agents/sessions/sess_done'])

    def test_rerun_reconciles_ended_previous_attempt_without_cancelling_current_attempt(self):
        class Client:
            def __init__(self): self.deleted = []
            def request(self, method, path, data=None):
                if method == 'GET':
                    return {'data': [{'id': 'sess_' + attempt, 'metadata': {
                        'integration': agents.INTEGRATION, 'repository': agents.REPOSITORY,
                        'run': '7', 'attempt': attempt}} for attempt in ('1', '2')], 'has_more': False}
                if method == 'DELETE':
                    self.deleted.append(path); return {'deleted': True}
                return {}
        class GH:
            def request(self, method, path):
                if '/attempts/' in path:
                    return {'status': 'completed', 'run_attempt': 1}
                return {'status': 'in_progress', 'run_attempt': 2, 'head_branch': 'main',
                        'path': '.github/workflows/video-worker-repair.yml@refs/heads/main'}
        client = Client()
        self.assertEqual(agents.cleanup_orphans(client, GH()), 1)
        self.assertEqual(client.deleted, ['/agents/sessions/sess_1'])

    def test_active_legacy_attempt_is_not_silently_skipped_as_clean(self):
        class Client:
            def request(self, method, path, data=None):
                return {'data': [{'id': 'sess_legacy', 'metadata': {
                    'integration': agents.INTEGRATION, 'repository': agents.REPOSITORY, 'run': '7'}}], 'has_more': False}
        class GH:
            def request(self, method, path):
                return {'status': 'in_progress', 'run_attempt': 2, 'head_branch': 'main',
                        'path': '.github/workflows/video-worker-repair.yml'}
        with self.assertRaises(agents.AgentsFailure):
            agents.cleanup_orphans(Client(), GH())

    def test_incomplete_cleanup_coverage_fails_instead_of_allowing_new_inference(self):
        class Client:
            def request(self, method, path, data=None):
                return {'data': [], 'has_more': True, 'last_id': 'sess_cursor'}
        with self.assertRaises(agents.AgentsFailure):
            agents.cleanup_orphans(Client(), None)


if __name__ == '__main__':
    unittest.main()
