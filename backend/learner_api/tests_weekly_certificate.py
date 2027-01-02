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
            dict(id='OVERVIEW', status='completed', expectedHours=1),
            dict(id='CASE', status='completed', expectedHours=1),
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

    def test_required_overview_counts_but_poster_and_optional_overview_do_not(self):
        for kind in ('commercial', 'apprenticeship'):
            for points in (None, [], [dict(title='Live & Overview', componentIds=['OVERVIEW', 'POSTER'])]):
                with self.subTest(kind=kind, points=points):
                    self.config_read.return_value = {} if points is None else {'W2': dict(moduleId='M1', points=points)}
                    self.selected['activities'] = [
                        dict(id='READ', expectedHours=1, status='completed'),
                        dict(id='OVERVIEW', expectedHours=1, status='not-started', studio={'weeklyRole': 'chapter_overview'}),
                        dict(id='POSTER', expectedHours=1, status='not-started', sourceContentType='poster'),
                    ]
                    result = self.eligibility(kind)
                    self.assertEqual((result['trackableDone'], result['trackableTotal']), (1, 2))
                    self.assertFalse(result['eligible'])
                    self.selected['activities'][1]['status'] = 'completed'
                    self.assertTrue(self.eligibility(kind)['eligible'])
                    self.selected['activities'][1].update(status='not-started', expectedHours=0)
                    result = self.eligibility(kind)
                    self.assertTrue(result['eligible'])
                    self.assertEqual(result['trackableTotal'], 1)

    def test_required_case_study_blocks_with_authored_fallback_or_risk_sections(self):
        for kind in ('commercial', 'apprenticeship'):
            for module in {'M1'} | STAKEHOLDER_MODULES | RISK_MODULES:
                for title in (None, "Week's Case Study", 'Weekly case study', 'Week\u2019s Case Study: Decisions'):
                    with self.subTest(kind=kind, module=module, title=title):
                        self.week['moduleId'] = module
                        self.payload['modules'][0]['id'] = module
                        self.selected['activities'] = [
                            dict(id='READ', type='reading', expectedHours=1, status='completed'),
                            dict(id='CASE', type='case_study', sourceContentType='case_reading', expectedHours=1, status='not-started',
                                 studio={'sectionKind': 'case-study', 'sectionId': 'case-1', 'sectionTitle': 'Decisions'}),
                            dict(id='OPTIONAL', expectedHours=0, status='not-started'),
                            dict(id='POSTER', sourceContentType='poster', expectedHours=1, status='not-started'),
                            dict(id='OVERVIEW', expectedHours=1, status='completed', studio={'weeklyRole': 'chapter_overview'}),
                        ]
                        points = [dict(title='Live & Overview', componentIds=['OVERVIEW', 'POSTER'])]
                        if title:
                            points.append(dict(title=title, componentIds=['CASE', 'OPTIONAL', 'POSTER', 'OVERVIEW', 'FOREIGN']))
                        self.config_read.return_value = {'W2': dict(moduleId=module, points=points)}
                        before = deepcopy(self.selected)
                        result = certificates._module_eligibility(kind, 7, f'week:{module}:W2', self.template)
                        self.assertEqual((result['trackableDone'], result['trackableTotal']), (2, 3))
                        self.assertFalse(result['eligible'])
                        self.assertEqual(self.selected, before)
                        self.selected['activities'][1]['status'] = 'completed'
                        self.assertTrue(certificates._module_eligibility(kind, 7, f'week:{module}:W2', self.template)['eligible'])

    def test_every_required_point_activity_blocks_until_complete_for_both_learner_kinds(self):
        for kind in ('commercial', 'apprenticeship'):
            self.selected['activities'][1]['status'] = 'not-started'
            result = self.eligibility(kind)
            self.assertFalse(result['eligible'])
            self.assertEqual(result['minimumProgress'], 100)
            self.assertEqual((result['trackableDone'], result['trackableTotal']), (3, 4))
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

    def test_other_assigned_required_work_counts_with_saved_empty_or_missing_groups(self):
        for kind in ('commercial', 'apprenticeship'):
            for groups in (None, [], [dict(title=' Other Assigned Activities ', componentIds=['READ', 'OPTIONAL', 'FOREIGN'])]):
                with self.subTest(kind=kind, groups=groups):
                    self.config_read.return_value = {} if groups is None else {'W2': dict(moduleId='M1', points=groups)}
                    self.selected['activities'] = [dict(id='READ', type='reading', expectedHours=1, status='not-started'),
                                                   dict(id='OPTIONAL', type='quiz', expectedHours=0, status='not-started')]
                    before = deepcopy(self.selected)
                    result = self.eligibility(kind)
                    self.assertFalse(result['eligible'])
                    self.assertEqual((result['trackableDone'], result['trackableTotal']), (0, 1))
                    self.assertEqual(self.selected, before)
                    self.selected['activities'][0]['status'] = 'completed'
                    result = self.eligibility(kind)
                    self.assertTrue(result['eligible'])
                    self.assertEqual((result['trackableDone'], result['trackableTotal'], result['progressPercent']), (1, 1, 100))

    def test_other_work_and_points_must_both_complete_without_counting_excluded_resources(self):
        self.selected['activities'][1]['status'] = 'completed'
        self.selected['activities'].extend([
            dict(id='OTHER', type='reading', expectedHours=1, status='not-started'),
            dict(id='GUIDE', expectedHours=1, status='not-started', studio={'navigationOnly': True}),
            dict(id='POSTER', expectedHours=1, status='not-started', sourceContentType='poster'),
            dict(id='WEEKLY', expectedHours=1, status='not-started', sourceContentType='chapter_reading'),
            dict(id='SLIDES', type='powerpoint', expectedHours=1, status='not-started'),
            dict(id='CASE_ROLE', expectedHours=1, status='not-started', sourceContentType='case_reading'),
        ])
        self.config['points'].append(dict(title='Other assigned activities', componentIds=['OTHER', 'A', 'FOREIGN']))
        result = self.eligibility()
        self.assertEqual((result['trackableDone'], result['trackableTotal']), (4, 9))
        self.assertFalse(result['eligible'])
        for row in self.selected['activities'][5:]:
            if row['id'] == 'POSTER':
                continue
            self.assertFalse(self.eligibility()['eligible'])
            row['status'] = 'completed'
        self.assertTrue(self.eligibility()['eligible'])
        self.selected['activities'][1]['status'] = 'not-started'
        self.assertFalse(self.eligibility()['eligible'])

    def test_all_required_editorial_resources_count_except_poster(self):
        for module in STAKEHOLDER_MODULES | RISK_MODULES:
            with self.subTest(module=module):
                rows = [dict(id='READ', type='reading', expectedHours=1, status='completed'),
                        dict(id='LIVE', type='live_session', expectedHours=1, status='not-started'),
                        *[dict(id=role, expectedHours=1, status='not-started', studio={'weeklyRole': role})
                          for role in ('chapter_overview', 'poster', 'chapter_reading', 'song', 'podcast', 'teaching_slides')]]
                result = weekly.point_progress(dict(activities=rows, summary={}), dict(moduleId=module, points=[]))
                self.assertEqual((result['trackableDone'], result['trackableTotal']), (1, 7))

    def test_foreign_configuration_and_optional_only_other_work_remain_ineligible(self):
        self.selected['activities'] = [dict(id='READ', expectedHours=1, status='completed')]
        self.config_read.return_value = {'W2': dict(moduleId='M2', points=[])}
        self.assertFalse(self.eligibility()['eligible'])
        self.config_read.return_value = {}
        for hours in (None, 0, -1, float('nan'), float('inf'), True, '1'):
            self.selected['activities'][0]['expectedHours'] = hours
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
                    self.assertEqual((result['trackableDone'], result['trackableTotal']), (4, 4))

    def test_editorial_aliases_do_not_reclassify_an_unrelated_modules_lesson(self):
        self.selected['activities'][1]['status'] = 'completed'
        self.config['points'][2]['title'] = 'Live & Week Overview'
        self.config['points'][3]['title'] = "Week's Case Study: A lesson"
        result = weekly.point_progress(self.selected, self.config)
        self.assertEqual((result['trackableDone'], result['trackableTotal']), (4, 4))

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
        self.assert_status_and_issuance('commercial')

    def test_other_assigned_status_and_issuance_recheck_completion_for_both_learner_kinds(self):
        for kind in ('commercial', 'apprenticeship'):
            for points in (None, [], [dict(title='Other assigned activities', componentIds=['A', 'B', 'OPTIONAL'])]):
                with self.subTest(kind=kind, points=points):
                    self.selected['activities'] = self.selected['activities'][:3]
                    self.selected['activities'][1]['status'] = 'not-started'
                    self.config_read.return_value = {} if points is None else {'W2': dict(moduleId='M1', points=points)}
                    self.assert_status_and_issuance(kind, total=2)

    def test_case_study_status_and_issuance_recheck_completion(self):
        for kind in ('commercial', 'apprenticeship'):
            with self.subTest(kind=kind):
                self.selected['activities'][1]['status'] = 'not-started'
                self.config['points'][1]['title'] = 'Weekly case study'
                self.assert_status_and_issuance(kind)

    def assert_status_and_issuance(self, kind, total=4):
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
             patch.object(certificates, '_published_template', return_value=template), \
             patch.object(certificates, '_issued_certificate', return_value=None), \
             patch.object(certificates, '_learner_identity', return_value={'id': '7', 'name': 'Synthetic', 'programme': 'Synthetic'}):
            status = certificates.learner_module_certificate_status(request('get'), kind=kind, pk=7, module_ref='week:M1:W2')
            self.assertEqual(status.status_code, 200)
            self.assertFalse(json.loads(status.content)['eligibility']['eligible'])
            self.selected['activities'][1]['status'] = 'completed'
            status = certificates.learner_module_certificate_status(request('get'), kind=kind, pk=7, module_ref='week:M1:W2')
            self.assertTrue(json.loads(status.content)['eligibility']['eligible'])
            # A stale successful GET must never authorize a later invalid POST.
            self.selected['activities'][1]['status'] = 'not-started'
            denied = certificates.issue_learner_module_certificate(request('post'), kind=kind, pk=7, module_ref='week:M1:W2')
            self.assertEqual(denied.status_code, 409)
            cursor.execute.assert_not_called()
            self.selected['activities'][1]['status'] = 'completed'
            issued = certificates.issue_learner_module_certificate(request('post'), kind=kind, pk=7, module_ref='week:M1:W2')
            self.assertEqual(issued.status_code, 200)
            self.assertTrue(json.loads(issued.content)['issued'])
            inserts = [call for call in cursor.execute.call_args_list if 'INSERT INTO "Learner".learner_certificates' in call.args[0]]
            self.assertEqual(len(inserts), 1)
            snapshot = json.loads(inserts[0].args[1][8])
            self.assertEqual((snapshot['trackableDone'], snapshot['trackableTotal'], snapshot['minimumProgress']), (total, total, 100))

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
             patch.object(certificates, 'course_progress') as course:
            result = certificates._current_certificate(MagicMock(), certificate, 'commercial', 70)
        course.assert_not_called()
        self.read.assert_not_called()
        self.assertEqual(result['moduleTitle'], 'Risk - Week 2')
        self.assertEqual(result['snapshot']['trackableDone'], 2)
        self.assertEqual(result['otjHours'], .25)
        self.assertEqual(certificate, saved)
