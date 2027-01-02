"""Scoped prerequisites and default-contract parity, with no persistence or IO."""
import copy
import json
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.db import DatabaseError
from django.test import RequestFactory, SimpleTestCase
from login import permissions
from old_otjh.service import ServiceError
from . import learner_detail as reader, studio_quiz


def payload():
    return {'id': '19', 'name': 'Test learner', 'programme': 'Programme', 'ksbs': ['K1'],
        'modules': ['Module', 'Other'],
        'week': [{'moduleId': 'M', 'weekId': 'W', 'module': 'Module', 'week': 'Week'},
                 {'moduleId': 'OTHER', 'weekId': 'OTHER'}],
        'components': [{'componentId': 'C', 'isQuiz': True, 'quizMeta': {'quizId': 7},
                        'moduleId': 'M', 'weekId': 'W', 'module': 'Module', 'week': 'Week',
                        'reflectionRequired': False, 'expectedOtjh': 0,
                        'previousLearning': {'completed': True}, 'ksbMappings': ['K1']}],
        'quizAttempts': [{'quizId': 7, 'componentId': 'C', 'attempt': 2, 'passed': True},
                         {'quizId': 7, 'componentId': 'OLD', 'attempt': 1, 'passed': False},
                         {'quizId': 8, 'componentId': 'OTHER', 'attempt': 1}],
        'componentProgress': [{'componentId': 'C'}, {'componentId': 'OTHER'}],
        'componentMarkingStatus': {'C': {'status': 'accepted'}, 'OTHER': {'status': 'referred'}},
        'accessGate': {'blocked': False}, 'learningAccess': {'open': True}}


