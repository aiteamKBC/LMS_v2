"""Assigned-week authorization and curriculum invariants without database I/O."""
from copy import deepcopy
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
from old_otjh.service import ServiceError
from learner_api import weekly_reading, weekly_certificate


class WeeklyReadingScopeTests(TestCase):
    def setUp(self):
        self.access = self.enterContext(patch("learner_api.programme_access.learning_access", return_value={"blocked": False}))
        self.request = SimpleNamespace(login_account=SimpleNamespace(role='learner', subject_id=201))
        self.source = SimpleNamespace(learner_type='commercial')
        self.model = Mock()
        self.model.all_learners.only.return_value.filter.return_value.first.return_value = self.source
        self.enterContext(patch('learner_api.dashboard_weekly.SOURCE_MODELS', {'commercial': self.model, 'apprenticeship': self.model}))
        self.profile = self.enterContext(patch('learner_api.identity.learner_profile_for_source', return_value=object()))
        self.payload = dict(modules=[dict(id='M1', title='Projects')],
            weeks=[dict(id='M1:2', moduleId='M1', weekId='W2', title='Control & Value')],
            selectedWeek=dict(weekId='M1:2'))
        self.read = self.enterContext(patch('learner_api.dashboard_weekly.read_dashboard_weekly', return_value=self.payload))

    def test_real_scope_resolves_both_types_without_healing_or_curriculum_writes(self):
        for kind in ('commercial', 'apprenticeship'):
            self.source.learner_type = kind
            before = deepcopy(self.payload)
            result = weekly_reading.scope(self.request, kind, 201, 'week:M1:W2')
            self.assertEqual(result, dict(moduleId='M1', weekId='W2', title='Reading of Control & Value', moduleTitle='Projects'))
            self.assertEqual(self.payload, before)
            self.profile.assert_called_with(self.source, 201, active_only=True, heal=False)
            self.assertEqual(self.read.call_args.kwargs['physical_week_id'], 'W2')

    def test_foreign_inactive_unassigned_and_staff_views_cannot_record(self):
        for change in ('staff', 'other', 'inactive', 'wrong_kind', 'unassigned'):
            with self.subTest(change=change):
                self.request.login_account.role = 'admin' if change == 'staff' else 'learner'
                self.request.login_account.subject_id = 202 if change == 'other' else 201
                self.profile.return_value = None if change == 'inactive' else object()
                self.source.learner_type = 'apprenticeship' if change == 'wrong_kind' else 'commercial'
                self.payload['selectedWeek']['weekId'] = 'another' if change == 'unassigned' else 'M1:2'
                with self.assertRaises(ServiceError):
                    weekly_reading.scope(self.request, 'commercial', 201, 'week:M1:W2')

    def test_reading_hours_cannot_complete_required_points_or_change_certificate_eligibility(self):
        selected = dict(activities=[dict(id='REQUIRED', status='not-started', expectedHours=1)], summary={'otjhHours': 0})
        config = {'points': [dict(title='Point 1', componentIds=['REQUIRED'])]}
        before = weekly_certificate.point_progress(selected, config)
        selected['summary']['otjhHours'] = 100
        after = weekly_certificate.point_progress(selected, config)
        self.assertEqual({k:v for k,v in before.items() if k != 'otjHours'}, {k:v for k,v in after.items() if k != 'otjHours'})
        self.assertEqual(after['progressPercent'], 0)

    def test_programme_gate_still_blocks_new_reading_time(self):
        self.access.return_value = {"blocked": True}
        with self.assertRaises(ServiceError):
            weekly_reading.scope(self.request, 'commercial', 201, 'week:M1:W2')
        self.read.assert_not_called()

    def test_new_visit_snapshots_only_already_completed_required_ids(self):
        self.payload['selectedWeek']['activities'] = [
            dict(id='R1', expectedHours=1,status='completed'), dict(id='O1',expectedHours=0,status='completed'),
            dict(id='R2',expectedHours=1,status='not-started')]
        context = weekly_reading.scope(self.request,'commercial',201,'week:M1:W2',visit=True)
        self.assertEqual(context['bridgePolicy'],4)
        self.assertEqual(context['completedAtEntry'],['R1'])
