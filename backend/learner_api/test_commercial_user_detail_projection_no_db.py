"""PERF-02B: the commercial-user detail GET reads its plan through the bulk projection."""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.db import DatabaseError
from django.test import RequestFactory, SimpleTestCase

from . import views

STAFF = SimpleNamespace(role='staff', subject_id=9)
PLAN = [{
    'moduleId': 'module-1', 'moduleTitle': 'Module', 'weeks': [{
        'weekId': 'week-1', 'weekTitle': 'Week', 'components': [{
            'componentId': 'component-1', 'componentTitle': 'Activity',
        }],
    }],
}]


def synthetic_profile():
    return SimpleNamespace(
        id=7, full_name='Synthetic Learner', email='learner@example.invalid',
        phone_number='000', programme_status='Active', programme='Programme',
        cohort='Cohort', group_name='Group', programme_id='programme-1',
        cohort_id='cohort-1', group_id='group-1', _state=SimpleNamespace(db='enrolment'),
    )


def profiles_returning(profile):
    queryset = MagicMock()
    queryset.select_related.return_value = queryset
    queryset.filter.return_value.first.return_value = profile
    return queryset


class CommercialUserDetailProjectionTests(SimpleTestCase):
    def get(self, pk=7):
        request = RequestFactory().get(f'/learner_api/commercial-users/{pk}/')
        return views.commercial_user_detail(request, pk=pk)

    def test_get_reads_the_plan_through_the_bulk_projection_only(self):
        profile = synthetic_profile()
        manager = profiles_returning(profile)
        with patch('login.permissions.authenticate_request', return_value=STAFF), \
                patch.object(views.LearnerProfile, 'objects', manager), \
                patch.object(views, '_learner_profiles_with_plan', side_effect=AssertionError('nested prefetch used')), \
                patch.object(views, '_commercial_training_plans', return_value={7: PLAN}) as plans:
            response = self.get()

        self.assertEqual(response.status_code, 200)
        plans.assert_called_once_with([7], using='enrolment')
        manager.select_related.assert_called_once_with('programme_record', 'cohort_record', 'group_record')
        manager.filter.assert_called_once_with(pk=7)
        profile.training_plan = PLAN
        self.assertJSONEqual(response.content, views._profile_commercial_row(profile))

    def test_get_of_an_unknown_learner_is_404_without_reading_a_plan(self):
        with patch('login.permissions.authenticate_request', return_value=STAFF), \
                patch.object(views.LearnerProfile, 'objects', profiles_returning(None)), \
                patch.object(views, '_commercial_training_plans', side_effect=AssertionError('plan read')):
            response = self.get(pk=404)

        self.assertEqual(response.status_code, 404)

    def test_plan_read_failure_is_a_502_not_an_empty_plan(self):
        with patch('login.permissions.authenticate_request', return_value=STAFF), \
                patch.object(views.LearnerProfile, 'objects', profiles_returning(synthetic_profile())), \
                patch.object(views, '_commercial_training_plans', side_effect=DatabaseError('boom')):
            response = self.get()

        self.assertEqual(response.status_code, 502)

    def test_patch_still_loads_the_profile_with_its_nested_plan(self):
        profile = synthetic_profile()
        profile.training_plan = PLAN
        request = RequestFactory().patch(
            '/learner_api/commercial-users/7/', data='{"phone": "111"}', content_type='application/json',
        )
        with patch('login.permissions.authenticate_request', return_value=STAFF), \
                patch.object(views, '_learner_profiles_with_plan', return_value=profiles_returning(profile)) as nested, \
                patch.object(views, '_update_profile_from_delivery_payload') as update, \
                patch.object(views, '_commercial_training_plans', side_effect=AssertionError('bulk plan used')):
            response = views.commercial_user_detail(request, pk=7)

        self.assertEqual(response.status_code, 200)
        nested.assert_called_once_with()
        update.assert_called_once()
        self.assertJSONEqual(response.content, views._profile_commercial_row(profile))

    def test_learner_sessions_are_still_refused(self):
        learner = SimpleNamespace(role='learner', subject_id=7)
        with patch('login.permissions.authenticate_request', return_value=learner), \
                patch.object(views, '_commercial_training_plans', side_effect=AssertionError('plan read')):
            response = self.get()

        self.assertIn(response.status_code, (403, 404))
