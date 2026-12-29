"""Group moves whose new group cannot be matched. Synthetic people only.

Needs PostgreSQL: python -m messaging.run_postgres_tests learner_api.test_group_checks
"""
import unittest
from unittest.mock import patch

from django.conf import settings
from django.db import DatabaseError, connection
from django.test import override_settings

from messaging import test_messaging as chat

from .models import EnrolmentUser, LearnerProfile

LIST = '/learner_api/group-checks/'


@unittest.skipUnless(getattr(settings, 'MESSAGING_TEST_ISOLATED', False), 'Run messaging.run_postgres_tests')
class GroupCheckTests(chat.People):
    def setUp(self):
        super().setUp()
        self.enterContext(override_settings(GROUP_CHECKS_ENABLED=True))
        # Progression and delivery dates have their own tests and tables.
        for name in ('views.advance_learner', 'views.stamp_cohort_window'):
            self.enterContext(patch(f'learner_api.{name}'))
        self.enterContext(patch('learner_api.active_users.cohort_dates', return_value=(None, None)))
        with connection.cursor() as cursor:
            cursor.execute('''
                INSERT INTO curriculum.programmes VALUES ('P1', 'Prog 1'), ('P2', 'Prog 2');
                INSERT INTO curriculum.cohorts VALUES ('C1', 'Cohort 1', 'P1', 'Prog 1'), ('C2', 'Cohort 1', 'P2', 'Prog 2')''')
        self.add_group('G1', 'Group A')
        self.add_group('G2', 'Group B')
        self.officer = self.coach(800, access='enrolment')
        self.tutor = self.coach(900)
        self.a, self.b = self.learner(1, 'G1', label='Group A'), self.learner(2, 'G1', label='Group A')
        EnrolmentUser.all_learners.update(programme='Prog 1', cohort='Cohort 1', group='Group A')
        LearnerProfile.objects.update(programme='Prog 1', programme_id='P1', cohort='Cohort 1')

    def clear(self):
        with connection.cursor() as cursor:
            cursor.execute('TRUNCATE curriculum.programmes, curriculum.cohorts')
        super().clear()

    def add_group(self, group_id, name, cohort='C1', programme='P1'):
        with connection.cursor() as cursor:
            cursor.execute('INSERT INTO curriculum.groups VALUES (%s, %s, %s, %s, %s, %s)',
                           [group_id, name, cohort, 'Cohort 1', programme, f'Prog {programme[1]}'])

    def request(self, account, method, path, data=None):
        return getattr(self.clients[account.pk], method)(
            path, data, content_type='application/json', headers={'X-Requested-With': 'XMLHttpRequest'})

    def save(self, account=None, number=1, **data):
        response = self.request(account or self.officer, 'patch', f'/learner_api/enrolment-users/{number}/', data)
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()

    def checks(self):
        response = self.request(self.officer, 'get', LIST)
        self.assertEqual(response.status_code, 200, response.content)
        return {row['learnerId']: row for row in response.json()['results']}

    def group_of(self, number):
        return LearnerProfile.objects.get(enrolment_id=number).group_id

    def test_switched_off_changes_nothing(self):
        with override_settings(GROUP_CHECKS_ENABLED=False):
            self.assertIsNone(self.save(group='Group X')['groupCheck'])
            self.assertEqual(self.request(self.officer, 'get', LIST).status_code, 503)
            self.assertEqual(self.request(self.officer, 'post', f'{LIST}1/retry/').status_code, 503)
        self.assertEqual(self.group_of(1), 'G1')

    def test_known_group_moves_the_learner_without_a_check(self):
        self.assertIsNone(self.save(group='Group B')['groupCheck'])
        self.assertEqual((self.group_of(1), self.checks()), ('G2', {}))

    def test_unknown_group_keeps_the_learner_and_tells_staff_until_fixed(self):
        thread = self.open(self.a, kind='group')
        check = self.save(group='Group X')['groupCheck']
        self.assertEqual((check['reason'], check['group'], check['currentGroup']), ('unknown', 'Group X', 'Group A'))
        self.assertEqual(self.group_of(1), 'G1')
        self.assertEqual(self.checks(), {1: check})
        # The learner sees the same chat, under the same name, and can still use it.
        self.assertEqual(self.listed(self.a)[thread]['name'], 'Group A')
        self.assertEqual(self.say(self.a, thread).status_code, 201)
        # A later save of something else does not repeat the notice.
        self.assertNotIn('groupCheck', self.save(phone='1'))
        self.assertIsNone(self.save(group='Group B')['groupCheck'])
        self.assertEqual(self.checks(), {})

    def test_retry_links_a_group_created_after_the_move(self):
        self.save(group='Group X')
        path = f'{LIST}1/retry/'
        self.assertEqual(self.request(self.officer, 'post', path).json()['check']['reason'], 'unknown')
        self.add_group('G9', 'Group X')
        self.assertEqual(self.checks()[1]['reason'], 'not-linked')
        self.assertEqual(self.request(self.officer, 'post', path).json(), {'check': None})
        self.assertEqual((self.group_of(1), self.group_of(2)), ('G9', 'G1'))
        self.assertEqual(self.request(self.officer, 'post', f'{LIST}999/retry/').status_code, 404)

    def test_duplicate_deleted_and_missing_groups(self):
        self.add_group('G3', 'Twin')
        self.add_group('G4', 'Twin')
        self.assertEqual(self.save(group='Twin')['groupCheck']['reason'], 'duplicate')
        self.assertEqual(self.save(group='')['groupCheck']['reason'], 'no-group')
        with connection.cursor() as cursor:
            cursor.execute("UPDATE curriculum.groups SET deleted_at = now() WHERE group_id = 'G1'")
        self.assertEqual(self.checks()[2]['reason'], 'unknown')

    def test_same_group_and_cohort_names_in_another_programme(self):
        self.add_group('G5', 'Group A', cohort='C2', programme='P2')
        self.assertIsNone(self.save(programme='Prog 2')['groupCheck'])
        self.assertEqual(self.group_of(1), 'G5')
        check = self.save(programme='Prog 3')['groupCheck']
        self.assertEqual((check['reason'], self.group_of(1)), ('unknown', 'G5'))

    def test_only_active_placed_learners_are_listed(self):
        EnrolmentUser.all_learners.filter(pk=1).update(group='Group X')
        LearnerProfile.objects.filter(enrolment_id=1).update(lifecycle_status='withdrawn')
        EnrolmentUser.all_learners.filter(pk=2).update(group='')
        LearnerProfile.objects.filter(enrolment_id=2).update(group_id=None)
        self.assertEqual(self.checks(), {})

    def test_learners_and_other_staff_never_see_checks(self):
        self.save(group='Group X')
        for account in (self.a, self.tutor):
            self.assertEqual(self.request(account, 'get', LIST).status_code, 403)
            self.assertEqual(self.request(account, 'post', f'{LIST}1/retry/').status_code, 403)
        self.assertNotIn('groupCheck', self.save(self.a, phone='2', group='Group B'))
        self.assertNotIn('groupCheck', self.request(self.a, 'get', '/learner_api/enrolment-users/1/').json())
        self.assertEqual(self.group_of(1), 'G1')

    def test_commercial_delivery_save_reports_the_check(self):
        profile = LearnerProfile.objects.get(enrolment_id=1)
        with patch('learner_api.views._learner_profiles_with_plan', return_value=LearnerProfile.objects.all()), \
                patch('learner_api.views._profile_commercial_row', return_value={}), \
                patch('learner_api.active_users.stamp_cohort_window', return_value={}):
            response = self.request(self.officer, 'patch', f'/learner_api/commercial-users/{profile.pk}/', {'group': 'Group X'})
        self.assertEqual(response.json()['groupCheck']['reason'], 'unknown', response.content)

    def test_a_failed_check_never_fails_the_save(self):
        with patch('learner_api.group_checks._load_groups', side_effect=DatabaseError('down')):
            self.assertIsNone(self.save(group='Group X')['groupCheck'])
            self.assertEqual(self.request(self.officer, 'get', LIST).status_code, 502)
        self.assertEqual(self.checks()[1]['group'], 'Group X')
