"""England holiday isolation, using only an in-memory SQLite fixture and mocked HTTP."""
import json
import sqlite3
from unittest.mock import Mock, patch
from types import SimpleNamespace

from django.test import RequestFactory, SimpleTestCase

from . import england_holidays, views
from . import calendar_endpoints, country_calendars
from .calendar_policy import COUNTRIES, normalise_policy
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

    def test_curriculum_reads_only_official_england_bank_holidays(self):
        rows = views.get_holiday_rows()
        self.assertEqual([row['id'] for row in rows], [
            'england-and-wales:2026-04-06',
        ])
        self.assertEqual(views.get_holiday_rows(include_archived=True), rows)

    def test_manual_holiday_api_writes_are_disabled(self):
        factory = RequestFactory()
        for method, endpoint, args in [
            ('post', views.curriculum_holiday_collection, []),
            ('patch', views.curriculum_holiday_detail, ['1077']),
            ('delete', views.curriculum_holiday_detail, ['1077']),
        ]:
            response = endpoint(getattr(factory, method)('/holidays/', data='{}', content_type='application/json'), *args)
            self.assertEqual(response.status_code, 405)

    def test_fanar_in_policy_or_module_overrides_never_becomes_an_england_holiday(self):
        manual = {'id': '1077', 'label': 'Fanar Eid Aladha', 'startDate': '2026-05-14', 'endDate': '2026-06-07', 'source': 'authored'}
        with self.assertRaisesRegex(ValueError, 'Only official England'):
            normalise_policy({'country': 'GB', 'manualHolidays': [manual]})
        policy = {'country': 'GB', 'observePublicHolidays': True, 'excludedHolidayIds': [], 'manualHolidays': [manual]}
        official = [views.serialize_holiday_row(row) for row in views.get_holiday_rows()]
        self.assertEqual(policy_holidays(policy, '2026-01-01', '2026-12-31', [*official, manual]), official)
        from datetime import date
        plan = views.module_delivery_session_plan({'session_week_day': 'Thursday', 'session_holidays': [manual]}, 1, date(2026, 5, 14), [manual])
        self.assertFalse(plan.get('closedWeeks'))
        self.assertFalse(plan.get('skippedHolidays'))

    def test_employer_projection_excludes_fanar_even_from_a_legacy_cohort_answer(self):
        from learner_api.employer_learning import read_holiday_calendar
        official = views.serialize_holiday_row(views.get_holiday_rows()[0])
        manual = {'id': '1077', 'label': 'Fanar Eid Aladha', 'startDate': '2026-05-14', 'endDate': '2026-06-07', 'source': 'authored'}
        with patch.object(views, 'cohort_selected_holidays_by_cohort', return_value={'C1': [official, manual]}):
            result = read_holiday_calendar(SimpleNamespace(_case_file_profile=SimpleNamespace(cohort_id='C1')), [])
        self.assertTrue(result['available'])
        self.assertEqual([item['id'] for item in result['holidays']], [official['id']])

    @patch.object(england_holidays, 'sync_status', return_value={})
    @patch.object(england_holidays, 'auto_sync_if_due', return_value=False)
    def test_england_reference_endpoint_excludes_other_divisions(self, _auto, _status):
        response = views.curriculum_england_holidays(RequestFactory().get('/england-holidays/'))
        payload = json.loads(response.content)
        self.assertEqual(payload['count'], 1)
        self.assertEqual(payload['results'][0]['division'], 'england-and-wales')

    def test_foreign_bank_holidays_do_not_close_england_delivery_dates(self):
        rows = [views.serialize_holiday_row(row) for row in views.get_holiday_rows()]
        self.assertEqual(views.england_non_delivery_reason('2026-11-30', rows), '')
        self.assertEqual(views.england_non_delivery_reason('2026-03-17', rows), '')
        self.assertIn('Easter Monday', views.england_non_delivery_reason('2026-04-06', rows))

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

    def test_foreign_policies_are_rejected_with_public_holidays_on_or_off(self):
        self.assertEqual([country[0] for country in COUNTRIES], ['GB'])
        for country in ('EG', 'SA', 'AE', 'QA', 'KW', 'BH', 'OM', 'US', 'CA', 'AU', 'GB-SCT', 'GB-NIR'):
            for observe in (True, False):
                with self.subTest(country=country, observe=observe):
                    with self.assertRaisesRegex(ValueError, 'Only England'):
                        normalise_policy({'country': country, 'observePublicHolidays': observe})
                    with self.assertRaisesRegex(country_calendars.CalendarUnavailable, 'Only England'):
                        policy_holidays({'country': country, 'observePublicHolidays': observe}, '2026-01-01', '2026-12-31', [])

    @patch('requests.get', side_effect=AssertionError('No foreign HTTP requests allowed'))
    def test_retired_imports_and_background_refresh_never_read_or_fetch_foreign_data(self, _get):
        self.assertFalse(start_scheduler())
        self.assertEqual(country_calendars.saved_calendars(), [])
        self.assertEqual(country_calendars.sync_saved(), [])
        self.assertEqual(country_calendars.sync_saved(due_only=True), [])
        for loader in (country_calendars.fetch_holidays, country_calendars.ensure_calendar):
            with self.assertRaisesRegex(country_calendars.CalendarUnavailable, 'Only England'):
                loader('EG', 2026)

    @patch('login.permissions.authenticate_request', return_value=SimpleNamespace(role='staff'))
    def test_reference_api_exposes_only_england(self, _auth):
        response = calendar_endpoints.country_calendars(RequestFactory().get('/country-calendars/'))
        self.assertEqual(response.status_code, 200)
        payload = json.loads(response.content)
        self.assertEqual([row['code'] for row in payload['countries']], ['GB'])
        self.assertEqual(payload['calendars'], [])

    @patch.object(england_holidays, 'run_sync', return_value={'status': 'ok'})
    @patch('login.permissions.authenticate_request', return_value=SimpleNamespace(role='staff'))
    def test_apis_reject_foreign_requests_before_any_sync(self, _auth, sync):
        factory = RequestFactory()
        for endpoint in (calendar_endpoints.country_calendars, calendar_endpoints.sync_country_calendars):
            for country in ('EG', 'US', 'GB-SCT', 'GB-NIR'):
                with self.subTest(endpoint=endpoint.__name__, country=country):
                    request = factory.post('/country-calendars/', data=json.dumps({
                        'country': country, 'startDate': '2026-01-01', 'endDate': '2026-12-31', 'year': 2026,
                    }), content_type='application/json')
                    response = endpoint(request)
                    self.assertEqual(response.status_code, 400)
                    self.assertIn('Only England', json.loads(response.content)['error'])
        sync.assert_not_called()

    @patch.object(england_holidays, 'run_sync', return_value={'status': 'ok'})
    @patch('login.permissions.authenticate_request', return_value=SimpleNamespace(role='admin'))
    def test_sync_all_now_refreshes_only_england(self, _auth, sync):
        request = RequestFactory().post('/country-calendars/sync/', data='{}', content_type='application/json')
        response = calendar_endpoints.sync_country_calendars(request)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(json.loads(response.content), {'success': True, 'england': {'status': 'ok'}, 'calendars': []})
        sync.assert_called_once_with(source='manual', apply=True)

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


