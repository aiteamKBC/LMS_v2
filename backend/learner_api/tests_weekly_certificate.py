"""Weekly eligibility and ownership boundaries; all I/O mocked."""
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from django.test import SimpleTestCase
from . import certificates, weekly_certificate as weekly


class WeeklyCertificateTests(SimpleTestCase):
    def setUp(self):
        self.source = SimpleNamespace(pk=7)
        self.week = dict(id='M1:2', moduleId='M1', weekId='W2', kind='live-session', slotNumber=2, weekNumber=2, title='Decisions')
        self.selected = dict(weekId='M1:2', summary={'otjhHours': 0.25}, activities=[
            dict(id='A', status='completed', expectedHours=1),
            dict(id='B', status='not-started', expectedHours=1),
            dict(id='OPTIONAL', status='not-started', expectedHours=0),
            dict(id='OVERVIEW', status='not-started', expectedHours=1),
            dict(id='CASE', status='not-started', expectedHours=1),
        ])
        self.config = dict(moduleId='M1', points=[
            dict(title='Point 1', componentIds=['A', 'OPTIONAL']),
            dict(title='Point 2', componentIds=['B', 'A', 'FOREIGN']),
            dict(title='Live & Overview', componentIds=['OVERVIEW']),
            dict(title="Week’s Case Study", componentIds=['CASE']),
        ])
        self.payload = dict(modules=[dict(id='M1', title='Risk')], weeks=[self.week], selectedWeek=self.selected)
        self.read = self.enterContext(patch.object(weekly, 'read_dashboard_weekly', return_value=self.payload))
        self.config_read = self.enterContext(patch.object(weekly, 'read_configurations', return_value={'W2': self.config}))
        self.enterContext(patch.object(certificates, '_load_source', return_value=self.source))
        self.enterContext(patch.object(certificates, '_learner_identity', return_value={'name': 'Synthetic'}))
        self.template = dict(minimumProgress=1)

    def eligibility(self, kind='commercial'):
        return certificates._module_eligibility(kind, 7, 'week:M1:W2', self.template)

    def test_every_required_point_activity_blocks_until_complete_for_both_learner_kinds(self):
        for kind in ('commercial', 'apprenticeship'):
            self.selected['activities'][1]['status'] = 'not-started'
            result = self.eligibility(kind)
            self.assertFalse(result['eligible'])
            self.assertEqual(result['minimumProgress'], 100)
            self.assertEqual((result['trackableDone'], result['trackableTotal']), (1, 2))
            self.selected['activities'][1]['status'] = 'completed'
            result = self.eligibility(kind)
            self.assertTrue(result['eligible'])
            self.assertEqual(result['progressPercent'], 100)
            self.assertEqual(result['otjHours'], .25)

    def test_empty_optional_only_and_wrong_module_groups_never_award(self):
        for config in ({'moduleId': 'M2', 'points': self.config['points']},
                       {'moduleId': 'M1', 'points': []},
                       {'moduleId': 'M1', 'points': [dict(title='Point 1', componentIds=['OPTIONAL'])]}):
            self.config_read.return_value = {'W2': config}
            self.assertFalse(self.eligibility()['eligible'])

    def test_required_uses_allocated_hours_not_time_spent_or_missing_values(self):
        for hours in (None, 0, -1, float('nan'), float('inf'), True, '1'):
            self.selected['activities'][1]['expectedHours'] = hours
            self.assertTrue(self.eligibility()['eligible'])

    def test_selected_week_is_loaded_once_by_physical_identity_not_default_week(self):
        result = self.eligibility()
        self.assertFalse(result['eligible'])
        self.assertEqual(result['otjHours'], .25)
        self.read.assert_called_once_with(self.source, 7, module_id='M1', physical_week_id='W2',
            include_actions=False, module_navigation=True, prefer_current=False, home_projection=True)

    def test_other_week_completion_is_rejected_without_loading_a_second_week(self):
        other = deepcopy(self.payload)
        other['selectedWeek'] = dict(weekId='M1:1', summary={'otjhHours': 99}, activities=[dict(id='B', status='completed', expectedHours=1)])
        self.read.return_value = other
        with self.assertRaises(ValueError):
            self.eligibility()
        self.read.assert_called_once()

    def test_missing_or_foreign_week_and_mismatched_detail_fail_closed(self):
        self.payload['weeks'] = [{**self.week, 'moduleId': 'M2'}]
        with self.assertRaises(ValueError):
            self.eligibility()
        self.config_read.assert_not_called()
        self.payload['weeks'] = [self.week]
        self.selected['weekId'] = 'M1:1'
        with self.assertRaises(ValueError):
            self.eligibility()

    def test_reference_keeps_physical_week_identity_and_rejects_malformed_refs(self):
        self.assertEqual(certificates._subject_ref('week:M1:W2'), 'week:M1:W2')
        for ref in ('week:M1', 'week:M1:', 'week:M1:W2:extra', 'week:M1:../W2', 'week:M1:' + 'X' * 181):
            with self.assertRaises(ValueError):
                certificates._subject_ref(ref)

    def test_verification_retains_weekly_award_when_the_current_plan_has_changed(self):
        certificate = dict(moduleRef='week:M1:W2', moduleTitle='Risk - Week 2', progressPercent=100,
                           snapshot=dict(moduleTitle='Risk - Week 2', trackableDone=2, trackableTotal=2,
                                         progressPercent=100, otjHours=.25))
        saved = deepcopy(certificate)
        with patch.object(certificates, '_certificate_overrides', return_value={}), \
             patch.object(certificates, '_published_template', return_value=None), \
             patch.object(certificates, '_certificate_enrolment_id', return_value=7), \
             patch.object(certificates, 'course_progress') as course:
            result = certificates._current_certificate(MagicMock(), certificate, 'commercial', 70)
        course.assert_not_called()
        self.read.assert_not_called()
        self.assertEqual(result['moduleTitle'], 'Risk - Week 2')
        self.assertEqual(result['snapshot']['trackableDone'], 2)
        self.assertEqual(result['otjHours'], .25)
        self.assertEqual(certificate, saved)
