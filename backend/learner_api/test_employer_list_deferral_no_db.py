"""Employer list reads skip the legacy plan/catalogue blobs on Created_users."""
from unittest.mock import patch

from django.test import SimpleTestCase

from learner_api import employer_portal

HEAVY_COLUMNS = ('"Learning_plan"', '"Training_plan"', '"Free_courses"', '"Modules"', '"Weeks"', '"Components"')


class EmployerListDeferralTests(SimpleTestCase):
    def queryset_sql(self):
        captured = {}

        def capture(queryset):
            captured['sql'] = str(queryset.query)
            return []

        with patch.object(employer_portal, 'list', side_effect=capture, create=True):
            employer_portal._employer_learners(9)
        return captured['sql']

    def test_learner_rows_omit_legacy_plan_columns(self):
        sql = self.queryset_sql()
        for column in HEAVY_COLUMNS:
            self.assertNotIn(column, sql)

    def test_card_and_signing_fields_are_still_selected(self):
        sql = self.queryset_sql()
        for column in ('"Username"', '"Email"', '"Learner_type"', '"Programme_status"',
                       '"Onboarding_status"', '"aptem_id"', '"Employer_id"'):
            self.assertIn(column, sql)
        self.assertIn('ORDER BY', sql)
        self.assertIn('"Username"', sql.split('ORDER BY', 1)[1])

    def test_cards_and_documents_share_the_deferred_reader(self):
        from django.db import DatabaseError
        from django.test import RequestFactory

        with patch.object(employer_portal, '_employer_learners', return_value=[]) as read:
            employer_portal._learner_cards(9)
        read.assert_called_once_with(9)
        # The documents list reads the same rows; its unavailable path still answers 503.
        with patch.object(employer_portal, '_employer_or_404',
                          return_value=(type('E', (), {'pk': 9})(), None)), \
             patch('login.permissions.authenticate_request',
                   return_value=type('U', (), {'role': 'employer', 'subject_id': 9})()), \
             patch.object(employer_portal, '_employer_learners',
                          side_effect=DatabaseError('synthetic')) as read, \
             self.assertLogs(employer_portal.logger, level='ERROR'):
            response = employer_portal.employer_portal_documents(RequestFactory().get('/'), employer_id=9)
        self.assertEqual(response.status_code, 503)
        read.assert_called_once_with(9)
