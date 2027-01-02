"""Canonical group diagnostics: explicit IDs, staff access, and no inferred moves."""
import json
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from django.db import DatabaseError
from django.test import SimpleTestCase, RequestFactory, override_settings
from . import group_checks as checks


@override_settings(GROUP_CHECKS_ENABLED=True)
class GroupCheckTests(SimpleTestCase):
    def setUp(self):
        self.profile = dict(enrolment_id=1, full_name='Synthetic learner', group_id='G1',
            cohort_id='C1', programme_id='P1', learner_type='commercial', email='one@example.invalid')
        self.groups = {'G1': dict(name='Group A', live=True, cohort_id='C1', programme_id='P1',
                                  cohort='Cohort 1', programme='Programme 1')}
        self.manager = self.enterContext(patch.object(checks.LearnerProfile, 'objects'))
        query = self.manager.filter.return_value
        query.filter.return_value = query
        query.order_by.return_value.values.side_effect = lambda *args: [dict(self.profile)]
        self.enterContext(patch.object(checks, '_load_groups', side_effect=lambda: deepcopy(self.groups)))
        self.factory = RequestFactory()

    def request(self, view, *, role='staff', access='enrolment', method='get', **kwargs):
        account = SimpleNamespace(id=5, role=role)
        request = getattr(self.factory, method)('/group-checks/')
        with patch('login.permissions.authenticate_request', return_value=account), \
             patch('login.permissions._accesses_of', return_value={access}):
            return view(request, **kwargs)

    def test_switched_off_changes_nothing(self):
        with override_settings(GROUP_CHECKS_ENABLED=False), patch.object(checks, 'find_checks') as read:
            self.assertIsNone(checks.check_after_save(1))
            self.assertEqual(self.request(checks.group_checks).status_code, 503)
            self.assertEqual(self.request(checks.retry_group_check, method='post', pk=1).status_code, 503)
            read.assert_not_called()

    def test_known_group_does_not_report_a_problem(self):
        self.assertEqual(checks.find_checks(), [])
        self.manager.filter.assert_called_with(lifecycle_status__iexact='active', enrolment_id__isnull=False)

    def test_missing_or_inactive_group_does_not_move_the_learner(self):
        before = dict(self.profile)
        for groups in ({}, {'G1': {**self.groups['G1'], 'live': False}}):
            with self.subTest(groups=groups), patch.object(checks, '_load_groups', return_value=groups):
                row = checks.find_checks()[0]
                self.assertEqual((row['learnerId'], row['reason']), (1, 'unknown'))
                self.assertEqual(self.profile, before)
        self.manager.update.assert_not_called()

    def test_retry_rechecks_after_external_correction_without_assigning_by_name(self):
        self.profile['cohort_id'] = 'C2'
        before = dict(self.profile)
        with patch.object(checks.EnrolmentUser, 'all_learners') as users:
            users.filter.return_value.first.return_value = SimpleNamespace(pk=1)
            response = self.request(checks.retry_group_check, method='post', pk=1)
            self.assertEqual(json.loads(response.content)['check']['reason'], 'not-linked')
            self.assertEqual(self.profile, before)
            users.update.assert_not_called()
            self.profile['cohort_id'] = 'C1'
            response = self.request(checks.retry_group_check, method='post', pk=1)
            self.assertEqual(json.loads(response.content), {'check': None})
            users.filter.return_value.first.return_value = None
            self.assertEqual(self.request(checks.retry_group_check, method='post', pk=999).status_code, 404)

    def test_duplicate_names_in_another_programme_do_not_override_ids(self):
        self.groups['G2'] = {**self.groups['G1'], 'cohort_id': 'C2', 'programme_id': 'P2'}
        self.assertEqual(checks.find_checks(), [])
        self.profile['programme_id'] = 'P2'
        row = checks.find_checks()[0]
        self.assertEqual((row['reason'], self.profile['group_id']), ('not-linked', 'G1'))

    def test_unassigned_learner_is_not_a_failed_move(self):
        self.profile['group_id'] = None
        self.assertEqual(checks.find_checks(), [])

    def test_learners_and_other_staff_never_see_checks(self):
        with patch.object(checks, 'find_checks') as read:
            for role, access in (('learner', 'enrolment'), ('staff', 'tutor'), ('employer', 'enrolment')):
                with self.subTest(role=role, access=access):
                    self.assertEqual(self.request(checks.group_checks, role=role, access=access).status_code, 403)
                    self.assertEqual(self.request(checks.retry_group_check, role=role, access=access,
                                                  method='post', pk=1).status_code, 403)
            read.assert_not_called()

    def test_staff_response_uses_enrolment_id_and_current_relationship(self):
        self.profile['cohort_id'] = 'C2'
        response = self.request(checks.group_checks)
        self.assertEqual(response.status_code, 200)
        data = json.loads(response.content)
        self.assertEqual(data['count'], 1)
        self.assertEqual((data['results'][0]['learnerId'], data['results'][0]['currentGroup']), (1, 'Group A'))

    def test_failed_lookup_is_not_an_all_clear(self):
        with patch.object(checks, '_load_groups', side_effect=DatabaseError('synthetic failure')):
            self.assertEqual(self.request(checks.group_checks).status_code, 502)
            self.assertIsNone(checks.check_after_save(1))

    def test_methods_remain_restricted(self):
        self.assertEqual(self.request(checks.group_checks, method='post').status_code, 405)
        self.assertEqual(self.request(checks.retry_group_check, pk=1).status_code, 405)
