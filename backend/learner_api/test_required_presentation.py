import copy
import json
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import MagicMock, patch

from django.core.cache import cache
from django.db import DatabaseError, connections
from django.db.utils import ConnectionHandler
from django.http import JsonResponse
from django.test import RequestFactory

from .learner_presentation import learner_presentation_settings, required_only
from .required_activity_presentation import my_learning_projection, present_activities, required_rows, required_legacy_rows, weekly_projection, weekly_groups
from .response_cache import cached_learner_read


class PresentationTests(TestCase):
    def setUp(self):
        config = {'ENGINE': 'django.db.backends.sqlite3', 'NAME': ':memory:'}
        db = ConnectionHandler({'default': dict(config), 'enrolment': dict(config)})['enrolment']
        self.addCleanup(connections.__setitem__, 'enrolment', connections['enrolment'])
        connections['enrolment'] = db
        db.ensure_connection()
        self.addCleanup(db.connection.close)
        self.sql = db.connection.execute
        self.sql("ATTACH DATABASE ':memory:' AS Learner")
        self.sql("ATTACH DATABASE ':memory:' AS enrolment")
        self.sql('CREATE TABLE enrolment.Created_users (id INTEGER PRIMARY KEY, Learner_type TEXT)')
        self.sql("INSERT INTO enrolment.Created_users VALUES (11,'commercial'),(12,'apprenticeship')")
        self.sql('CREATE TABLE Learner.presentation_settings (enrolment_id INTEGER PRIMARY KEY, required_activities_only BOOLEAN NOT NULL DEFAULT false, updated_by BIGINT, updated_at TEXT)')
        self.factory = RequestFactory()
        self.admin = SimpleNamespace(pk=9, role='admin')
        self.enterContext(patch('login.permissions.authenticate_request', side_effect=lambda request: getattr(request, 'login_account', None)))
        cache.clear()

    def request(self, pk=11, enabled=None, actor='admin', csrf=True, data=None):
        if enabled is None and data is None:
            request = self.factory.get('/')
        else:
            token_request = self.factory.get('/')
            token_request.login_account = self.admin
            token = json.loads(learner_presentation_settings(token_request, pk).content)['csrfToken']
            request = self.factory.put('/', data=data if data is not None else {'showRequiredActivitiesOnly': enabled}, content_type='application/json')
            if csrf:
                request.COOKIES['csrftoken'] = token_request.META['CSRF_COOKIE']
                request.META['HTTP_X_CSRFTOKEN'] = token
        if actor:
            request.login_account = self.admin if actor == 'admin' else SimpleNamespace(pk=10, role=actor)
        return learner_presentation_settings(request, pk)

    def test_defaults_canonical_identity_persistence_and_independent_disable(self):
        before = self.sql('SELECT * FROM enrolment.Created_users').fetchall()
        for learner, other in ((11, 12), (12, 11)):
            with self.subTest(learner=learner):
                self.assertFalse(required_only(learner))
                self.assertEqual(self.request(learner, True).status_code, 200)
                self.assertTrue(required_only(learner))
                self.assertFalse(required_only(other))
                self.assertTrue(json.loads(self.request(learner).content)['showRequiredActivitiesOnly'])
                self.assertEqual(self.request(learner, False).status_code, 200)
                self.assertFalse(required_only(learner))
        self.assertEqual(self.sql('SELECT * FROM enrolment.Created_users').fetchall(), before)

    def test_admin_only_and_csrf(self):
        for actor in ('learner', 'staff', 'coach', 'employer', None):
            with self.subTest(actor=actor):
                self.assertEqual(self.request(enabled=True, actor=actor).status_code, 403 if actor else 401)
        self.assertEqual(self.request(enabled=True, csrf=False).status_code, 403)
        self.assertFalse(required_only(11))

    def test_boolean_only_and_missing_learner(self):
        for value in ('true', 1, None, [], {}):
            self.assertEqual(self.request(data={'showRequiredActivitiesOnly': value}).status_code, 400)
        self.assertEqual(self.request(data={'showRequiredActivitiesOnly': True, 'learnerId': 12}).status_code, 400)
        self.assertEqual(self.request(999).status_code, 404)

    def test_absent_table_is_off_but_write_is_visible_failure(self):
        self.sql('DROP TABLE Learner.presentation_settings')
        self.assertFalse(required_only(11))
        self.assertEqual(self.request(enabled=True).status_code, 503)

    def test_both_presentations_recheck_policy_after_cached_unfiltered_read(self):
        for projection, payload, rows in (
            (weekly_projection, {'selectedWeek': {'activities': [
                {'id': 'R', 'expectedHours': 1, 'type': 'reading'}, {'id': 'O', 'expectedHours': 0, 'type': 'reading'}]}, 'progress': 50},
             lambda result: result['selectedWeek']['activities']),
            (my_learning_projection, {'detail': {'components': [
                {'componentId': 'R', 'expectedOtjh': 1, 'type': 'reading'}, {'componentId': 'O', 'expectedOtjh': 0, 'type': 'reading'}]}, 'progress': 50},
             lambda result: result['detail']['components']),
        ):
            calls = []
            @present_activities(projection)
            @cached_learner_read('test-presentation', default_ttl=60)
            def view(request, kind, pk):
                calls.append(pk)
                return JsonResponse(payload)
            def read(pk, query='?requiredOnly=false&filter=all'):
                return json.loads(view(self.factory.get(f'/view/{pk}/{query}'), kind='commercial', pk=pk).content)
            cache.clear()
            self.assertEqual(len(rows(read(11))), 2)
            self.request(enabled=True)
            self.assertEqual(len(rows(read(11))), 1)
            self.assertEqual(read(11)['progress'], 50)
            self.assertEqual(len(rows(read(12))), 2)
            self.assertTrue(read(11)['showRequiredActivitiesOnly'])
            self.request(enabled=False)
            self.assertEqual(len(rows(read(11))), 2)
            self.assertFalse(read(11)['showRequiredActivitiesOnly'])

    def test_policy_read_failure_does_not_return_optional_lists(self):
        @present_activities(weekly_projection)
        def view(request, **kwargs):
            return JsonResponse({'selectedWeek': {'activities': [{'id': 'O', 'expectedHours': 0}]}})
        with patch('learner_api.required_activity_presentation.required_only', side_effect=DatabaseError('unavailable')):
            response = view(self.factory.get('/'), pk=11)
        self.assertEqual(response.status_code, 503)
        self.assertNotIn('activities', json.loads(response.content))

    def test_existing_classification_and_point_quiz_scope(self):
        rows = [
            {'componentId': 'R', 'type': 'reading', 'expectedOtjh': 1, 'pointNumber': 1, 'moduleId': 'M', 'weekId': 'W'},
            {'componentId': 'Q', 'isQuiz': True, 'expectedOtjh': 0, 'pointNumber': 1, 'moduleId': 'M', 'weekId': 'W'},
            {'componentId': 'OTHER', 'isQuiz': True, 'expectedOtjh': 0, 'pointNumber': 1, 'moduleId': 'M', 'weekId': 'OTHER'},
            {'componentId': 'OPTIONAL', 'type': 'video', 'optionalVideo': True, 'expectedOtjh': 2},
            *[{'componentId': f'INVALID-{i}', 'expectedOtjh': hours} for i, hours in enumerate((None, 0, -1, '2', True))],
        ]
        self.assertEqual([row['componentId'] for row in required_rows(rows)], ['R', 'Q'])

    def test_shared_browser_classification_contract(self):
        fixture_file = Path(__file__).resolve().parents[2] / 'frontend/src/test/requiredPresentationFixtures.json'
        for fixture in json.loads(fixture_file.read_text(encoding='utf-8')):
            with self.subTest(fixture=fixture['name']):
                config = {'moduleId': fixture['moduleId'], 'points': fixture['points']}
                groups = weekly_groups(fixture, fixture['activities'], config)
                selected = weekly_projection({'selectedWeek': {'activities': fixture['activities']}}, groups)
                self.assertEqual(selected['requiredActivityIds'], fixture['expected'])

    def test_existing_legacy_companion_pairing_is_preserved(self):
        parent = {'activity_id': 'R', 'catalogue_kind': 'material', 'category': 'Reading + Quiz',
                  'group_id': 1, 'planned_hours_mapped': True, 'planned': 1}
        quiz = {'activity_id': 'Q', 'catalogue_kind': 'quiz', 'source_material_activity_id': 'R',
                'group_id': 1, 'planned_hours_mapped': True, 'planned': 0}
        self.assertEqual(required_legacy_rows([parent, quiz]), [parent, quiz])
        self.assertEqual(required_legacy_rows([{**parent, 'planned': 0}, {**quiz, 'planned': 2}]), [])
        unrelated = {**quiz, 'group_id': 2}
        self.assertEqual(required_legacy_rows([parent, unrelated]), [parent])
        payload = my_learning_projection({'detail': {'components': []}, 'activity': {'activities': [parent, quiz]}})
        self.assertEqual(payload['progressFacts']['activity']['activities'][1]['source_material_activity_id'], 'R')

    def test_metrics_evidence_and_source_payload_unchanged(self):
        payload = {'detail': {'components': [
            {'componentId': 'R', 'component': 'Core', 'expectedOtjh': 1},
            {'componentId': 'O', 'component': 'Optional secret title', 'expectedOtjh': 0, 'contentHtml': '<p>Lesson</p>', 'resourceUrl': '/optional.pdf'}],
            'quizAttempts': [], 'videoProgress': [], 'componentProgress': [{'componentId': 'O', 'completed': True, 'ksbs': ['K1']}]},
            'activity': {'activities': [{'activity_id': 'L', 'activity': 'Optional history', 'planned': 2, 'planned_hours_mapped': False}], 'actual_total': 4},
            'metadata': {'module_credits': {'current:M': {'progress': 50, 'actualHours': 4}}},
            'sessions': [{'id': 'unchanged'}]}
        before = copy.deepcopy(payload)
        projected = my_learning_projection(payload)
        self.assertEqual(payload, before)
        self.assertEqual(projected['detail']['componentProgress'], before['detail']['componentProgress'])
        self.assertEqual(projected['metadata'], before['metadata'])
        self.assertEqual(projected['sessions'], before['sessions'])
        self.assertEqual(projected['activity']['actual_total'], 4)
        self.assertEqual(projected['activity']['activities'], [])
        self.assertEqual(len(projected['progressFacts']['detail']['components']), 2)
        for text in ('Optional secret title', 'Optional history', '/optional.pdf', '<p>Lesson</p>'):
            self.assertNotIn(text, json.dumps(projected))

    def test_authorized_weekly_boundary_preserves_unrelated_activity_reader(self):
        from . import dashboard_weekly as weekly
        from .required_activity_presentation import weekly_learning_presentation
        payload = {'modules': [], 'weeks': [], 'selectedWeek': {'activities': [
            {'id': 'R', 'type': 'reading', 'expectedHours': 1},
            {'id': 'O', 'type': 'reading', 'expectedHours': 0}]}}
        model = MagicMock()
        model.DoesNotExist = type('Missing', (Exception,), {})
        request = self.factory.get('/learner_api/weekly-presentation/commercial/11/?filter=all&requiredOnly=false')
        request.login_account = self.admin
        self.request(enabled=True)
        with patch.dict(weekly.SOURCE_MODELS, {'commercial': model}), patch.object(weekly, 'read_dashboard_weekly', return_value=payload):
            projected = weekly_learning_presentation(request, 'commercial', 11)
            self.assertEqual([row['id'] for row in json.loads(projected.content)['selectedWeek']['activities']], ['R'])
            original = weekly.dashboard_weekly(request, kind='commercial', pk=11)
            self.assertEqual([row['id'] for row in json.loads(original.content)['selectedWeek']['activities']], ['R', 'O'])
            anonymous = self.factory.get('/learner_api/weekly-presentation/commercial/11/')
            self.assertEqual(weekly_learning_presentation(anonymous, 'commercial', 11).status_code, 401)

    def test_my_learning_endpoint_cannot_opt_out_and_shared_reader_stays_full(self):
        from . import my_learning
        from .required_activity_presentation import my_learning_presentation
        payload = {'subjectId': 'current:M', 'detail': {'components': [
            {'componentId': 'R', 'type': 'reading', 'expectedOtjh': 1},
            {'componentId': 'O', 'type': 'reading', 'expectedOtjh': 0}]}, 'activity': None}
        model = MagicMock()
        model.DoesNotExist = type('Missing', (Exception,), {})
        self.request(enabled=True)
        request = self.factory.get('/learner_api/my-learning/commercial/11/modules/current:M/?showRequiredActivitiesOnly=false')
        request.login_account = self.admin
        with patch.dict(my_learning.SOURCE_MODELS, {'commercial': model}), \
                patch.object(my_learning.canonical, 'require_profile', return_value={}), \
                patch.object(my_learning, 'read_module', return_value=payload) as reader:
            response = my_learning_presentation(request, kind='commercial', pk=11, subject_id='current:M')
            self.assertEqual(response.status_code, 200)
            self.assertEqual(len(json.loads(response.content)['detail']['components']), 1)
            self.assertEqual(len(reader.return_value['detail']['components']), 2)
            original = my_learning.my_learning(request, kind='commercial', pk=11, subject_id='current:M')
            self.assertEqual(len(json.loads(original.content)['detail']['components']), 2)
        self.assertEqual(my_learning_presentation(self.factory.get('/'), kind='commercial', pk=11, subject_id='current:M').status_code, 401)

    def test_dashboard_presentation_preserves_all_module_access_and_selected_week(self):
        from . import dashboard_weekly as weekly
        from .required_activity_presentation import dashboard_weekly_presentation
        payload = {'modules': [{'id': 'OUTSIDE-STUDIO', 'title': 'Sample module'}], 'weeks': [],
                   'selectedWeek': {'summary': {'otjhHours': 3}, 'activities': [
                       {'id': 'R', 'type': 'reading', 'expectedHours': 1},
                       {'id': 'O', 'type': 'podcast', 'expectedHours': 0}]}}
        model = MagicMock()
        model.DoesNotExist = type('Missing', (Exception,), {})
        for kind, pk in (('commercial', 11), ('apprenticeship', 12)):
            self.request(pk, True)
            for selected in (None, 'slot:OUTSIDE-STUDIO:2'):
                with self.subTest(kind=kind, selected=selected):
                    request = self.factory.get(f'/learner_api/dashboard-weekly-presentation/{kind}/{pk}/',
                        {'moduleId': 'OUTSIDE-STUDIO', 'navigation': 'module', 'preferCurrent': '0',
                         'filter': 'all', **({'weekId': selected} if selected else {})})
                    request.login_account = self.admin
                    with patch.dict(weekly.SOURCE_MODELS, {kind: model}), \
                            patch.object(weekly, 'read_dashboard_weekly', return_value=payload) as reader:
                        result = dashboard_weekly_presentation(request, kind, pk)
                        self.assertEqual(result.status_code, 200)
                        body = json.loads(result.content)
                        self.assertEqual([row['id'] for row in body['selectedWeek']['activities']], ['R'])
                        self.assertEqual(body['modules'], payload['modules'])
                        self.assertEqual(body['selectedWeek']['summary'], payload['selectedWeek']['summary'])
                        self.assertEqual(reader.call_args.kwargs['week_id'], selected)
                        self.assertEqual(reader.call_args.kwargs['module_id'], 'OUTSIDE-STUDIO')
                        self.assertNotIn('home_projection', reader.call_args.kwargs)
                        self.assertNotIn('studio_kind', reader.call_args.kwargs)
                        self.assertEqual(len(payload['selectedWeek']['activities']), 2)
                    self.assertEqual(dashboard_weekly_presentation(self.factory.get('/'), kind, pk).status_code, 401)
            self.request(pk, False)
            cache.clear()
            with patch.dict(weekly.SOURCE_MODELS, {kind: model}), patch.object(weekly, 'read_dashboard_weekly', return_value=payload):
                body = json.loads(dashboard_weekly_presentation(request, kind, pk).content)
                self.assertEqual(len(body['selectedWeek']['activities']), 2)
                self.assertFalse(body['showRequiredActivitiesOnly'])
