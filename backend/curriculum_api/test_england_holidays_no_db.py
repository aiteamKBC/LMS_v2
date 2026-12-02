"""England holiday isolation, using only an in-memory SQLite fixture and mocked HTTP."""
import json
import sqlite3
from unittest.mock import Mock, patch
from types import SimpleNamespace

from django.test import RequestFactory, SimpleTestCase

from . import england_holidays, views
from . import calendar_endpoints, country_calendars
from .calendar_policy import normalise_policy
from .delivery_calendar import policy_holidays
from .country_calendar_scheduler import start_scheduler


class EnglandHolidayIsolationTests(SimpleTestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.execute('''CREATE TABLE england_holidays (
            id TEXT, division TEXT, holiday_date TEXT, title TEXT
        )''')
        self.db.executemany('INSERT INTO england_holidays VALUES (?, ?, ?, ?)', [
            ('england-and-wales:2026-04-06', 'england-and-wales', '2026-04-06', 'Easter Monday'),
            ('scotland:2026-11-30', 'scotland', '2026-11-30', "St Andrew's Day"),
            ('northern-ireland:2026-03-17', 'northern-ireland', '2026-03-17', "St Patrick's Day"),
        ])
        self.db.execute('''CREATE TABLE holidays (
            id TEXT, start_date TEXT, end_date TEXT, label TEXT, is_archived INTEGER
        )''')
        self.db.execute("INSERT INTO holidays VALUES ('manual:training', '2026-06-01', '2026-06-01', 'Staff training', 0)")
        self.enterContext(patch.object(views, 'table_exists', side_effect=lambda name: name in {'england_holidays', 'holidays'}))
        self.enterContext(patch.object(views, 'table_name', side_effect=lambda name: name))
        self.enterContext(patch.object(views, 'fetch_all', side_effect=self.fetch_all))
        self.enterContext(patch.object(views, 'authored_holiday_table_name', return_value='holidays'))


    def fetch_all(self, sql, params=None):
        return [dict(row) for row in self.db.execute(sql.replace('%s', '?'), params or [])]


    @patch.object(england_holidays.requests, 'get')
    def test_feed_with_all_uk_divisions_imports_only_england(self, get):
        get.return_value = Mock(json=lambda: {
            division: {'events': [{'date': day, 'title': label}]}
            for division, day, label in [
                ('england-and-wales', '2026-04-06', 'Easter Monday'),
                ('scotland', '2026-11-30', "St Andrew's Day"),
                ('northern-ireland', '2026-03-17', "St Patrick's Day"),
            ]
        })
        incoming = england_holidays.read_feed()
        self.assertEqual(list(incoming), ['2026-04-06'])


    @patch.object(england_holidays.requests, 'get')
    def test_missing_england_feed_never_falls_back_to_another_division(self, get):
        get.return_value = Mock(json=lambda: {
            'scotland': {'events': [{'date': '2026-11-30', 'title': "St Andrew's Day"}]},
        })
        with self.assertRaises(england_holidays.FeedUnavailable):
            england_holidays.read_feed()


    def test_audit_calendar_excludes_foreign_rows(self):
        from audit_api.actual_hours.holidays import load_calendar
        self.db.execute('ALTER TABLE england_holidays ADD COLUMN data_version TEXT')
        class Cursor:
            def execute(inner, sql, params):
                inner.rows = self.db.execute(sql.replace('"Last_audit"."bank_holidays_england_wales"', 'england_holidays').replace('%s', '?'), params)

            def fetchall(inner):
                from datetime import date
                return [(date.fromisoformat(row[0]), row[1], row[2]) for row in inner.rows]

        from datetime import date
        calendar = load_calendar(Cursor())
        self.assertTrue(calendar.is_holiday(date(2026, 4, 6)))
        self.assertFalse(calendar.is_holiday(date(2026, 3, 17)))
        self.assertFalse(calendar.is_holiday(date(2026, 11, 30)))



class RetainedCountryCalendarTests(SimpleTestCase):
    """Merge decision: dev country support, no destructive England-only retirement."""
    def reference(self):
        return {code: {'country_code': code, 'country_name': name, 'is_supported': True,
                       'default_weekend_days': days}
                for code, name, days in [('GB', 'England', ['Saturday', 'Sunday']),
                                         ('EG', 'Egypt', ['Friday', 'Saturday'])]}

    def test_supported_countries_preserve_their_rest_days(self):
        for code, days in [('GB', ['Saturday', 'Sunday']), ('EG', ['Friday', 'Saturday'])]:
            for observe in (True, False):
                policy = normalise_policy({'country': code, 'observePublicHolidays': observe}, reference=self.reference())
                self.assertEqual(policy['country'], code)
                self.assertEqual(policy['weekendDays'], days)
                self.assertEqual(policy['observePublicHolidays'], observe)

    def test_unsupported_country_never_silently_becomes_england(self):
        with self.assertRaises(ValueError):
            normalise_policy({'country': 'ZZ'}, reference=self.reference())

    def test_foreign_holidays_are_read_for_the_selected_country_only(self):
        from curriculum_api.catalogue.infrastructure import delivery_calendar_runtime as runtime
        policy = normalise_policy({'country': 'EG'}, reference=self.reference())
        holiday = {'id': 'eg:1', 'label': 'Synthetic holiday', 'startDate': '2026-06-01', 'endDate': '2026-06-01'}
        with patch.object(runtime, 'holidays_for_period', return_value=[holiday]) as read:
            self.assertEqual(policy_holidays(policy, '2026-01-01', '2026-12-31', []), [holiday])
            read.assert_called_once_with('EG', '2026-01-01', '2026-12-31')

    def test_public_holidays_off_does_not_fetch_foreign_data(self):
        from curriculum_api.catalogue.infrastructure import delivery_calendar_runtime as runtime
        policy = normalise_policy({'country': 'EG', 'observePublicHolidays': False}, reference=self.reference())
        with patch.object(runtime, 'holidays_for_period') as read:
            self.assertEqual(policy_holidays(policy, '2026-01-01', '2026-12-31', []), [])
            read.assert_not_called()

    def test_compatibility_migrations_preserve_countries_and_history(self):
        import importlib
        for name, function in [('0092_england_only_holiday_calendars', 'use_england_calendars'),
                               ('0093_official_england_holidays_only', 'retire_manual_holidays')]:
            module = importlib.import_module('curriculum_api.migrations.' + name)
            editor = Mock()
            self.assertEqual(getattr(module, function)(None, editor), {})
            self.assertEqual(module.Migration.operations, [])
            self.assertEqual(editor.mock_calls, [])
