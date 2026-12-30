"""England holiday isolation, using only an in-memory SQLite fixture and mocked HTTP."""
import json
import sqlite3
from unittest.mock import Mock, patch
from types import SimpleNamespace

from django.test import RequestFactory, SimpleTestCase

from ... import views
from .parity.composition_test_support import composition_fixture
from ...catalogue.application import england_holidays
from ... import country_calendars
from ...catalogue.api import calendar_endpoints
from ...calendar_policy import normalise_policy
from ...delivery_calendar import policy_holidays
from ...catalogue.infrastructure.country_calendar_scheduler import start_scheduler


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
        self.enterContext(composition_fixture(views, 'table_exists', side_effect=lambda name: name in {'england_holidays', 'holidays'}))
        self.enterContext(composition_fixture(views, 'table_name', side_effect=lambda name: name))
        self.enterContext(composition_fixture(views, 'fetch_all', side_effect=self.fetch_all))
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
        holiday = {'id': 'eg:1', 'source': 'calendarific', 'country': 'EG', 'label': 'Synthetic holiday', 'startDate': '2026-06-01', 'endDate': '2026-06-01'}
        with patch.object(runtime, 'holidays_for_period', return_value=[holiday]) as read:
            self.assertEqual(policy_holidays(policy, '2026-01-01', '2026-12-31', []), [holiday])
            read.assert_called_once_with('EG', '2026-01-01', '2026-12-31')

    def test_public_holidays_off_does_not_fetch_foreign_data(self):
        from curriculum_api.catalogue.infrastructure import delivery_calendar_runtime as runtime
        policy = normalise_policy({'country': 'EG', 'observePublicHolidays': False}, reference=self.reference())
        with patch.object(runtime, 'holidays_for_period') as read:
            self.assertEqual(policy_holidays(policy, '2026-01-01', '2026-12-31', []), [])
            read.assert_not_called()

    def test_manual_and_foreign_dates_do_not_close_england_delivery(self):
        from copy import deepcopy
        from curriculum_api.calendar_policy import apply_holiday_choices
        official = {'id': 'england-and-wales:2026-04-06', 'source': 'gov.uk', 'country': 'GB'}
        manual = {'id': 'manual:one', 'source': 'authored', 'country': 'GB'}
        foreign = {'id': 'eg:one', 'source': 'calendarific', 'country': 'EG'}
        rows = [official, manual, foreign]
        original = deepcopy(rows)
        policy = {'country': 'GB', 'observePublicHolidays': True, 'excludedHolidayIds': [], 'manualHolidays': [manual]}
        self.assertEqual(apply_holiday_choices(policy, rows), [official])
        self.assertEqual(apply_holiday_choices(None, rows), [official])
        self.assertEqual(apply_holiday_choices({**policy, 'observePublicHolidays': False}, rows), [])
        self.assertEqual(rows, original)
        self.assertEqual(policy['manualHolidays'], [manual])

    def test_normalized_manual_decision_is_retained_but_cannot_close_a_module(self):
        from curriculum_api.catalogue.domain.module_holiday_decisions import resolve_calendar
        manual = {'calendar_holiday_id': 'LOCAL-1', 'id': 'manual:one', 'source_kind': 'local', 'country_code': 'GB'}
        official = {'calendar_holiday_id': 'GB-1', 'id': 'official:one', 'source_kind': 'england_official', 'country_code': 'GB'}
        decisions = [{'calendar_holiday_id': 'LOCAL-1', 'decision': 'include'}]
        result = resolve_calendar({'country': 'GB', 'observePublicHolidays': True}, [manual, official], module_decisions=decisions)
        self.assertEqual([row['id'] for row in result['effectiveHolidays']], ['official:one'])
        self.assertEqual(result['decisions'], [{'calendarHolidayId': 'LOCAL-1', 'decision': 'include'}])
        self.assertEqual(result['editableHolidayIds'], ['GB-1'])

    def test_compatibility_migrations_preserve_countries_and_history(self):
        import importlib
        for name, function in [('0092_england_only_holiday_calendars', 'use_england_calendars'),
                               ('0093_official_england_holidays_only', 'retire_manual_holidays')]:
            module = importlib.import_module('curriculum_api.migrations.' + name)
            editor = Mock()
            self.assertEqual(getattr(module, function)(None, editor), {})
            self.assertEqual(module.Migration.operations, [])
            self.assertEqual(editor.mock_calls, [])

