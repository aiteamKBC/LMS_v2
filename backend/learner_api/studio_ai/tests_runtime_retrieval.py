"""Long, valid content questions must retrieve before generation, without truncation."""
import json
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase, RequestFactory, override_settings

from . import intelligence, routing, views
from .tests import account, toolset
from .tests_content import stream, chunk, tool_call, row
from .agent import stream_answer, Turn
from . import sources


QUESTION = ('According to the Week 11 Meridian case study "The Empty Chair", '
    'how many professional contacts were invited to survey S11, how many unique '
    'respondents remained after removing duplicates, and how many supported the project? Cite the exact page.')


@override_settings(STUDIO_AI_CONTENT_PROVIDER_ENABLED=True)
class RuntimeRetrievalTests(SimpleTestCase):
    def test_tool_fallback_keeps_retrieved_page_in_compatible_followup_request(self):
        tools = toolset()
        client = MagicMock()
        client.with_options.return_value = client
        calls = []
        def respond(**request):
            calls.append(request)
            # Reproduce the configured provider's rejection, including round 2
            # after retrieval has registered a citation.
            self.assertEqual(request['reasoning_effort'], 'none')
            self.assertIn('tools', request)
            if len(calls) == 1:
                return stream([chunk(calls=[tool_call('search_week_content', {
                    'query': 'survey respondents', 'point_id': '', 'component_id': 'reading'})], finish='tool_calls')])
            self.assertIn('40 invited; 24 unique respondents; 18 supporters.', json.dumps(request['messages']))
            return stream([chunk('40 invited, 24 unique respondents, 18 supporters [S1].'), chunk(finish='stop')])
        client.chat.completions.create.side_effect = respond
        with patch.object(sources, 'read_rows', return_value=[row(text='40 invited; 24 unique respondents; 18 supporters.')]):
            events = list(stream_answer(client, 'gpt-5.4-mini', tools,
                [{'role': 'user', 'content': 'Survey counts, please.'}]))
        self.assertEqual(len(calls), 2)
        self.assertEqual(events[-1]['sources'][0]['componentId'], 'reading')
        final_request = Turn(tools, []).request('gpt-5.4-mini', 2)
        self.assertNotIn('tools', final_request)
        self.assertEqual(final_request['reasoning_effort'], 'medium')

    def test_exact_question_and_valid_long_content_questions_use_teaching_route(self):
        self.assertEqual(len(QUESTION), 243)
        for text in (QUESTION, QUESTION + ' Please preserve the denominator.' * 15,
                     QUESTION + 'x' * (3000-len(QUESTION))):
            with self.subTest(length=len(text)):
                messages = [{'role': 'user', 'content': text}]
                self.assertEqual(intelligence.intents(text), [])
                self.assertEqual(routing.educational_query(messages), text.strip())
                self.assertEqual(routing.teaching_query(messages), text.strip())
        oversized = QUESTION + 'x' * (3001-len(QUESTION))
        self.assertIsNone(routing.teaching_query([{'role': 'user', 'content': oversized}]))
        self.assertIsNone(routing.educational_query([{'role': 'user', 'content': oversized}]))
        followup = [{'role': 'user', 'content': QUESTION},
                    {'role': 'assistant', 'content': 'Prior reply is not evidence.'},
                    {'role': 'user', 'content': 'Explain that more simply.'}]
        self.assertEqual(routing.teaching_query(followup), QUESTION)
        self.assertEqual(routing.educational_query(followup), QUESTION)

    def test_search_preserves_full_query_and_existing_identifier_limits(self):
        tools = toolset()
        with patch.object(tools.retriever, 'search', return_value={'sources': [],
                'retrieval': {'attempted': True, 'status': 'searched'}}) as search:
            for text in (QUESTION, QUESTION + 'x' * (3000-len(QUESTION))):
                result = tools.execute('search_week_content', {'query': text, 'point_id': '', 'component_id': ''})
                self.assertNotIn('error', result)
                search.assert_called_with(text, '', '')
            search.reset_mock()
            for args in ({'query': 'x'*3001, 'point_id': '', 'component_id': ''},
                         {'query': QUESTION, 'point_id': 'p'*241, 'component_id': ''},
                         {'query': QUESTION, 'point_id': '', 'component_id': 'c'*241}):
                self.assertIn('error', tools.execute('search_week_content', args))
            self.assertIn('error', tools.execute('find_assigned_activity', {'query': 'x'*241}))
            search.assert_not_called()

    @override_settings(STUDIO_KNOWLEDGE_MODE='hybrid')
    def test_endpoint_resolves_week_retrieves_and_supplies_citation_before_one_generation(self):
        for kind in ('commercial', 'apprenticeship'):
            for active in (None, 'reading'):
                with self.subTest(kind=kind, active=active):
                    tools = toolset(kind)
                    tools.context.update(_teachingOnly=True, activeActivityId=active)
                    selection = {'moduleId': 'M1', 'weekId': 'slot:M1:12'}
                    if active:
                        selection['activityId'] = active
                    client = MagicMock()
                    client.with_options.return_value = client
                    evidence = 'Synthetic survey: 40 invited; 24 unique respondents; 18 supporters.'
                    citation = dict(title='Synthetic case', pointId=None, pointTitle=None, pointNumber=None,
                        reference='PDF page 5', moduleId='M1', weekId=tools.context['weekId'],
                        physicalWeekId=tools.context.get('_physicalWeekId'), componentId='reading',
                        action=dict(kind='activity', componentId='reading', moduleId='M1',
                            weekId=tools.context['weekId'], label='Synthetic case'))
                    def retrieve(query, point_id, component_id):
                        self.assertEqual(query, QUESTION)
                        self.assertEqual(component_id, active or '')
                        tools.retriever.citations['S1'] = citation
                        return {'sources': [dict(id='S1', **citation, excerpt=evidence)],
                            'retrieval': {'attempted': True, 'status': 'searched'}}
                    def respond(**request):
                        self.assertIn(evidence, json.dumps(request['messages']))
                        self.assertIn('BEGIN SOURCE [S1]', request['messages'][-1]['content'])
                        self.assertNotIn('tools', request)
                        self.assertFalse(request['store'])
                        return stream([chunk('40 invited, 24 unique respondents, 18 supporters [S1].'), chunk(finish='stop')])
                    client.chat.completions.create.side_effect = respond
                    request = RequestFactory().post('/ai/', json.dumps({'selection': selection,
                        'messages': [{'role': 'user', 'content': QUESTION}]}), content_type='application/json')
                    request._dont_enforce_csrf_checks = True
                    with patch.object(views, 'authenticate_request', return_value=account()), \
                         patch.object(views, 'allowed', return_value=True), \
                         patch('learner_api.studio_eligibility.require_studio_module', return_value='M1'), \
                         patch.object(views, 'configured_client', return_value=(client, 'scripted-provider')), \
                         patch('learner_api.studio_ai.teaching_context.resolve_teaching', return_value=tools.context) as resolve, \
                         patch.object(views, 'resolve', side_effect=AssertionError('Wrong long-question route')), \
                         patch.object(views, 'AuthorizedTools', return_value=tools), \
                         patch.object(tools.retriever, 'search', side_effect=retrieve) as search:
                        response = views.chat(request, kind, 7)
                        events = [json.loads(line) for line in b''.join(response.streaming_content).splitlines()]
                    resolve.assert_called_once_with(account(), kind, 7, selection, question=QUESTION)
                    search.assert_called_once_with(QUESTION, '', active or '')
                    client.chat.completions.create.assert_called_once()
                    self.assertEqual(events[-1]['type'], 'done')
                    self.assertEqual(events[-1]['sources'], [dict(id='S1', **citation)])
