"""DB-free tests for assigned-standard KSB progress."""
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase

from .ksb_progress import calculate_ksb_progress


def assigned_profile(codes=('K1', 'S2', 'S3'), source_id='standard:st0845-v1-0'):
    version = SimpleNamespace(source_profile_id=source_id, programme='Programme')
    return SimpleNamespace(
        standard_ref='ST0845', standard_version='1.0',
        ksbs=[{'code': code, 'standardKsbId': {'K1':1,'S2':2,'S3':3}.get(code,999)} for code in codes],
    )


def component(component_id, codes, *, quiz_id=None):
    return {
        'componentId': component_id,
        'type': 'quiz' if quiz_id is not None else 'video',
        'isQuiz': quiz_id is not None,
        'quizMeta': {'quizId': quiz_id} if quiz_id is not None else {},
        'ksbMappings': [{'code': code, 'standardKsbId': {'K1':1,'K1.2':1,'S2':2,'S3':3}.get(code,999)} for code in codes],
    }


class KsbProgressTests(SimpleTestCase):
    def test_historical_plan_checks_official_equivalence_before_awarding_credit(self):
        from unittest.mock import MagicMock
        from . import ksb_definition_links
        current = component('C1', ['K1'])
        current['ksbMappings'][0].update(standardKsbId=101, standardRef='ST0845', standardVersion='1.1')
        connection = MagicMock()
        with patch('django.db.connections', {'enrolment': connection}), \
             patch.object(ksb_definition_links, 'equivalent_definition_ids', return_value={1:{101}}) as resolve:
            self.assertEqual(self.calculate([current], [{'componentId':'C1'}])['actual'],1)
            resolve.assert_called_once_with(connection.cursor.return_value.__enter__.return_value, [1,2,3], {101})
        with patch('django.db.connections', {'enrolment': connection}), \
             patch.object(ksb_definition_links, 'equivalent_definition_ids', return_value={}):
            self.assertEqual(self.calculate([current], [{'componentId':'C1'}])['actual'],0)

    def setUp(self):
        super().setUp()
        standard_lookup = patch(
            'curriculum_api.reporting.infrastructure.source_catalogue_runtime.find_skills_england_standard',
            return_value=None,
        )
        standard_lookup.start()
        self.addCleanup(standard_lookup.stop)

    def calculate(self, components, progress, profile=None):
        return calculate_ksb_progress(
            profile or assigned_profile(), {'components': components}, progress,
        )

    def test_completed_component_achieves_its_required_ksb(self):
        result = self.calculate(
            [component('C1', ['K1'])], [{'componentId': 'C1', 'kind': 'component'}],
        )
        self.assertEqual(result['actual'], 1)
        self.assertEqual(result['planned'], 3)

    def test_same_ksb_on_multiple_completed_components_counts_once(self):
        result = self.calculate(
            [component('C1', ['K1']), component('C2', ['K1'])],
            [{'componentId': 'C1'}, {'componentId': 'C2'}],
        )
        self.assertEqual(result['actual'], 1)

    def test_existing_parent_code_normalisation_is_shared_with_coach_totals(self):
        result = self.calculate(
            [component('C1', ['K1.2'])], [{'componentId': 'C1'}],
        )
        self.assertEqual(result['achievedCodes'], ['K1'])

    def test_incomplete_component_does_not_achieve_its_ksb(self):
        self.assertEqual(self.calculate([component('C1', ['K1'])], [])['actual'], 0)

    def test_failed_quiz_does_not_achieve_linked_ksb(self):
        result = self.calculate(
            [component(None, ['K1'], quiz_id=42)],
            [{'kind': 'quiz', 'quizId': 42, 'passed': False}],
        )
        self.assertEqual(result['actual'], 0)

    def test_passed_quiz_uses_the_existing_completion_rule(self):
        result = self.calculate(
            [component(None, ['K1'], quiz_id=42)],
            [{'kind': 'quiz', 'quizId': 42, 'passed': True}],
        )
        self.assertEqual(result['actual'], 1)

    def test_codes_outside_assigned_required_set_are_excluded(self):
        result = self.calculate(
            [component('C1', ['K1', 'X99'])], [{'componentId': 'C1'}],
        )
        self.assertEqual(result['actual'], 1)
        self.assertNotIn('X99', result['achievedCodes'])

    def test_denominator_is_the_unique_assigned_profile(self):
        profile = assigned_profile(('K1', 'K1', 'S2'))
        result = self.calculate([component('C1', ['K1'])], [{'componentId': 'C1'}], profile)
        self.assertEqual(result['planned'], 2)
        self.assertEqual(result['actualPercent'], 50)
        self.assertEqual(result['expectedPercent'], 100)

    def test_missing_assigned_profile_is_unavailable_not_zero(self):
        profile = SimpleNamespace(ksbs=[])
        result = self.calculate([], [], profile)
        self.assertFalse(result['available'])
        self.assertIsNone(result['actualPercent'])

    def test_dynamic_standard_title_uses_assigned_standard_metadata(self):
        standard = {
            'name': 'Project controls professional',
            'version': '1.0',
            'level': 'Level 6',
        }
        with patch('curriculum_api.reporting.infrastructure.source_catalogue_runtime.find_skills_england_standard', return_value=standard):
            result = self.calculate([], [])
        self.assertEqual(
            result['title'],
            'Project controls professional Apprenticeship Standard (v1.0) (Level 6)',
        )


    def test_unresolved_excluded_and_other_standard_ids_never_achieve(self):
        for mapping in ({'code':'K1'}, {'code':'K1','standardKsbId':99},
                        {'code':'K1','standardKsbId':1,'is_excluded':True},
                        {'code':'K1','standardKsbId':1,'mapping_status':'unresolved'}):
            item=component('C1',['K1'])
            item['ksbMappings']=[mapping]
            self.assertEqual(self.calculate([item],[{'componentId':'C1'}])['actual'],0)