class EnglandCalendarMigrationTests(SimpleTestCase):
    def test_pending_country_migration_preserves_all_saved_selections_and_caches(self):
        import importlib
        from contextlib import closing
        migration = importlib.import_module('curriculum_api.migrations.0092_england_only_holiday_calendars')
        with sqlite3.connect(':memory:') as raw:
            raw.execute('CREATE TABLE cohorts (id TEXT, calendar_policy TEXT)')
            raw.execute('CREATE TABLE modules (id TEXT, calendar_policy TEXT)')
            raw.execute('CREATE TABLE country_holiday_calendars (id TEXT, country TEXT)')
            raw.executemany('INSERT INTO country_holiday_calendars VALUES (?, ?)', [('eg', 'EG'), ('sa', 'SA'), ('gb', 'GB')])
            # A read view must not be updated as well as its underlying table.
            raw.execute('CREATE VIEW learning_courses AS SELECT * FROM modules')
            original = {'country': 'SA', 'weekendDays': ['Friday', 'Saturday'], 'observePublicHolidays': True,
                        'excludedHolidayIds': ['calendarific:old'], 'manualHolidays': [{'id': 'manual:1', 'label': 'Staff training'}]}
            for table in ('cohorts', 'modules'):
                raw.executemany(f'INSERT INTO {table} VALUES (?, ?)', [
                    ('foreign', json.dumps(original)), ('england', '{"country":"GB"}'), ('inherited', None),
                ])
            db = SimpleNamespace(vendor='sqlite', cursor=lambda: closing(raw.cursor()),
                                 ops=SimpleNamespace(quote_name=lambda name: '"' + name + '"'))
            editor = SimpleNamespace(connection=db)
            self.assertEqual(migration.use_england_calendars(None, editor), {})
            self.assertEqual(raw.execute('SELECT country FROM country_holiday_calendars').fetchall(), [('EG',), ('SA',), ('GB',)])
            for table in ('cohorts', 'modules'):
                rows = dict(raw.execute(f'SELECT id, calendar_policy FROM {table}'))
                self.assertEqual(json.loads(rows['foreign']), original)
                self.assertEqual(json.loads(rows['england']), {'country': 'GB'})
                self.assertIsNone(rows['inherited'])
            self.assertEqual(migration.use_england_calendars(None, editor), {})


class OfficialEnglandCalendarTests(SimpleTestCase):
    def test_working_hours_without_activity_context_does_not_leak_global_closures(self):
        from learner_api import working_hours_holidays as working
        with patch.object(working, 'learner_holiday_details') as read:
            self.assertEqual(working.working_hours_holiday_ranges(), [])
            read.assert_not_called()

    def test_student_weekly_calendar_uses_canonical_module_ownership(self):
        from learner_api.weekly_calendar import prepare_weekly_calendars
        from curriculum_api import delivery_calendar
        modules = [{'id': 'M1', 'cohort_id': 'C1', 'session_holidays': '[]'}]
        canonical = [{'module_catalogue_id': 'M1', 'holidayCalendar': {
            'moduleCatalogueId': 'M1', 'effectivePolicy': {'country': 'GB'},
            'holidays': [{'id': 'england-and-wales:2026-05-25'}]}}]
        with patch.object(delivery_calendar, 'read_module_calendar_context', return_value=canonical) as read:
            self.assertEqual(prepare_weekly_calendars(modules), canonical)
        read.assert_called_once_with([{'id': 'M1', 'module_catalogue_id': 'M1', 'cohort_id': 'C1', 'session_holidays': []}])
        self.assertEqual(modules[0]['session_holidays'], '[]')

    def test_pending_retirement_preserves_history_and_existing_overrides(self):
        import importlib
        from contextlib import closing
        migration=importlib.import_module('curriculum_api.migrations.0093_official_england_holidays_only')
        with sqlite3.connect(':memory:') as raw:
            raw.execute('CREATE TABLE modules (id TEXT,calendar_policy TEXT,session_holidays TEXT,session_overrides TEXT)')
            policy={'country':'GB','manualHolidays':[{'id':'1077','label':'Fanar Eid Aladha'}],'excludedHolidayIds':['official:excluded'],'weekendDays':['Saturday','Sunday']}
            raw.execute('INSERT INTO modules VALUES (?,?,?,?)',['M1',json.dumps(policy),'[{"id":"1077"}]','{"session":"2026-06-09"}'])
            raw.execute('CREATE TABLE holidays (id TEXT,label TEXT,is_archived INTEGER)')
            raw.execute("INSERT INTO holidays VALUES ('1077','Fanar Eid Aladha',0)")
            raw.execute('CREATE VIEW learning_courses AS SELECT * FROM modules')
            db=SimpleNamespace(vendor='sqlite',cursor=lambda:closing(raw.cursor()),ops=SimpleNamespace(quote_name=lambda name:'"'+name+'"'))
            changed=migration.retire_manual_holidays(None,SimpleNamespace(connection=db))
            self.assertEqual(changed, {})
            stored,own,overrides=raw.execute('SELECT calendar_policy,session_holidays,session_overrides FROM modules').fetchone()
            self.assertEqual(json.loads(stored),policy)
            self.assertEqual(json.loads(own),[{'id':'1077'}])
            self.assertEqual(overrides,'{"session":"2026-06-09"}')
            self.assertEqual(raw.execute('SELECT id,label,is_archived FROM holidays').fetchall(), [('1077','Fanar Eid Aladha',0)])
            self.assertFalse(any(migration.retire_manual_holidays(None,SimpleNamespace(connection=db)).values()))
