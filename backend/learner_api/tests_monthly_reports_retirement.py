"""Regression checks for the retired learner monthly-report surface."""

from django.db import connections
from django.test import SimpleTestCase, TransactionTestCase

from coach_api.urls import urlpatterns as coach_urlpatterns
from learner_api.urls import urlpatterns as learner_urlpatterns


class MonthlyReportsRetirementTests(SimpleTestCase):
    def test_learner_and_coach_routes_are_not_registered(self):
        patterns = [str(pattern.pattern) for pattern in (*learner_urlpatterns, *coach_urlpatterns)]

        self.assertFalse(any('monthly-reports' in pattern for pattern in patterns))

    def test_monthly_logs_routes_remain_registered(self):
        learner_patterns = {str(pattern.pattern) for pattern in learner_urlpatterns}
        coach_patterns = {str(pattern.pattern) for pattern in coach_urlpatterns}

        self.assertIn('monthly-logs/<int:learner_id>/', learner_patterns)
        self.assertIn('monthly-logs/<int:learner_id>/<str:month>/', learner_patterns)
        self.assertIn('coach/monthly-logs/<int:learner_id>', coach_patterns)
        self.assertIn('coach/monthly-logs/<int:learner_id>/<str:month>', coach_patterns)

    def test_shared_evidence_routes_remain_registered(self):
        patterns = {str(pattern.pattern) for pattern in learner_urlpatterns}

        self.assertTrue(any(pattern.startswith('evidence/') for pattern in patterns))


class MonthlyReportsProvisioningTests(TransactionTestCase):
    databases = {'default', 'enrolment'}

    def test_fresh_test_database_does_not_provision_retired_table(self):
        with connections['enrolment'].cursor() as cursor:
            cursor.execute('select to_regclass(%s)', ['"Learner".learner_monthly_reports'])

            self.assertIsNone(cursor.fetchone()[0])