class EnglandCalendarMigrationTests(SimpleTestCase):
    def test_saved_foreign_selections_become_england_without_losing_other_settings(self):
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
            self.assertEqual(migration.use_england_calendars(None, editor), {'cohorts': 1, 'modules': 1, 'country_holiday_calendars': 2})
            self.assertEqual(raw.execute('SELECT country FROM country_holiday_calendars').fetchall(), [('GB',)])
            for table in ('cohorts', 'modules'):
                rows = dict(raw.execute(f'SELECT id, calendar_policy FROM {table}'))
                self.assertEqual(json.loads(rows['foreign']), {**original, 'country': 'GB'})
                self.assertEqual(json.loads(rows['england']), {'country': 'GB'})
                self.assertIsNone(rows['inherited'])
            self.assertEqual(migration.use_england_calendars(None, editor), {'cohorts': 0, 'modules': 0, 'country_holiday_calendars': 0})


class OfficialEnglandCalendarTests(SimpleTestCase):
    def test_working_hours_ranges_exclude_manual_fanar_dates(self):
        from contextlib import closing
        from learner_api import working_hours_holidays as working
        with sqlite3.connect(':memory:') as raw:
            raw.execute('CREATE TABLE england_holidays (holiday_date TEXT, division TEXT)')
            raw.execute("INSERT INTO england_holidays VALUES ('2026-05-25','england-and-wales')")
            raw.execute('CREATE TABLE holidays (start_date TEXT,end_date TEXT,is_archived INTEGER)')
            raw.execute("INSERT INTO holidays VALUES ('2026-05-14','2026-06-07',0)")
            class Cursor:
                def execute(inner, sql, params):
                    inner.rows=raw.execute(sql.replace('curriculum.','').replace('%s','?'),params)
                def fetchall(inner): return inner.rows.fetchall()
                def close(inner): pass
            with patch.object(working, 'connection', SimpleNamespace(cursor=lambda: closing(Cursor()))):
                self.assertEqual(working.working_hours_holiday_ranges(), [{'start':'2026-05-25','end':'2026-05-25'}])

    def test_student_weekly_calendar_rejects_authored_and_non_england_envelopes(self):
        from learner_api.weekly_calendar import cohort_holidays
        envelopes = [
            {'source':'cohort','payload':{'cohort_id':'C1','start_date':'2026-01-01'}},
            {'source':'england','payload':{'id':'england-and-wales:2026-05-25','holiday_date':'2026-05-25','division':'england-and-wales','title':'Spring bank holiday'}},
            {'source':'authored','payload':{'id':'1077','start_date':'2026-05-14','end_date':'2026-06-07','label':'Fanar Eid Aladha'}},
            {'source':'england','payload':{'id':'scotland:2026-11-30','holiday_date':'2026-11-30','division':'scotland','title':"St Andrew's Day"}},
        ]
        with patch.object(views,'fetch_all',return_value=envelopes), patch.object(views,'table_exists',return_value=True):
            result=cohort_holidays(['C1'])
        self.assertEqual([row['id'] for row in result['C1']], ['england-and-wales:2026-05-25'])

    def test_manual_retirement_keeps_history_and_unrelated_settings_and_is_idempotent(self):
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
            self.assertEqual(changed, {'modules.manualHolidays':1,'modules.sessionHolidays':1,'holidays.archived':1})
            stored,own,overrides=raw.execute('SELECT calendar_policy,session_holidays,session_overrides FROM modules').fetchone()
            self.assertEqual(json.loads(stored),{**policy,'manualHolidays':[]})
            self.assertEqual(own,'[]')
            self.assertEqual(overrides,'{"session":"2026-06-09"}')
            self.assertEqual(raw.execute('SELECT id,label,is_archived FROM holidays').fetchall(), [('1077','Fanar Eid Aladha',1)])
            self.assertFalse(any(migration.retire_manual_holidays(None,SimpleNamespace(connection=db)).values()))
