"""Actual calendar HTTP boundaries with synthetic dependencies and no database."""
import json
from types import SimpleNamespace
from unittest.mock import patch

from django.test import RequestFactory, SimpleTestCase

from curriculum_api import country_calendars
from curriculum_api.catalogue.application import england_holidays
from curriculum_api.catalogue.api import calendar_endpoints
from curriculum_api.catalogue.domain.calendar_policy import CalendarReferenceUnavailable


class ReleaseCalendarErrorTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.addCleanup(patch.stopall)
        patch('login.permissions.authenticate_request', return_value=SimpleNamespace(role='staff')).start()
        self.reference = patch.object(calendar_endpoints, 'read_calendar_countries', return_value={
            code: {'is_supported': True} for code in ('GB', 'SA', 'AE')
        }).start()
        self.saved = patch.object(country_calendars, 'saved_calendars', return_value=[{
            'id': 'SA:2030', 'country': 'SA', 'year': 2030,
        }]).start()
        self.ensure = patch.object(country_calendars, 'ensure_calendar').start()
        self.record = patch.object(country_calendars, 'record_sync_failure', return_value={
            'country': 'SA', 'year': 2030, 'status': 'error', 'message': 'Unavailable',
        }).start()
        self.england = patch.object(england_holidays, 'run_sync', return_value={'status': 'ok'}).start()
        patch.object(england_holidays, 'reset_auto_sync_state').start()

    def request(self, body):
        return self.factory.post('/', json.dumps(body), content_type='application/json')

    def sync(self, body=None):
        return calendar_endpoints.sync_country_calendars(self.request(
            {'country': 'SA', 'year': 2030} if body is None else body))

    def test_invalid_country_and_year_are_400_before_sync(self):
        for body in ({'country': 'ZZ', 'year': 2030}, {'country': 'SA', 'year': 1999}):
            with self.subTest(body=body):
                self.assertEqual(self.sync(body).status_code, 400)
        self.ensure.assert_not_called()
        self.record.assert_not_called()
        self.england.assert_not_called()

    def test_reference_unavailable_is_503_before_any_sync(self):
        self.reference.side_effect = CalendarReferenceUnavailable('Reference unavailable')
        for body in ({}, {'country': 'SA', 'year': 2030}):
            with self.subTest(body=body):
                self.assertEqual(self.sync(body).status_code, 503)
        self.saved.assert_not_called()
        self.ensure.assert_not_called()
        self.record.assert_not_called()
        self.england.assert_not_called()

    def test_single_calendar_precondition_unavailable_is_503_without_failure_write(self):
        for error in (country_calendars.CalendarUnavailable('Storage unavailable'),
                      CalendarReferenceUnavailable('Reference became unavailable')):
            with self.subTest(error=type(error).__name__):
                self.ensure.side_effect = error
                self.assertEqual(self.sync().status_code, 503)
        self.record.assert_not_called()
        self.england.assert_not_called()

    def test_recorded_attempt_keeps_existing_207_envelope(self):
        error = country_calendars.RecordedSyncFailure('Saved attempt failed', self.saved.return_value[0])
        self.ensure.side_effect = error
        response = self.sync()
        self.assertEqual(response.status_code, 207)
        self.assertEqual(json.loads(response.content), {'calendar': self.record.return_value})
        self.record.assert_called_once_with(self.saved.return_value[0], error)

    def test_mixed_sync_preserves_success_and_reference_failure_as_207(self):
        rows = [dict(id=f'{code}:2030', country=code, year=2030) for code in ('SA', 'AE')]
        self.saved.return_value = rows
        self.ensure.side_effect = [rows[0], CalendarReferenceUnavailable('Reference unavailable')]
        self.record.return_value = {**rows[1], 'status': 'error', 'message': 'Unavailable'}
        with patch.object(country_calendars, 'cache_status', side_effect=lambda row: dict(row)):
            response = self.sync({})
        self.assertEqual(response.status_code, 207)
        payload = json.loads(response.content)
        self.assertFalse(payload['success'])
        self.assertEqual([row['status'] for row in payload['calendars']], ['ok', 'error'])
        self.assertEqual(payload['calendars'][0]['country'], 'SA')
        self.assertEqual(self.ensure.call_count, 2)
        self.record.assert_called_once()

    def test_import_invalid_country_stays_400(self):
        response = calendar_endpoints.country_calendars(self.request({
            'country': 'ZZ', 'startDate': '2030-01-01', 'endDate': '2030-12-31',
        }))
        self.assertEqual(response.status_code, 400)
        self.ensure.assert_not_called()

    def test_import_reference_and_calendar_unavailable_are_503(self):
        payload = {'country': 'SA', 'startDate': '2030-01-01', 'endDate': '2030-12-31'}
        self.reference.side_effect = CalendarReferenceUnavailable('Reference unavailable')
        self.assertEqual(calendar_endpoints.country_calendars(self.request(payload)).status_code, 503)
        self.ensure.assert_not_called()
        self.reference.side_effect = None
        self.ensure.side_effect = country_calendars.CalendarUnavailable('Calendar unavailable')
        self.assertEqual(calendar_endpoints.country_calendars(self.request(payload)).status_code, 503)
        self.record.assert_not_called()

    def test_role_guard_rejects_before_reference_or_provider(self):
        with patch('login.permissions.authenticate_request', return_value=SimpleNamespace(role='learner')):
            self.assertEqual(self.sync().status_code, 403)
        self.reference.assert_not_called()
        self.ensure.assert_not_called()
        self.record.assert_not_called()

    def test_supported_but_unsaved_country_still_returns_404(self):
        self.saved.return_value = []
        self.assertEqual(self.sync().status_code, 404)
        self.ensure.assert_not_called()
