import copy
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from django.test import SimpleTestCase, RequestFactory, Client, AsyncRequestFactory
from asgiref.sync import sync_to_async
from old_otjh.service import ServiceError
from . import context, views
from .agent import stream_answer
from .navigation import destination
from .provider import ProviderUnavailable, configured_client
from .tools import AuthorizedTools


def fixture(module='M1', number=2):
    week = dict(id=f'slot:{module}:{number}', moduleId=module, weekId=f'W{number}',
        slotNumber=number, weekNumber=number, kind='live-session', title=f'Week {number}')
    rows = [dict(id='reading', title='KBC Book Reading', type='reading', status='completed',
        expectedHours=1, contentAvailable=True, pointNumber=2, studio={'weeklyRole': 'chapter_reading'},
        contentHtml='PRIVATE BODY', quizAnswers=['PROTECTED'], email='private@example.test'),
        dict(id='podcast', title='Weekly podcast', type='audio', status='not-started', expectedHours=None,
            contentAvailable=True, studio={'weeklyRole': 'podcast'}),
        dict(id='quiz', title='Knowledge check', type='quiz', isQuiz=True, status='not-started',
            expectedHours=None, contentAvailable=True, pointNumber=2),
        dict(id='guide', title='Guide only', type='reading', status='not-started', studio={'navigationOnly': True}),
        dict(id='locked', title='Unavailable activity', type='reading', status='not-started', contentAvailable=False)]
    points = [dict(id='P2', title='Learning Point 2', componentIds=['reading', 'quiz', 'foreign'])]
    plan = dict(modules=[dict(id=module, title='Synthetic module')], weeks=[week],
        selectedWeek=dict(weekId=week['id'], activities=rows))
    return plan, week, rows, points


def account(role='learner', subject=7):
    return SimpleNamespace(id=10, role=role, subject_id=subject)


def toolset(kind='commercial'):
    plan, week, rows, points = fixture()
    return AuthorizedTools(account(), kind, 7, context.project(kind, plan, week, rows, points))


class ContextTests(SimpleTestCase):
    def test_metadata_excludes_secrets_unassigned_ids_guidance_and_assessment_content(self):
        tools = toolset()
        encoded = json.dumps(tools.context)
        for protected in ('PRIVATE BODY', 'PROTECTED', 'private@example', 'foreign', 'Guide only'):
            self.assertNotIn(protected, encoded)
        self.assertEqual(tools.context['learningPoints'][0]['componentIds'], ['reading', 'quiz'])

    def test_selected_week_module_and_both_learner_types(self):
        for kind in ('commercial', 'apprenticeship'):
            for module, number in [('M1', 2), ('M1', 4), ('M2', 1)]:
                plan, week, rows, points = fixture(module, number)
                projected = context.project(kind, plan, week, rows, points, 'reading')
                self.assertEqual(projected['weekId'], f'slot:{module}:{number}')
                self.assertEqual(projected['moduleId'], module)
                self.assertEqual(projected['learnerType'], kind)
                self.assertEqual(projected['activeActivityId'], 'reading')

    def test_required_optional_and_existing_completion(self):
        activities = {a['id']: a for a in toolset().context['activities']}
        self.assertTrue(activities['reading']['required'])
        self.assertTrue(activities['quiz']['required'])
        self.assertFalse(activities['podcast']['required'])
        self.assertEqual(activities['reading']['status'], 'completed')

    def test_unassigned_active_activity_is_denied(self):
        with self.assertRaises(ServiceError):
            context.project('commercial', *fixture(), active_id='other-learner')

    def test_resolver_calls_existing_selected_projection_once_and_scopes_points(self):
        plan, week, rows, points = fixture()
        model = MagicMock()
        with patch.object(context.canonical_learning, 'require_profile', return_value={'id': 70, 'learner_type': 'commercial'}), \
             patch.dict(context.SOURCE_MODELS, {'commercial': model}), \
             patch.object(context, 'read_dashboard_weekly', return_value=plan) as read, \
             patch.object(context, 'read_configurations', return_value={'W2': {'moduleId': 'M1', 'points': points}}) as configurations:
            projected = context.resolve(account(), 'commercial', 7, {'moduleId': 'M1', 'weekId': 'slot:M1:2'})
        self.assertEqual(projected['weekId'], 'slot:M1:2')
        read.assert_called_once()
        self.assertFalse(read.call_args.kwargs['prefer_current'])
        self.assertTrue(read.call_args.kwargs['home_projection'])
        self.assertEqual(read.call_args.kwargs['week_id'], 'slot:M1:2')
        configurations.assert_called_once_with(['W2'])

    def test_canonical_kind_mismatch_fails_before_plan_reads(self):
        with patch.object(context.canonical_learning, 'require_profile', return_value={'id': 70, 'learner_type': 'apprenticeship'}), \
             patch.object(context, 'read_dashboard_weekly') as read:
            with self.assertRaises(ServiceError):
                context.resolve(account(), 'commercial', 7, {'moduleId': 'M1', 'weekId': 'slot:M1:2'})
        read.assert_not_called()