class StudioQuizProjectionTests(SimpleTestCase):
    def test_canonical_component_resolver_filters_sql_and_preserves_selected_metadata(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        plan = [{'moduleId': 'M', 'weeks': [{'weekId': 'W', 'components': [
            {'componentId': 'C'}, {'componentId': 'OTHER'}]}]}]
        rows = [('C', 'W', 'M', 'quiz', 'Selected', '', {'linkedQuizId': 7}, None,
                 1, None, False, 'Canonical reflection', False),
                ('OTHER', 'W', 'M', 'reading', 'Other', '', {}, None, 2, None, False, None, False)]
        queried_ids = []
        def fetch_rows():
            sql, params = cursor.execute.call_args.args
            if 'SELECT m.module_catalogue_id, m.title' in sql:
                return [('M', 'Module')]
            if 'FROM curriculum.weeks WHERE' in sql:
                return [('W', 'M', 'Week', 1, 1)]
            if 'FROM curriculum.components WHERE' in sql:
                queried_ids.append(params[0])
                return [row for row in rows if row[0] in params[0]]
            if 'FROM curriculum.quizzes' in sql:
                return [(7, 'Quiz', [], 10, 'minutes')]
            return []
        cursor.fetchall.side_effect = fetch_rows
        with patch.object(reader, 'connections', {'enrolment': connection}), patch.object(
                reader, 'read_sql', side_effect=lambda sql, *_: sql):
            full = reader._resolve_from_master([], [], [], assigned_modules=plan,
                compact=True, strict=True, plan_owned_only=True)[2]
            scoped = reader._resolve_from_master([], [], [], assigned_modules=plan,
                compact=True, strict=True, plan_owned_only=True, selected_component_ids=['C'])[2]
            denied = reader._resolve_from_master([], [], [], assigned_modules=plan,
                compact=True, strict=True, plan_owned_only=True, selected_component_ids=['FOREIGN'])[2]
        self.assertEqual(scoped, [full[0]])
        self.assertTrue(scoped[0]['isQuiz'])
        self.assertEqual(scoped[0]['quizMeta']['quizId'], 7)
        self.assertEqual(queried_ids, [['C', 'OTHER'], ['C']])
        self.assertEqual(denied, [])

    def test_scoped_builder_keeps_selected_requirements_history_and_completion(self):
        original = payload()
        with patch.object(studio_quiz, 'build_learner_detail', return_value=copy.deepcopy(original)) as build:
            result = studio_quiz.read_studio_quiz_requirements('source', 19, 'C', '7')
        build.assert_called_once_with('source', 19, compact=True, read_only=True, quiz_view=True,
            activity_component_id='C', optimize_quiz_read=True, selected_quiz_only=True)
        for key in ('id', 'name', 'programme', 'ksbs', 'components', 'accessGate', 'learningAccess'):
            self.assertEqual(result[key], original[key])
        self.assertEqual(result['quizAttempts'], original['quizAttempts'][:2])
        self.assertEqual(result['componentProgress'], [{'componentId': 'C'}])
        self.assertEqual(result['componentMarkingStatus'], {'C': {'status': 'accepted'}})
        self.assertEqual(result['week'], original['week'][:1])

    def test_locked_and_available_decisions_are_preserved_without_reinterpreting_rules(self):
        for blocked in (False, True):
            original = payload()
            original['accessGate'] = {'blocked': blocked, 'reason': 'existing prerequisite'}
            original['learningAccess'] = {'open': not blocked, 'status': 'canonical'}
            with self.subTest(blocked=blocked), patch.object(studio_quiz, 'build_learner_detail', return_value=copy.deepcopy(original)):
                result = studio_quiz.read_studio_quiz_requirements('source', 19, 'C', '7')
            self.assertEqual(result['accessGate'], original['accessGate'])
            self.assertEqual(result['learningAccess'], original['learningAccess'])

    def test_missing_invalid_or_ambiguous_mapping_fails_closed(self):
        good = payload()['components'][0]
        for components in ([], [dict(good, componentId='OTHER')], [dict(good, isQuiz=False)],
                           [dict(good, quizMeta={'quizId': 8})], [good, good]):
            with self.subTest(components=components), patch.object(studio_quiz, 'build_learner_detail',
                    return_value=dict(payload(), components=components)), self.assertRaises(reader.ActivityComponentNotFound):
                studio_quiz.read_studio_quiz_requirements('source', 19, 'C', '7')

    def test_selected_mode_cannot_be_used_for_mutating_or_unscoped_reads(self):
        for kwargs in ({}, {'quiz_view': True, 'read_only': True, 'optimize_quiz_read': True}):
            with self.subTest(kwargs=kwargs), patch.object(reader, 'advance_learner') as write, self.assertRaises(ValueError):
                reader.build_learner_detail('source', 19, selected_quiz_only=True, **kwargs)
            write.assert_not_called()


class StudioQuizEndpointTests(SimpleTestCase):
    def setUp(self):
        self.enterContext(patch.dict('os.environ', {'LEARNER_API_REQUIRE_AUTH': '1'}))
        self.model = MagicMock()
        self.model.DoesNotExist = LookupError
        self.model.all_learners.defer.return_value = self.model.all_learners
        self.source = self.model.all_learners.get.return_value
        self.enterContext(patch.dict(reader.SOURCE_MODELS, {'commercial': self.model, 'apprenticeship': self.model}))
        self.projection = self.enterContext(patch.object(studio_quiz, 'read_studio_quiz_requirements', side_effect=lambda *a: payload()))
        self.visible = self.enterContext(patch('quiz_api.policy.visible_learner_attempts', side_effect=lambda d: {**d, 'redacted': True}))

    def call(self, role='learner', subject=19, kind='commercial', query=None):
        account = SimpleNamespace(role=role, subject_id=subject, subject_type='learner' if role == 'learner' else 'staff') if role else None
        request = RequestFactory().get('/', query or {'content': 'studio-quiz', 'component_id': 'C', 'quiz_id': '7'})
        with patch.object(permissions, 'authenticate_request', return_value=account):
            return reader.learner_detail(request, kind=kind, pk=19)

    def test_owner_uses_same_authorization_and_history_redaction_for_both_kinds(self):
        for kind in ('commercial', 'apprenticeship'):
            response = self.call(kind=kind)
            self.assertEqual(response.status_code, 200)
            self.assertTrue(json.loads(response.content)['redacted'])
            self.assertEqual(response['Cache-Control'], 'private, no-store')

    def test_cross_learner_and_anonymous_denied_before_source_or_projection_reads(self):
        for role, subject, expected in (('learner', 20, 404), (None, 19, 401)):
            self.assertEqual(self.call(role, subject).status_code, expected)
        self.projection.assert_not_called()
        self.model.all_learners.get.assert_not_called()

    def test_staff_admin_preview_keeps_existing_history_visibility_without_writes(self):
        for role in ('staff', 'admin'):
            self.assertEqual(self.call(role, 9).status_code, 200)
        self.visible.assert_not_called()

    def test_unassigned_and_failed_access_checks_never_return_success(self):
        for error, expected in ((reader.ActivityComponentNotFound(), 404), (DatabaseError('private details'), 502)):
            self.projection.side_effect = error
            response = self.call()
            self.assertEqual(response.status_code, expected)
            self.assertNotIn('private details', response.content.decode())

    def test_missing_component_and_invalid_quiz_id_are_rejected(self):
        for values in ({'quiz_id': '7'}, {'component_id': 'C'}, {'component_id': 'C', 'quiz_id': 'bad'}):
            self.assertEqual(self.call(query={'content': 'studio-quiz', **values}).status_code, 400)
        self.projection.assert_not_called()

    def test_default_tab_contract_and_builder_options_remain_exact(self):
        original = payload()
        with patch.object(reader, 'build_learner_detail', return_value=original) as build:
            response = self.call(query={'content': 'quiz'})
        self.assertEqual(json.loads(response.content), {**original, 'redacted': True})
        build.assert_called_once_with(self.source, 19, compact=True, read_only=True, quiz_view=True, optimize_quiz_read=True)
        self.projection.assert_not_called()
