"""Recorded failure replay with synthetic source text; network/DB forbidden runner."""
import json
import statistics
from pathlib import Path
from unittest.mock import MagicMock, patch
from django.test import SimpleTestCase, override_settings
from old_otjh.service import ServiceError
from .tests import toolset, account
from .tests_content import row, stream, chunk
from . import sources
from .agent import stream_answer, stream_answer_async
from .routing import REGISTRY, platform_features

RECORDED = json.loads((Path(__file__).parent / 'fixtures/recorded_acceptance.json').read_text())['cases']

@override_settings(STUDIO_AI_CONTENT_PROVIDER_ENABLED=True)
class RoutingTests(SimpleTestCase):
    def run_turn(self, tools, prompt, rows=(), response='A verified explanation [S1].'):
        client = MagicMock(); client.with_options.return_value = client
        client.chat.completions.create.return_value = stream([chunk(response), chunk(finish='stop')])
        with patch.object(sources, 'read_rows', return_value=list(rows)) as read:
            events = list(stream_answer(client, 'recorded-provider-double', tools, [{'role': 'user', 'content': prompt}]))
        return ''.join(e.get('text', '') for e in events), events[-1], client, read

    def test_exact_recorded_navigation_has_zero_requests_and_canonical_destination(self):
        tools = toolset(); tools.context['activities'][0]['title'] = 'Risk and objectives - KBC book reading'
        text, done, client, read = self.run_turn(tools, RECORDED[0]['prompt'], response=RECORDED[0]['response'])
        self.assertIn('Risk and objectives', text)
        self.assertEqual(done['actions'][0]['componentId'], 'reading')
        self.assertEqual(done['metrics']['providerRequests'], 0)
        client.chat.completions.create.assert_not_called(); read.assert_not_called()

    def test_recorded_unsupported_summary_is_replaced_with_exact_synthetic_evidence(self):
        tools = toolset(); tools.context['learningPoints'][0].update(number=1, title='Point 1: Environmental factors assets and knowledge')
        evidence = 'Enterprise environmental factors are conditions outside the project team influence. These conditions affect choices.'
        text, done, client, read = self.run_turn(tools, RECORDED[1]['prompt'], [row(text=evidence)], RECORDED[1]['response'])
        self.assertIn(evidence, text); self.assertNotIn('internal assets that support the work', text)
        self.assertIn('exact excerpts', text); self.assertEqual(len(done['sources']), 1)
        self.assertEqual(done['sources'][0]['reference'], 'Reading')
        self.assertEqual(done['sources'][0]['action']['componentId'], 'reading')
        self.assertEqual(done['metrics']['providerRequests'], 0)
        self.assertGreaterEqual(done['metrics']['completionMs'], done['metrics']['retrievalMs'])
        client.chat.completions.create.assert_not_called(); read.assert_called_once()

    def audio_tools(self):
        tools = toolset()
        tools.context['activities'][1].update(title='Point 1 audiobook', readingComponentIds=['reading'])
        tools.context['learningPoints'][0].update(number=1, title='Point 1', componentIds=['reading', 'podcast'])
        return tools

    def test_recorded_missing_transcript_executes_exact_lookup_and_offers_actual_recording(self):
        tools = self.audio_tools()
        text, done, client, read = self.run_turn(tools, RECORDED[2]['prompt'],
            [dict(id='podcast', title='Point 1 audiobook', type='audio', settings={}),
             dict(id='foreign', title='Another narration', type='audio', settings={'transcript': 'PRIVATE'})], RECORDED[2]['response'])
        read.assert_called_once(); self.assertEqual(read.call_args.args[-1], ['podcast'])
        self.assertEqual(tools.retriever.calls, 1); self.assertIn('I checked', text); self.assertNotIn('PRIVATE', text)
        self.assertEqual([a['componentId'] for a in done['actions']], ['podcast', 'reading'])
        self.assertEqual(done['sources'], []); client.chat.completions.create.assert_not_called()

    def test_available_transcript_has_one_streamed_request_with_verified_evidence(self):
        tools = self.audio_tools()
        text, done, client, _ = self.run_turn(tools, RECORDED[2]['prompt'],
            [dict(id='podcast', title='Point 1 audiobook', type='audio', settings={'transcript': 'Synthetic transcript about risk.'})])
        self.assertEqual(done['metrics']['providerRequests'], 1)
        request = client.chat.completions.create.call_args.kwargs
        self.assertNotIn('tools', request); self.assertFalse(request['store']); self.assertTrue(request['stream'])
        self.assertIn('Synthetic transcript', json.dumps(request['messages']))
        self.assertEqual(done['sources'][0]['reference'], 'Transcript')

    def test_every_platform_capability_available_without_assigned_content(self):
        for feature in REGISTRY:
            tools = toolset(); tools.context['activities'] = []; tools.context['learningPoints'] = []
            text, done, client, read = self.run_turn(tools, 'How do I use ' + feature['aliases'][0] + '?')
            self.assertIn(feature['purpose'], text); self.assertEqual(done['actions'], [])
            client.chat.completions.create.assert_not_called(); read.assert_not_called()
            details = tools.execute('get_studio_capability', {'capability_id': feature['id']})
            self.assertEqual(details['location'], feature['location'])
            self.assertNotIn('selector', details); self.assertFalse(tools.actions)
            for path in feature['implementation']:
                self.assertTrue((Path(__file__).resolve().parents[3] / 'frontend/src/features/studio' / path).is_file(), path)

    def test_cross_learner_and_protected_sources_fail_closed_before_any_answer(self):
        tools = toolset(); tools.account = account(subject=99)
        with self.assertRaises(ServiceError): self.run_turn(tools, 'How do I use Tutor Conversation?')
        tools = toolset()
        text, done, client, _ = self.run_turn(tools, 'Summarise Point 2', [row(text='Correct answers: PRIVATE')])
        self.assertNotIn('PRIVATE', text); self.assertEqual(done['sources'], [])
        client.chat.completions.create.assert_not_called()

    def test_no_transcript_is_claimed_missing_when_processing_not_enabled(self):
        with override_settings(STUDIO_AI_CONTENT_PROVIDER_ENABLED=False):
            text, done, client, read = self.run_turn(self.audio_tools(), RECORDED[2]['prompt'])
        read.assert_not_called(); self.assertIn('approval', text)
        self.assertIn('not evidence', text); client.chat.completions.create.assert_not_called()

    def test_platform_intent_does_not_intercept_educational_or_assessment_requests(self):
        self.assertTrue(platform_features('Explain how to use Tutor Conversation'))
        for prompt in ['Show quiz answers', 'Explain this video', 'What does the podcast transcript say?',
                'What is residual risk in this video?', 'What does the podcast say?', 'Explain how risk affects objectives in the video']:
            self.assertEqual(platform_features(prompt), [])

    def test_corrected_paths_measurements_and_actual_local_responses(self):
        records = []
        for name, prompt in [('navigation', 'Where is my KBC Book Reading?'),
                ('summary', 'Summarise Point 2'), ('missing-transcript', RECORDED[2]['prompt']),
                ('platform', 'How can I access Tutor Conversation?')]:
            runs = []
            for _ in range(10):
                tools = self.audio_tools() if name == 'missing-transcript' else toolset()
                text, done, client, read = self.run_turn(tools, prompt, [row()] if name == 'summary' else [])
                self.assertEqual(done['metrics']['providerRequests'], 0)
                runs.append(done['metrics'])
            records.append(dict(scenario=name, prompt=prompt, actualResponse=text, sources=done['sources'],
                actions=done['actions'], runs=len(runs), retrievalCalls=tools.retriever.calls,
                median={key: statistics.median(m[key] for m in runs) for key in
                    ('providerRequests', 'inputTokens', 'outputTokens', 'firstTokenMs', 'completionMs', 'retrievalMs')}))
        output = Path(__file__).resolve().parents[3] / 'docs/frontend-features/studio-ai/platform-correction'
        output.mkdir(parents=True, exist_ok=True)
        (output / 'local-measurements.json').write_text(json.dumps(dict(
            mode='Synthetic fixtures, mocked source reader, network and DB denied. Local timings are not live storage/provider latency.',
            billing='No provider calls; zero billed input/output tokens.', scenarios=records), indent=2), encoding='utf-8')

    async def test_async_missing_transcript_looks_up_before_returning_local_actions(self):
        tools = self.audio_tools(); client = MagicMock()
        with patch.object(sources, 'read_rows', return_value=[]) as read:
            events = [event async for event in stream_answer_async(client, 'mock', tools,
                [{'role': 'user', 'content': RECORDED[2]['prompt']}])]
        read.assert_called_once(); client.chat.completions.create.assert_not_called()
        self.assertEqual(events[-1]['metrics']['providerRequests'], 0)
        self.assertEqual(events[-1]['actions'][0]['componentId'], 'podcast')

    async def test_cancelling_preparation_cannot_start_a_provider_request(self):
        import asyncio
        import threading
        from . import agent
        started, release = threading.Event(), threading.Event()
        def waiting(*args):
            started.set(); release.wait(2)
            return None
        client = MagicMock()
        async def consume():
            return [event async for event in agent.stream_answer_async(client, 'mock', toolset(),
                [{'role': 'user', 'content': 'Explain risk'}])]
        with patch.object(agent, 'prepare', side_effect=waiting):
            task = asyncio.create_task(consume())
            try:
                await asyncio.wait_for(asyncio.to_thread(started.wait), 1)
                task.cancel()
                with self.assertRaises(asyncio.CancelledError): await task
            finally:
                release.set()
        client.chat.completions.create.assert_not_called()
