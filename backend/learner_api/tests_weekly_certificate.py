"""Weekly eligibility and ownership boundaries; all I/O mocked."""
from copy import deepcopy
from contextlib import nullcontext
import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from django.test import SimpleTestCase, RequestFactory
from . import certificates, weekly_certificate as weekly
from .weekly_presentation import STAKEHOLDER_MODULES
from .risk_studio import RISK_MODULES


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

    def test_editorial_container_names_match_studio_for_every_module_and_week(self):
        self.selected['activities'][1]['status'] = 'completed'
        for module in STAKEHOLDER_MODULES | RISK_MODULES:
            for number in range(1, 15):
                with self.subTest(module=module, week=number):
                    config = deepcopy(self.config)
                    config['moduleId'] = module
                    config['points'][2]['title'] = ' Live & Week Overview '
                    config['points'][3]['title'] = f'Week\u2019s Case Study: Case {number}'
                    result = weekly.point_progress(self.selected, config)
                    self.assertEqual((result['trackableDone'], result['trackableTotal']), (2, 2))

    def test_editorial_aliases_do_not_reclassify_an_unrelated_modules_lesson(self):
        self.selected['activities'][1]['status'] = 'completed'
        self.config['points'][2]['title'] = 'Live & Week Overview'
        self.config['points'][3]['title'] = "Week's Case Study: A lesson"
        result = weekly.point_progress(self.selected, self.config)
        self.assertEqual((result['trackableDone'], result['trackableTotal']), (2, 4))

    def test_required_activity_completion_flows_into_eligibility_without_optional_banks(self):
        from coach_api.weekly_learning import activity_completion, progress_index
        components = [dict(id=kind, type=kind, quiz_id=12 if kind == 'quiz' else None)
                      for kind in ('reading', 'quiz', 'case_study', 'live_session', 'video')]
        entries = [dict(component_ref=row['id'], kind='quiz' if row['quiz_id'] else 'component',
                        quiz_ref=row['quiz_id'], passed=True if row['quiz_id'] else None,
                        submitted_at='2026-12-01') for row in components]
        self.config['points'] = [dict(title='Point 1', componentIds=[row['id'] for row in components] + ['OPTIONAL', 'BANK'])]
        # Every genuine required Point activity still blocks, regardless of type.
        for missing in [None, *[row['id'] for row in components]]:
            with self.subTest(missing=missing):
                progress = progress_index([entry for entry in entries if entry['component_ref'] != missing])
                self.selected['activities'] = [dict(id=row['id'], expectedHours=1,
                    status=activity_completion(row, progress)[1]) for row in components] + [
                    dict(id='OPTIONAL', type='reading', expectedHours=0, status='not-started'),
                    dict(id='BANK', type='quiz', expectedHours=0, status='not-started')]
                result = self.eligibility()
                self.assertEqual(result['eligible'], missing is None)
                self.assertEqual(result['trackableTotal'], 5)
                self.assertEqual(result['trackableDone'], 5 if missing is None else 4)

    def test_required_uses_allocated_hours_not_time_spent_or_missing_values(self):
        for hours in (None, 0, -1, float('nan'), float('inf'), True, '1'):
            self.selected['activities'][1]['expectedHours'] = hours
            self.assertTrue(self.eligibility()['eligible'])

    def test_status_and_issuance_recheck_real_eligibility_and_preserve_required_gate(self):
        cursor = MagicMock()
        db = MagicMock()
        db.cursor.return_value.__enter__.return_value = cursor
        template = (1, 1, 'Synthetic award', 'Completed', 10, False, {})
        certificate = (1, 'SYNTHETIC', 1, 1, 100, {}, None, '', 'synthetic-token', 'week:M1:W2', 'Synthetic week')
        cursor.fetchone.return_value = certificate
        account = SimpleNamespace(role='learner', subject_id=7)
        def request(method):
            value = getattr(RequestFactory(), method)('/')
            value.login_account = account
            return value
        with patch.object(certificates, 'connections', {'enrolment': db}), \
             patch.object(certificates.transaction, 'atomic', return_value=nullcontext()), \
             patch.object(certificates, '_canonical_certificate_owner', return_value=70), \
             patch.object(certificates, '_published_template', return_value=template), \
             patch.object(certificates, '_issued_certificate', return_value=None), \
             patch.object(certificates, '_learner_identity', return_value={'id': '7', 'name': 'Synthetic', 'programme': 'Synthetic'}):
            status = certificates.learner_module_certificate_status(request('get'), kind='commercial', pk=7, module_ref='week:M1:W2')
            self.assertEqual(status.status_code, 200)
            self.assertFalse(json.loads(status.content)['eligibility']['eligible'])
            self.selected['activities'][1]['status'] = 'completed'
            status = certificates.learner_module_certificate_status(request('get'), kind='commercial', pk=7, module_ref='week:M1:W2')
            self.assertTrue(json.loads(status.content)['eligibility']['eligible'])
            # A stale successful GET must never authorize a later invalid POST.
            self.selected['activities'][1]['status'] = 'not-started'
            denied = certificates.issue_learner_module_certificate(request('post'), kind='commercial', pk=7, module_ref='week:M1:W2')
            self.assertEqual(denied.status_code, 409)
            cursor.execute.assert_not_called()
            self.selected['activities'][1]['status'] = 'completed'
            issued = certificates.issue_learner_module_certificate(request('post'), kind='commercial', pk=7, module_ref='week:M1:W2')
            self.assertEqual(issued.status_code, 200)
            self.assertTrue(json.loads(issued.content)['issued'])
            inserts = [call for call in cursor.execute.call_args_list if 'INSERT INTO "Learner".learner_certificates' in call.args[0]]
            self.assertEqual(len(inserts), 1)
            snapshot = json.loads(inserts[0].args[1][8])
            self.assertEqual((snapshot['trackableDone'], snapshot['trackableTotal'], snapshot['minimumProgress']), (2, 2, 100))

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
