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
    def setUp(self):
        self.source = SimpleNamespace(learner_type='commercial')
        self.gate = self.enterContext(patch('learner_api.studio_eligibility.require_studio_module', return_value='M'))

    def test_other_module_quiz_is_unavailable_even_when_assigned(self):
        self.gate.return_value = 'OTHER'
        with patch.object(studio_quiz, 'build_learner_detail', return_value=payload()), self.assertRaises(ServiceError):
            studio_quiz.read_studio_quiz_requirements(self.source, 19, 'C', '7')

    def test_ineligible_learner_cannot_load_studio_quiz_details(self):
        self.gate.side_effect = ServiceError('Unavailable', 'studio_ineligible', 403)
        with patch.object(studio_quiz, 'build_learner_detail') as build, self.assertRaises(ServiceError):
            studio_quiz.read_studio_quiz_requirements(self.source, 19, 'C', '7')
        build.assert_not_called()
    def test_only_selected_component_progress_and_week_are_returned(self):
        original = payload()
        original['components'].append(dict(original['components'][0], componentId='OTHER'))
        with patch.object(studio_quiz, 'build_learner_detail', return_value=original):
            result = studio_quiz.read_studio_quiz_requirements(self.source, 19, 'C', '7')
        self.assertEqual([c['componentId'] for c in result['components']], ['C'])
        self.assertEqual(result['componentProgress'], [{'componentId': 'C'}])
        self.assertEqual([w['moduleId'] for w in result['week']], ['M'])

    def test_scoped_builder_keeps_selected_requirements_history_and_completion(self):
        original = payload()
        with patch.object(studio_quiz, 'build_learner_detail', return_value=copy.deepcopy(original)) as build:
            result = studio_quiz.read_studio_quiz_requirements(self.source, 19, 'C', '7')
        build.assert_called_once_with(self.source, 19, compact=True, read_only=True, quiz_view=True,
            activity_component_id='C')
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
                result = studio_quiz.read_studio_quiz_requirements(self.source, 19, 'C', '7')
            self.assertEqual(result['accessGate'], original['accessGate'])
            self.assertEqual(result['learningAccess'], original['learningAccess'])

    def test_missing_invalid_or_ambiguous_mapping_fails_closed(self):
        good = payload()['components'][0]
        for components in ([], [dict(good, componentId='OTHER')], [dict(good, isQuiz=False)],
                           [dict(good, quizMeta={'quizId': 8})], [good, good]):
            with self.subTest(components=components), patch.object(studio_quiz, 'build_learner_detail',
                    return_value=dict(payload(), components=components)), self.assertRaises(ServiceError):
                studio_quiz.read_studio_quiz_requirements(self.source, 19, 'C', '7')

    def test_studio_always_requests_the_existing_read_only_builder(self):
        with patch.object(studio_quiz, 'build_learner_detail', return_value=payload()) as build:
            studio_quiz.read_studio_quiz_requirements(self.source, 19, 'C', '7')
        self.assertIs(build.call_args.kwargs['read_only'], True)
        self.assertEqual(build.call_args.kwargs['activity_component_id'], 'C')


class StudioQuizEndpointTests(SimpleTestCase):
    def setUp(self):
        self.enterContext(patch.dict('os.environ', {'LEARNER_API_REQUIRE_AUTH': '1'}))
        self.model = MagicMock()
        self.model.DoesNotExist = LookupError
        self.model.all_learners.defer.return_value = self.model.all_learners
        self.source = self.model.all_learners.get.return_value
        self.enterContext(patch.dict(reader.SOURCE_MODELS, {'commercial': self.model, 'apprenticeship': self.model}))
        self.projection = self.enterContext(patch.object(studio_quiz, 'read_studio_quiz_requirements', side_effect=lambda *a: payload()))

    def call(self, role='learner', subject=19, kind='commercial', query=None):
        account = SimpleNamespace(role=role, subject_id=subject, subject_type='learner' if role == 'learner' else 'staff') if role else None
        request = RequestFactory().get('/', query or {'content': 'studio-quiz', 'component_id': 'C', 'quiz_id': '7'})
        with patch.object(permissions, 'authenticate_request', side_effect=lambda req: (setattr(req, 'login_account', account), account)[1]):
            return reader.learner_detail(request, kind=kind, pk=19)

    def test_owner_uses_same_authorization_and_history_redaction_for_both_kinds(self):
        for kind in ('commercial', 'apprenticeship'):
            response = self.call(kind=kind)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(json.loads(response.content)['quizAttempts'], payload()['quizAttempts'])
            self.assertEqual(response['Cache-Control'], 'private, no-store')

    def test_cross_learner_and_anonymous_denied_before_source_or_projection_reads(self):
        for role, subject, expected in (('learner', 20, 404), (None, 19, 401)):
            self.assertEqual(self.call(role, subject).status_code, expected)
        self.projection.assert_not_called()
        self.model.all_learners.get.assert_not_called()

    def test_staff_admin_preview_keeps_existing_history_visibility_without_writes(self):
        for role in ('staff', 'admin'):
            self.assertEqual(self.call(role, 9).status_code, 200)

    def test_unassigned_and_failed_access_checks_never_return_success(self):
        for error, expected in ((ServiceError('Not found', 'not_found', 404), 404), (DatabaseError('private details'), 502)):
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
        self.assertEqual(json.loads(response.content), original)
        build.assert_called_once_with(self.source, 19, compact=True, read_only=True, quiz_view=True)
        self.projection.assert_not_called()