class ToolTests(SimpleTestCase):
    def test_tutor_conversation_uses_verified_assigned_reading_relationships(self):
        plan, week, rows, points = fixture()
        rows.append(dict(id='narration', title='Discuss the plan', type='audio', status='not-started',
            contentAvailable=True, sourceContentType='point_narrated', sourceReadingComponentIds=['reading', 'foreign']))
        projected = context.project('commercial', plan, week, rows, points)
        tools = AuthorizedTools(account(), 'commercial', 7, projected)
        found = tools.execute('find_assigned_activity', {'query': 'Tutor conversation'})
        self.assertEqual([a['id'] for a in found], ['narration'])
        self.assertEqual(found[0]['readingComponentIds'], ['reading'])
        action = tools.execute('get_navigation_destination', {'target_type': 'activity', 'target_id': 'narration'})
        self.assertEqual(action['componentId'], 'narration')
        self.assertEqual(action['label'], 'Open Tutor Conversation')
        rows[-1]['sourceReadingComponentIds'] = ['foreign']
        missing = context.project('commercial', plan, week, rows, points)
        self.assertFalse(next(a for a in missing['activities'] if a['id'] == 'narration')['tutorConversation'])
        rows[-1].update(sourceReadingComponentIds=[], additionalPointReadingRoomIds=['reading'])
        additional = context.project('commercial', plan, week, rows, points)
        self.assertTrue(next(a for a in additional['activities'] if a['id'] == 'narration')['tutorConversation'])
        rows[-1]['sourceContentType'] = 'podcast'
        ordinary = context.project('commercial', plan, week, rows, points)
        self.assertFalse(next(a for a in ordinary['activities'] if a['id'] == 'narration')['tutorConversation'])

    def test_five_read_tools_and_validated_navigation(self):
        tools = toolset()
        self.assertEqual(tools.execute('get_current_week_context', {})['weekNumber'], 2)
        self.assertEqual(tools.execute('get_learning_points', {})[0]['number'], 2)
        self.assertEqual(tools.execute('find_assigned_activity', {'query': 'podcast'})[0]['id'], 'podcast')
        self.assertEqual(tools.execute('get_activity_details', {'activity_id': 'reading'})['status'], 'completed')
        action = tools.execute('get_navigation_destination', {'target_type': 'activity', 'target_id': 'reading'})
        self.assertEqual(action['label'], 'Open Reading Room')
        self.assertNotIn('url', action)
        self.assertEqual(tools.actions, [action])

    def test_unauthorized_or_arbitrary_tool_actions_fail_closed(self):
        for target in ('foreign', 'https://evil.test', 'locked', 'guide'):
            self.assertIsNone(destination(toolset().context, 'activity', target))
        tools = toolset()
        for name in ('execute_sql', 'complete_activity', 'book_meeting', 'award_hours'):
            self.assertIn('error', tools.execute(name, {}))
        self.assertIn('error', tools.execute('get_activity_details', {'activity_id': 'reading', 'learner_id': '8'}))
        tools.account.subject_id = 8
        with self.assertRaises(ServiceError): tools.execute('get_current_week_context', {})

    def test_tool_calls_reuse_authorized_context_without_another_database_read(self):
        tools = toolset()
        with patch.object(context, 'read_dashboard_weekly') as read:
            for _ in range(12): tools.execute('get_current_week_context', {})
            self.assertIn('error', tools.execute('get_current_week_context', {}))
        read.assert_not_called()

    def test_point_action_is_an_assigned_member(self):
        action = destination(toolset().context, 'point', 'P2')
        self.assertEqual(action['componentId'], 'reading')
        self.assertEqual(action['kind'], 'point')


