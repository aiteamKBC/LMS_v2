"""Country recovery against normalized disposable PostgreSQL and mocked HTTP.

The historical filename is retained for merge traceability; run with the calendar
PostgreSQL integration suites, not the database-free test batch.
"""
import json
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock, patch

from unittest import TestCase
from django.db import connection
from django.test import RequestFactory

from ... import country_calendars as calendars, views
from ...catalogue.api import calendar_endpoints
from ...calendar_policy import apply_holiday_choices, normalise_policy
from ...delivery_calendar import module_holidays


def official(country, day='2026-09-23'):
    return dict(id=f'calendarific:{country}', label=f'Synthetic {country} public holiday',
                startDate=day, endDate=day, source='calendarific', country=country)


class CountryCalendarRecoveryTests(TestCase):
    def setUp(self):
        from ...catalogue.tests.country_calendar_sync_fixture import create_schema, query
        assert connection.vendor == 'postgresql'
        assert connection.settings_dict['HOST'] == '127.0.0.1'
        assert connection.settings_dict['NAME'] == 'phase1f'
        create_schema()
        self.addCleanup(lambda: query('DROP SCHEMA curriculum CASCADE'))
        query("""ALTER TABLE curriculum.calendar_countries
            ADD country_name text NOT NULL DEFAULT 'Synthetic country',
            ADD is_supported boolean NOT NULL DEFAULT true,
            ADD default_weekend_days text[] NOT NULL DEFAULT '{Saturday,Sunday}'""")
        query("INSERT INTO curriculum.calendar_countries(country_code) VALUES ('EG')")
        query("""ALTER TABLE curriculum.cohorts ADD start_date date, ADD end_date date,
            ADD calendar_country_code varchar(2), ADD observe_public_holidays boolean,
            ADD weekend_days_mode text DEFAULT 'inherit', ADD weekend_days text[] DEFAULT '{}'""")
        views.invalidate_curriculum_cache()

    def cache(self, country):
        with patch.object(calendars, 'fetch_holidays', return_value=[official(country)]):
            return calendars.ensure_calendar(country, 2026)

    def test_repeated_import_is_cached_and_other_countries_remain_unchanged(self):
        with patch.object(calendars, 'fetch_holidays', side_effect=lambda country, year: [official(country)]) as fetch:
            self.assertEqual(calendars.ensure_calendar('SA', 2026)['id'], calendars.ensure_calendar('SA', 2026)['id'])
            calendars.ensure_calendar('EG', 2026)
        self.assertEqual(fetch.call_count, 2)
        self.assertEqual(calendars.holidays_for_period('SA', '2026-01-01'), [official('SA')])
        self.assertEqual(calendars.holidays_for_period('EG', '2026-01-01'), [official('EG')])

    def test_failed_refresh_preserves_expired_evidence_but_blocks_planning_until_recovery(self):
        self.cache('SA')
        egypt = self.cache('EG')
        with connection.cursor() as cursor:
            cursor.execute('UPDATE curriculum.country_holiday_calendars SET fetched_at=%s WHERE country=%s',
                           [datetime.now(timezone.utc) - timedelta(days=31), 'SA'])
        with patch.object(calendars, 'fetch_holidays', side_effect=calendars.CalendarUnavailable('Synthetic outage')):
            result = calendars.sync_saved(due_only=True)
        self.assertEqual(result[0]['status'], 'error')
        self.assertTrue(result[0]['expired'])
        self.assertEqual(result[0]['count'], 1)
        saved = next(row for row in calendars.saved_calendars() if row['country'] == 'SA')
        self.assertEqual(json.loads(saved['holidays']), [official('SA')])
        self.assertIn('outage', saved['last_error'])
        with self.assertRaisesRegex(calendars.CalendarUnavailable, 'Sync SA'):
            calendars.holidays_for_period('SA', '2026-01-01')
        moved = official('SA', '2026-09-24')
        with patch.object(calendars, 'fetch_holidays', return_value=[moved]):
            calendars.ensure_calendar('SA', 2026, force=True)
        self.assertEqual(calendars.holidays_for_period('SA', '2026-01-01'), [moved])
        self.assertEqual(next(row for row in calendars.saved_calendars() if row['country'] == 'EG'), egypt)

    def test_inherited_policy_keeps_the_cohort_country_and_applies_exclusions(self):
        selected = normalise_policy({'country': 'SA', 'excludedHolidayIds': ['calendarific:excluded']})
        rows = [official('SA'), official('EG'), {**official('SA'), 'id': 'calendarific:excluded'}]
        with patch('curriculum_api.catalogue.infrastructure.delivery_calendar_runtime.fetch_cohort_row', return_value={'calendar_policy': selected}):
            self.assertEqual(module_holidays({'cohort_id': 'SYNTHETIC-SA'}, rows), [official('SA')])
        self.assertEqual(apply_holiday_choices(normalise_policy({'country': 'SA', 'observePublicHolidays': False}), rows), [])

    def test_module_preview_keeps_week_windows_and_country_holiday_closures(self):
        self.cache('SA')
        module = dict(calendarPolicy=normalise_policy({'country': 'SA'}), startDate='2026-09-21',
                      endDate='2026-10-04', weeksNumber=2, weekStartsOn='Monday', weekBoundaryMode='calendar',
                      weeklySchedule=[dict(day='Wednesday', startTime='09:00', endTime='10:00')])
        with patch.object(views, 'get_holiday_rows_safe', return_value=[]):
            plan = views.module_delivery_session_plan(module, 0, date(2026, 9, 21))
        self.assertEqual([(row['startDate'], row['endDate']) for row in plan['weeks']],
                         [('2026-09-21', '2026-09-27'), ('2026-09-28', '2026-10-04')])
        self.assertTrue(plan['weeks'][0]['holidayWeek'])
        self.assertEqual([row['date'] for row in plan['sessions']], ['2026-09-30'])
        self.assertEqual(plan['sessions'][0]['startTime'], '09:00')

    def test_learner_weekly_projection_uses_the_saved_cohort_country(self):
        from learner_api.weekly_calendar import prepare_weekly_calendars
        self.cache('SA')
        with connection.cursor() as cursor:
            cursor.execute("""INSERT INTO curriculum.cohorts
                (cohort_id, start_date, end_date, calendar_country_code)
                VALUES ('SYNTHETIC-SA','2026-09-01','2026-12-31','SA')""")
        projected = dict(id='SYNTHETIC-MODULE', module_catalogue_id='SYNTHETIC-MODULE',
            cohort_id='SYNTHETIC-SA', source_type='', start_date='2026-09-01', end_date='2026-12-31',
            calendar_country_code=None, observe_public_holidays=None, weekend_days_mode='inherit',
            weekend_days=[], week_boundary_mode=None, week_starts_on=None, weeks_number=1,
            schedule_mode='group', weekly_schedule=[], session_holidays=[], session_overrides={})
        resolved = prepare_weekly_calendars([projected])[0]['holidayCalendar']
        self.assertEqual(resolved['effectivePolicy']['country'], 'SA')
        self.assertEqual([row['country'] for row in resolved['effectiveHolidays']], ['SA'])
        self.assertIsNone(projected['calendar_country_code'])

    @patch('login.permissions.authenticate_request', return_value=SimpleNamespace(role='staff'))
    def test_staff_import_and_sync_refresh_the_requested_country_year_only(self, _auth):
        factory = RequestFactory()
        self.cache('EG')
        with patch.object(calendars, 'fetch_holidays', return_value=[official('SA')]) as fetch:
            imported = calendar_endpoints.country_calendars(factory.post('/country-calendars/', data=json.dumps({
                'country': 'SA', 'startDate': '2026-09-01', 'endDate': '2026-09-30',
            }), content_type='application/json'))
            synced = calendar_endpoints.sync_country_calendars(factory.post('/country-calendars/sync/', data=json.dumps({
                'country': 'SA', 'year': 2026,
            }), content_type='application/json'))
        self.assertEqual(imported.status_code, 200)
        self.assertEqual(json.loads(imported.content)['holidays'], [official('SA')])
        self.assertEqual(synced.status_code, 200)
        self.assertEqual([call.args for call in fetch.call_args_list], [('SA', 2026), ('SA', 2026)])
        self.assertEqual(calendars.holidays_for_period('EG', '2026-01-01'), [official('EG')])

    def test_unauthorized_imports_never_call_the_provider(self):
        for account, expected in ((None, 401), (SimpleNamespace(role='learner'), 403), (SimpleNamespace(role='employer'), 403)):
            request = RequestFactory().post('/country-calendars/', data=json.dumps({
                'country': 'SA', 'startDate': '2026-01-01', 'endDate': '2026-12-31',
            }), content_type='application/json')
            with patch('login.permissions.authenticate_request', return_value=account), patch.object(calendars, 'fetch_holidays') as fetch:
                self.assertEqual(calendar_endpoints.country_calendars(request).status_code, expected)
                fetch.assert_not_called()

    @patch.dict('os.environ', {'CALENDARIFIC_API_KEY': 'synthetic-test-key'})
    def test_provider_response_filters_observances_and_retains_identity_after_date_correction(self):
        def body(day):
            return {'meta': {'code': 200}, 'response': {'holidays': [
                {'name': 'Synthetic National Day', 'country': {'id': 'sa'}, 'type': ['National holiday'], 'date': {'iso': day}},
                {'name': 'Synthetic observance', 'country': {'id': 'sa'}, 'type': ['Observance'], 'date': {'iso': day}},
            ]}}
        with patch.object(calendars.requests, 'get', return_value=Mock(status_code=200, json=lambda: body('2026-09-23'))) as request:
            first = calendars.fetch_holidays('SA', 2026)
            self.assertEqual(request.call_args.kwargs['params']['country'], 'SA')
        with patch.object(calendars.requests, 'get', return_value=Mock(status_code=200, json=lambda: body('2026-09-24'))):
            moved = calendars.fetch_holidays('SA', 2026)
        self.assertEqual(len(first), 1)
        self.assertEqual(first[0]['id'], moved[0]['id'])
        self.assertNotEqual(first[0]['startDate'], moved[0]['startDate'])
