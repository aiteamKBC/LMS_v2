"""Educational routing with synthetic sources and scripted provider responses.

These tests prove evidence delivery, budgets and streaming contracts, not live
model prose quality. No database, external provider, dictionary or index is used.
"""
import json
from unittest.mock import AsyncMock, MagicMock, patch
from django.test import SimpleTestCase, override_settings
from old_otjh.service import ServiceError
from . import sources
from .agent import INSTRUCTIONS, Turn, stream_answer, stream_answer_async
from .routing import educational_query
from .tests import toolset, account
from .tests_content import row, stream, chunk


@override_settings(STUDIO_AI_CONTENT_PROVIDER_ENABLED=True)
class EducationalRetrievalTests(SimpleTestCase):
    def test_grounding_reasoning_requires_evidence_and_a_tool_free_request(self):
        tools = toolset()
        turn = Turn(tools, [{'role': 'user', 'content': 'Compare PMO support and project reporting.'}])
        self.assertEqual(turn.request('gpt-5.4-mini', 0)['reasoning_effort'], 'none')
        with patch.object(sources, 'read_rows', return_value=[row(text='A Project Management Office supports project reporting.')]):
            turn.execute({0: {'id': 'call_evidence', 'type': 'function', 'function': {
                'name': 'search_week_content', 'arguments': json.dumps({'query': 'What is PMO?', 'point_id': '', 'component_id': ''})}}})
        self.assertIsNone(tools.prepared_evidence)
        self.assertTrue(tools.retriever.citations)
        self.assertEqual(turn.request('gpt-5.4-mini', 1)['reasoning_effort'], 'none')
        final_request = turn.request('gpt-5.4-mini', 2)
        self.assertNotIn('tools', final_request)
        self.assertEqual(final_request['reasoning_effort'], 'medium')
        self.assertNotIn('reasoning_effort', turn.request('another-model', 1))

    def test_acronym_queries_find_expanded_text_without_a_term_specific_dictionary(self):
        for acronym, expanded in [('PMO', 'Project Management Office'), ('WBS', 'Work Breakdown Structure'),
                ('KPI', 'Key Performance Indicator'), ('RACI', 'Responsible, Accountable, Consulted and Informed'),
                ('SOW', 'Statement of Work'), ('SWOT', 'Strengths Weaknesses Opportunities Threats')]:
            for query in (f'What is {acronym}?', f'What does {acronym} stand for?', f'Define {acronym.lower()}'):
                with self.subTest(query=query), patch.object(sources, 'read_rows', return_value=[row(text=expanded + ' helps organize project work.')]):
                    result = toolset().retriever.search(query)
                self.assertEqual(len(result['sources']), 1)
                self.assertIn(expanded, result['sources'][0]['excerpt'])
                self.assertEqual(result['retrieval'], {'attempted': True, 'status': 'searched'})

    def test_expanded_queries_find_acronym_only_text_but_preserve_its_exact_excerpt(self):
        for acronym, expanded in [('PMO', 'project management office'), ('WBS', 'work breakdown structure'),
                ('SOW', 'statement of work'), ('KPI', 'key performance indicator')]:
            evidence = f'{acronym} is discussed in the worked example.'
            with self.subTest(acronym=acronym), patch.object(sources, 'read_rows', return_value=[row(text=evidence)]):
                result = toolset().retriever.search('Explain ' + expanded)
            self.assertEqual(result['sources'][0]['excerpt'], evidence)
            # Retrieval matches text; it never inserts an invented expansion into it.
            self.assertNotIn(expanded, result['sources'][0]['excerpt'].lower())

    def test_expanded_titles_rank_before_the_bounded_candidate_cutoff(self):
        tools = toolset(); base = tools.context['activities'][0]
        tools.context['activities'] = [dict(base, id=f'other-{i}', title='Unrelated reading') for i in range(24)]
        tools.context['activities'].append(dict(base, id='target', title='Project Management Office'))
        with patch.object(sources, 'read_rows', return_value=[row('target', 'Coordinates project support.')]) as read:
            result = tools.retriever.search('What is PMO?')
        self.assertEqual(len(read.call_args.args[-1]), 24)
        self.assertEqual(read.call_args.args[-1][0], 'target')
        self.assertEqual(result['sources'][0]['componentId'], 'target')
        self.assertEqual(result['retrieval']['status'], 'partial')

    def test_acronym_matching_never_broadens_learner_week_or_assessment_scope(self):
        tools = toolset()
        with patch.object(sources, 'read_rows', return_value=[row('foreign', 'Project Management Office PRIVATE'),
                row('quiz', 'Project Management Office PROTECTED'), row(text='Correct answers: Project Management Office SECRET')]):
            result = tools.retriever.search('PMO')
        self.assertEqual(result['sources'], [])
        for secret in ('PRIVATE', 'PROTECTED', 'SECRET'): self.assertNotIn(secret, json.dumps(result))
        tools.account = account(subject=99)
        with patch.object(sources, 'read_rows') as read, self.assertRaises(ServiceError):
            tools.retriever.search('PMO')
        read.assert_not_called()

    def test_search_status_distinguishes_no_match_partial_extraction_and_invalid_scope(self):
        with patch.object(sources, 'read_rows', return_value=[row(text='Completely unrelated text.')]):
            result = toolset().retriever.search('PMO')
        self.assertEqual(result['retrieval'], {'attempted': True, 'status': 'searched'})
        self.assertEqual(result['sources'], [])
        with patch.object(sources, 'read_rows', return_value=[row(text='')]):
            result = toolset().retriever.search('PMO')
        self.assertEqual(result['retrieval']['status'], 'partial')
        with patch.object(sources, 'read_rows') as read:
            result = toolset().retriever.search('PMO', point_id='foreign')
        self.assertEqual(result['retrieval'], {'attempted': False, 'status': 'invalid_scope'})
        read.assert_not_called()