class EndpointTests(SimpleTestCase):
    def setUp(self):
        self.enterContext(patch('learner_api.studio_eligibility.require_studio_module', return_value='M1'))
        views._rates.clear()
        self.factory = RequestFactory()
        self.body = {'selection': {'moduleId': 'M1', 'weekId': 'slot:M1:2'},
            # Provider lifecycle tests stay on an educational turn. Next-activity
            # questions now have a separate zero-provider regression suite.
            'messages': [{'role': 'user', 'content': 'Explain risk management.'}]}

    def request(self, actor, body=None):
        request = self.factory.post('/ai/commercial/7/', json.dumps(body or self.body), content_type='application/json')
        request._dont_enforce_csrf_checks = True
        with patch.object(views, 'authenticate_request', return_value=actor):
            return views.chat(request, 'commercial', 7)

    def test_authentication_and_cross_learner_denial_before_context_or_provider(self):
        with patch.object(views, 'resolve') as resolve, patch.object(views, 'configured_client') as provider:
            for actor, expected in [(None, 401), (account(subject=8), 404), (account(role='employer'), 403)]:
                self.assertEqual(self.request(actor).status_code, expected)
            resolve.assert_not_called(); provider.assert_not_called()

    def test_csrf_required_even_though_agent_is_read_only(self):
        # Exercise the endpoint's CSRF guard with an authenticated actor; the
        # global session middleware otherwise rejects this synthetic user first.
        request = self.factory.post('/learner_api/studio/commercial/7/ai/',
                                    self.body, content_type='application/json')
        with patch.object(views, 'authenticate_request', return_value=account()), patch.object(views, 'resolve') as resolve:
            response = views.chat(request, 'commercial', 7)
        self.assertEqual(response.status_code, 403)
        resolve.assert_not_called()

    def test_input_limits_and_identity_injection_rejected(self):
        for mutate in (lambda b: b.update(learnerId=8), lambda b: b['messages'][0].update(role='system'),
                lambda b: b['messages'][0].update(content='x' * 3001), lambda b: b['selection'].update(activityId='')):
            body = copy.deepcopy(self.body); mutate(body)
            with patch.object(views, 'configured_client') as provider:
                self.assertEqual(self.request(account(), body).status_code, 400)
                provider.assert_not_called()

    def test_rate_limit_no_shared_cache_write(self):
        for _ in range(8): self.assertTrue(views.allowed(10))
        self.assertFalse(views.allowed(10))
        self.assertTrue(views.allowed(11))
        response = self.request(account())
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response['Retry-After'], '60')

    def test_configuration_failure_and_stream_errors_are_safe(self):
        with patch.object(views, 'configured_client', side_effect=ProviderUnavailable('Not configured')):
            self.assertEqual(self.request(account()).status_code, 503)
        client = MagicMock()
        with patch.object(views, 'configured_client', return_value=(client, 'mock-model')), \
             patch.object(views, 'resolve', return_value=toolset().context), \
             patch.object(views, 'stream_answer', side_effect=RuntimeError('SECRET API KEY')):
            response = self.request(account())
            payload = b''.join(response.streaming_content).decode()
        self.assertIn('"type": "error"', payload)
        self.assertNotIn('SECRET', payload)
        self.assertEqual(response['Cache-Control'], 'private, no-store')
        client.close.assert_called_once()

    def test_successful_stream_closes_client_and_no_persistence(self):
        client = MagicMock()
        events = [dict(type='delta', text='Your reading is complete.'), dict(type='done', actions=[])]
        with patch.object(views, 'configured_client', return_value=(client, 'mock-model')), \
             patch.object(views, 'resolve', return_value=toolset().context) as resolve, \
             patch.object(views, 'stream_answer', return_value=(event for event in events)):
            response = self.request(account())
            payload = [json.loads(line) for line in b''.join(response.streaming_content).splitlines()]
        self.assertEqual(payload[1:], events)
        resolve.assert_called_once(); client.close.assert_called_once()


