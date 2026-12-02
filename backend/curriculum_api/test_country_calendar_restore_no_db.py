"""Country/calendar boundaries using a private SQLite cache and mocked HTTP."""
import json
import sqlite3
from contextlib import closing, nullcontext
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.test import RequestFactory, SimpleTestCase

from . import calendar_endpoints, country_calendars as calendars, views
from .calendar_policy import apply_holiday_choices, merge_policy, normalise_policy, read_policy
from .delivery_calendar import module_holidays


def official(country, day='2026-09-23'):
    return dict(id=f'calendarific:{country}', label=f'Synthetic {country} public holiday',
                startDate=day, endDate=day, source='calendarific', country=country)


class CountryCalendarRecoveryTests(SimpleTestCase):
    def test_legacy_manual_closures_are_ignored_on_read_and_preserved_on_partial_save(self):
        manual = [dict(id='retired:1', label='Synthetic historical closure', startDate='2026-09-30')]
        raw = {**normalise_policy({'country': 'SA', 'observePublicHolidays': False}), 'manualHolidays': manual}
        for value in (raw, json.dumps(raw)):
            stored = {'calendar_policy': value}
            self.assertEqual(read_policy(stored)['manualHolidays'], [])
            self.assertEqual(merge_policy({'name': 'Renamed'}, stored), raw)
            with patch.object(views, 'get_holiday_rows_safe', return_value=[]):
                self.assertEqual(module_holidays({**stored, 'startDate': '2026-09-30'}, []), [])
        self.assertEqual(raw['manualHolidays'], manual)
        with self.assertRaisesRegex(ValueError, 'Manual holidays cannot be added'):
            merge_policy({'calendarPolicy': raw})
        with self.assertRaisesRegex(ValueError, 'Manual holidays cannot be added'):
            read_policy({'calendarPolicy': raw}, stored=False)
        self.assertIsNone(merge_policy({'calendarPolicy': None}, {'calendar_policy': raw}))

    def setUp(self):
        class Cursor(sqlite3.Cursor):
            def execute(self, sql, parameters=()):
                return super().execute(sql.replace('%s', '?'), parameters)

        self.db = sqlite3.connect(':memory:')
        self.db.row_factory = sqlite3.Row
        self.addCleanup(self.db.close)
        self.db.execute('''CREATE TABLE country_holiday_calendars (
            id TEXT PRIMARY KEY, country TEXT, year INTEGER, holidays TEXT,
            fetched_at TEXT, last_error TEXT)''')
        self.cache_views = SimpleNamespace(
            table_exists=lambda name: name == calendars.TABLE,
            table_name=lambda name: name,
            fetch_all=lambda sql, params=None: [dict(row) for row in self.db.execute(sql.replace('%s', '?'), params or [])],
            connection=SimpleNamespace(vendor='sqlite', cursor=lambda: closing(self.db.cursor(factory=Cursor))),
            rows_as_dicts=lambda cursor: [dict(row) for row in cursor.fetchall()],
            parse_json_value=lambda value, default: json.loads(value) if isinstance(value, str) else value or default,
            json_db_value=json.dumps, invalidate_curriculum_cache=Mock(),
            parse_date=lambda value: date.fromisoformat(str(value)) if value else None,
        )
        self.enterContext(patch.object(calendars, '_views', return_value=self.cache_views))
        self.enterContext(patch.object(calendars.transaction, 'atomic', side_effect=lambda: nullcontext()))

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
        self.db.execute('UPDATE country_holiday_calendars SET fetched_at=? WHERE country=?',
                        [(datetime.now(timezone.utc) - timedelta(days=31)).isoformat(), 'SA'])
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
        with patch.object(views, 'fetch_cohort_row', return_value={'calendar_policy': selected}):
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
        from learner_api.weekly_calendar import cohort_holidays
        self.cache('SA')
        cohort = dict(cohort_id='SYNTHETIC-SA', start_date='2026-09-01', end_date='2026-12-31',
                      calendar_policy=normalise_policy({'country': 'SA'}))
        envelopes = [dict(source='cohort', payload=cohort), dict(source='england', payload={
            'id': 'england-and-wales:2026-09-22', 'holiday_date': '2026-09-22',
            'division': 'england-and-wales', 'title': 'Synthetic England holiday'})]
        with patch.object(views, 'fetch_all', return_value=envelopes), patch.object(views, 'table_exists', return_value=True):
            self.assertEqual([row['country'] for row in cohort_holidays(['SYNTHETIC-SA'])['SYNTHETIC-SA']], ['SA'])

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
                {'name': 'Synthetic National Day', 'type': ['National holiday'], 'date': {'iso': day}},
                {'name': 'Synthetic observance', 'type': ['Observance'], 'date': {'iso': day}},
            ]}}
        with patch.object(calendars.requests, 'get', return_value=Mock(status_code=200, json=lambda: body('2026-09-23'))) as request:
            first = calendars.fetch_holidays('SA', 2026)
            self.assertEqual(request.call_args.kwargs['params']['country'], 'SA')
        with patch.object(calendars.requests, 'get', return_value=Mock(status_code=200, json=lambda: body('2026-09-24'))):
            moved = calendars.fetch_holidays('SA', 2026)
        self.assertEqual(len(first), 1)
        self.assertEqual(first[0]['id'], moved[0]['id'])
        self.assertNotEqual(first[0]['startDate'], moved[0]['startDate'])