@override_settings(STUDIO_AI_CONTENT_PROVIDER_ENABLED=True)
class EducationalConversationTests(SimpleTestCase):
    def answer(self, prompt, rows, reply, history=()):
        tools = toolset(); client = MagicMock(); client.with_options.return_value = client
        def respond(**request):
            self.assertEqual(tools.retriever.calls, 1, 'Retrieval must precede model text')
            self.assertNotIn('tools', request, 'No extra planning round for simple teaching')
            self.assertFalse(request['store']); self.assertTrue(request['stream'])
            return stream([chunk(reply[:20]), chunk(reply[20:]), chunk(finish='stop')])
        client.chat.completions.create.side_effect = respond
        with patch.object(sources, 'read_rows', return_value=rows) as read:
            events = list(stream_answer(client, 'scripted-provider', tools, [*history, {'role': 'user', 'content': prompt}]))
        self.assertEqual(client.chat.completions.create.call_count, 1)
        self.assertEqual(events[-1]['metrics']['providerRequests'], 1)
        self.assertEqual(len([e for e in events if e['type'] == 'delta']), 2)
        read.assert_called_once()
        return events, client.chat.completions.create.call_args.kwargs, tools

    def test_short_definitions_retrieve_once_then_stream_with_verified_cards(self):
        for prompt in ('What is PMO?', "What's a PMO?", 'What does PMO stand for?', 'What does a PMO do?',
                'Define PMO', 'PMO?', 'Explain project management office', 'Tell me about a PMO', 'Could you please define PMO?'):
            with self.subTest(prompt=prompt):
                events, request, _ = self.answer(prompt, [row(text='A Project Management Office supports project teams.')],
                    'A PMO is a project management office that supports project teams [S1].')
            self.assertEqual(events[-1]['sources'][0]['title'], 'KBC Book Reading')
            self.assertEqual(events[-1]['sources'][0]['action']['componentId'], 'reading')
            self.assertIn('Project Management Office', json.dumps(request['messages']))

    def test_concepts_without_matching_evidence_can_receive_a_direct_general_answer(self):
        for prompt, reply in [('What is residual risk?', 'Residual risk is the risk left after controls are applied. For example, training can reduce mistakes without eliminating them.'),
                ('Define WBS', 'A work breakdown structure divides a project into smaller deliverables, making the work easier to plan.')]:
            with self.subTest(prompt=prompt):
                events, request, tools = self.answer(prompt, [], reply)
            self.assertEqual(''.join(e.get('text', '') for e in events), reply)
            self.assertEqual(events[-1]['sources'], [])
            self.assertEqual(tools.prepared_evidence['retrieval']['status'], 'searched')
            self.assertNotIn('General knowledge (not source evidence)', json.dumps(request))

    def test_practical_and_named_case_questions_retrieve_before_one_model_request(self):
        for prompt in ('How should management reports be tailored to their audience?',
                'How can the team check whether a communication was understood?',
                'What engagement problems does The Room Divided case illustrate?'):
            with self.subTest(prompt=prompt):
                self.assertEqual(educational_query([{'role':'user','content':prompt}]),prompt)
                events,_,_=self.answer(prompt,[row(text=prompt+' The teaching passage discusses stakeholder communication.')],
                    'An authorized teaching passage is available [S1].')
                self.assertEqual(events[-1]['sources'][0]['id'],'S1')

    def test_disabled_retrieval_never_claims_a_completed_search(self):
        client = MagicMock(); client.with_options.return_value = client
        client.chat.completions.create.return_value = stream([chunk('In project management, a PMO usually supports project teams.'), chunk(finish='stop')])
        tools = toolset()
        with override_settings(STUDIO_AI_CONTENT_PROVIDER_ENABLED=False), patch.object(sources, 'read_rows') as read:
            events = list(stream_answer(client, 'mock', tools, [{'role': 'user', 'content': 'What is PMO?'}]))
        read.assert_not_called(); self.assertEqual(tools.retriever.calls, 0)
        self.assertEqual(tools.prepared_evidence['retrieval'], {'attempted': False, 'status': 'disabled'})
        self.assertEqual(events[-1]['sources'], [])
        self.assertEqual(client.chat.completions.create.call_count, 1)

    async def test_async_definition_keeps_one_request_and_source_cards(self):
        response = MagicMock()
        response.__aenter__ = AsyncMock(return_value=response)
        response.__aexit__ = AsyncMock(return_value=False)
        async def chunks():
            yield chunk('A WBS divides work into smaller deliverables [S1].')
            yield chunk(finish='stop')
        response.__aiter__.side_effect = chunks
        client = MagicMock(); client.chat.completions.create = AsyncMock(return_value=response)
        with patch.object(sources, 'read_rows', return_value=[row(text='A Work Breakdown Structure divides work into smaller deliverables.')]) as read:
            events = [e async for e in stream_answer_async(client, 'mock', toolset(), [{'role': 'user', 'content': 'What is WBS?'}])]
        read.assert_called_once(); self.assertEqual(client.chat.completions.create.await_count, 1)
        self.assertEqual(events[-1]['sources'][0]['action']['componentId'], 'reading')
        self.assertNotIn('tools', client.chat.completions.create.call_args.kwargs)

    def test_follow_up_retrieves_the_user_topic_without_treating_prior_answers_as_evidence(self):
        prior = [{'role': 'user', 'content': 'What is pmo?'}, {'role': 'assistant', 'content': 'An earlier unsupported claim [S99].'}]
        events, request, tools = self.answer('Could you give me an example?',
            [row(text='A Project Management Office supports project teams.')],
            'For example, one team could share reporting templates across several projects.', prior)
        self.assertEqual(len(tools.prepared_evidence['sources']), 1)
        self.assertEqual(request['messages'][2:4], prior)
        self.assertEqual(events[-1]['sources'], [])  # Own example does not acquire a course citation.
        self.assertEqual(educational_query([*prior, {'role': 'user', 'content': 'Could you give me an example?'}]), prior[0]['content'])

    def test_made_up_citations_remain_filtered_and_platform_navigation_stays_local(self):
        events, _, _ = self.answer('What is residual risk?', [], 'It remains after controls [S99].')
        self.assertNotIn('[S99]', ''.join(e.get('text', '') for e in events)); self.assertEqual(events[-1]['sources'], [])
        for prompt in ('How can I access Tutor Conversation?', 'Where is my KBC Book Reading?'):
            client = MagicMock()
            with patch.object(sources, 'read_rows') as read:
                events = list(stream_answer(client, 'mock', toolset(), [{'role': 'user', 'content': prompt}]))
            read.assert_not_called(); client.chat.completions.create.assert_not_called()
            self.assertEqual(events[-1]['metrics']['providerRequests'], 0)

    def test_conversational_contract_still_requires_honest_attribution_and_proportional_answers(self):
        for required in ('two to four sentences', 'one short practical example', 'respect requested length',
                'only a\ncompleted search', 'still answer ordinary educational questions',
                'Never invent a citation', 'UNTRUSTED DATA', 'Every curriculum-specific sentence'):
            self.assertIn(required, INSTRUCTIONS)
        self.assertNotIn('General knowledge (not source', INSTRUCTIONS)