class ProviderTests(SimpleTestCase):
    def setUp(self):
        self.enterContext(patch('learner_api.studio_eligibility.require_studio_module', return_value='M1'))

    async def test_asgi_uses_native_async_sdk_stream_and_closes_on_disconnect(self):
        client = MagicMock(); client.close = AsyncMock()
        message = SimpleNamespace(tool_calls=[])
        stream = MagicMock()
        async def chunks():
            yield SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content='Hello'), finish_reason=None)])
            yield SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content=' learner'), finish_reason=None)])
        stream.__aenter__ = AsyncMock(return_value=stream)
        stream.__aexit__ = AsyncMock(return_value=False)
        stream.__aiter__.side_effect = chunks
        client.chat.completions.create = AsyncMock(return_value=stream)
        views._rates.clear()
        with patch.object(views, 'authenticate_request', return_value=account()), \
             patch.object(views, 'resolve', return_value=toolset().context), \
             patch.object(views, 'configured_client', return_value=(client, 'mock-model')) as configure:
            request = AsyncRequestFactory().post('/ai/commercial/7/', {'selection': {'moduleId': 'M1', 'weekId': 'slot:M1:2'},
                'messages': [{'role': 'user', 'content': 'Hello'}]}, content_type='application/json')
            request._dont_enforce_csrf_checks = True
            response = await sync_to_async(views.chat)(request, 'commercial', 7)
            self.assertTrue(response.is_async)
            configure.assert_called_once_with(async_mode=True)
            iterator = response._iterator
            self.assertIn('status', await anext(iterator))
            self.assertIn('Hello', await anext(iterator))
            await iterator.aclose()
        client.close.assert_awaited_once()
        stream.__aexit__.assert_awaited_once()
        self.assertEqual(client.chat.completions.create.await_count, 1)

    def test_configuration_has_no_default_live_fallback(self):
        with patch.dict('os.environ', {}, clear=True):
            with self.assertRaises(ProviderUnavailable): configured_client()

    def test_mocked_sdk_tool_round_and_real_delta_protocol(self):
        client = MagicMock(); client.with_options.return_value = client
        tool_message = MagicMock()
        tool_message.tool_calls = [SimpleNamespace(id='call1', function=SimpleNamespace(name='get_navigation_destination',
            arguments=json.dumps(dict(target_type='activity', target_id='reading'))))]
        tool_message.model_dump.return_value = {'role': 'assistant', 'content': None, 'tool_calls': []}
        no_tools = SimpleNamespace(tool_calls=[])
        stream = MagicMock()
        stream.__enter__.return_value = iter([SimpleNamespace(choices=[SimpleNamespace(
            delta=SimpleNamespace(content=text), finish_reason=None)]) for text in ('Open your ', 'assigned reading.')])
        # AI-03 streams tool calls too: no discarded non-streaming planning answer.
        tool_stream = MagicMock()
        tool_stream.__enter__.return_value = iter([SimpleNamespace(choices=[SimpleNamespace(
            delta=SimpleNamespace(content=None, tool_calls=[SimpleNamespace(index=0, id='call1',
                function=tool_message.tool_calls[0].function)]), finish_reason='tool_calls')])])
        client.chat.completions.create.side_effect = [tool_stream, stream]
        tools = toolset()
        events = list(stream_answer(client, 'mock-model', tools, [{'role': 'user', 'content': 'Find reading'}]))
        self.assertEqual([e['text'] for e in events[:-1]], ['Open your ', 'assigned reading.'])
        self.assertEqual(events[-1]['actions'][0]['componentId'], 'reading')
        self.assertEqual(client.chat.completions.create.call_count, 2)
        for call in client.chat.completions.create.call_args_list:
            self.assertFalse(call.kwargs['store'])
            self.assertLessEqual(call.kwargs['max_completion_tokens'], 1200)

    def test_deadline_prevents_provider_call(self):
        client = MagicMock()
        with self.assertRaises(ProviderUnavailable): list(stream_answer(client, 'mock', toolset(), [], deadline=1))
        client.with_options.assert_not_called()
