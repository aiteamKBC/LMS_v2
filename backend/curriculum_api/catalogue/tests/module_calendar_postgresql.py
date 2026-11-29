"""Actual canonical calendar SQL in disposable PostgreSQL; synthetic rows only."""
import unittest
import json
from datetime import datetime, timedelta, timezone
from django.db import connection
from django.test.utils import CaptureQueriesContext
from curriculum_api.catalogue.infrastructure.module_calendar import prepare_module_calendars, effective_module_calendar


def query(sql, values=()):
    with connection.cursor() as cursor:
        cursor.execute(sql, values)
        return cursor.fetchall() if cursor.description else []


class ModuleCalendarPostgreSQL(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        assert connection.settings_dict['HOST'] == '127.0.0.1'
        assert connection.settings_dict['NAME'] == 'phase1f'
        query('CREATE SCHEMA curriculum')
        cls.addClassCleanup(lambda: query('DROP SCHEMA curriculum CASCADE'))
        query('CREATE TABLE curriculum.calendar_countries(country_code text PRIMARY KEY,country_name text,is_supported boolean,default_weekend_days text[])')
        fields = 'start_date date,end_date date,calendar_country_code text,observe_public_holidays boolean,weekend_days_mode text,weekend_days text[]'
        query('CREATE TABLE curriculum.cohorts(cohort_id varchar PRIMARY KEY,' + fields + ')')
        query('CREATE TABLE curriculum.modules(module_catalogue_id varchar PRIMARY KEY,cohort_id varchar REFERENCES curriculum.cohorts,' + fields + ')')
        query('''CREATE TABLE curriculum.country_holiday_calendars (
            country varchar(2), year integer, fetched_at timestamptz, last_error text,
            holidays jsonb NOT NULL DEFAULT '[]'::jsonb)''')
        query('''CREATE TABLE curriculum.calendar_holidays(id text PRIMARY KEY,source_record_id text,source_kind text,
            country_code text,is_archived boolean,label text,start_date date,end_date date,category text,color text,
            notes text,division text,bunting boolean)''')
        for owner, column in [('cohort', 'cohort_id'), ('module', 'module_catalogue_id')]:
            query(f'''CREATE TABLE curriculum.{owner}_calendar_holidays(id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                {column} varchar REFERENCES curriculum.{owner}s({column}) ON DELETE RESTRICT,
                calendar_holiday_id text REFERENCES curriculum.calendar_holidays(id) ON DELETE RESTRICT,
                decision varchar(10) CHECK(decision IN ('include','exclude')),created_at timestamptz DEFAULT now(),
                updated_at timestamptz DEFAULT now(),UNIQUE({column},calendar_holiday_id))''')
        query("INSERT INTO curriculum.calendar_countries VALUES ('GB','England',true,'{Saturday,Sunday}'), ('US','United States',true,'{Saturday,Sunday}')")
        query("INSERT INTO curriculum.calendar_countries VALUES ('SA','Saudi Arabia',true,'{Friday,Saturday}')")
        query("INSERT INTO curriculum.cohorts VALUES ('C','2030-01-01','2030-12-31','GB',true,'inherit','{}')")
        for number in range(1, 13):
            name = f'M{number}'
            query("INSERT INTO curriculum.modules VALUES (%s,'C','2030-01-01','2030-06-01',NULL,NULL,'inherit','{}')", [name])
        for ident, archived, country, kind in [('H', False, 'GB', 'england_official'), ('A', True, 'GB', 'local'), ('U', False, 'US', 'country_official')]:
            query('INSERT INTO curriculum.calendar_holidays(id,source_record_id,source_kind,country_code,is_archived,label,start_date,end_date) '
                  "VALUES (%s,%s,%s,%s,%s,'Synthetic','2030-02-01','2030-02-01')", [ident, 'public-' + ident, kind, country, archived])

    def setUp(self):
        from curriculum_api import schema_gate
        from curriculum_api.catalogue.infrastructure import database_reads
        schema_gate.reset_verification_cache()
        database_reads._TABLE_EXISTS_CACHE.clear()
        query('DELETE FROM curriculum.country_holiday_calendars')
        query('DELETE FROM curriculum.module_calendar_holidays')
        query('DELETE FROM curriculum.cohort_calendar_holidays')
        query("INSERT INTO curriculum.cohort_calendar_holidays(cohort_id,calendar_holiday_id,decision) VALUES ('C','H','exclude')")

    def modules(self):
        return [{'module_catalogue_id': name, 'cohort_id': 'C', 'start_date': '2030-01-01', 'end_date': '2030-06-01',
                 'calendar_country_code': None, 'observe_public_holidays': None, 'weekend_days_mode': 'inherit', 'weekend_days': []}
                for name in ('M1', 'M2')]

    def test_actual_batch_reads_and_sibling_isolation(self):
        query("INSERT INTO curriculum.module_calendar_holidays(module_catalogue_id,calendar_holiday_id,decision) VALUES ('M1','H','include')")
        with CaptureQueriesContext(connection) as queries:
            result = prepare_module_calendars(self.modules())
        self.assertEqual(len(queries), 5)
        self.assertEqual(len(result[0]['holidayCalendar']['effectiveHolidays']), 1)
        self.assertEqual(result[1]['holidayCalendar']['effectiveHolidays'], [])
        self.assertEqual(sum('FROM curriculum.module_calendar_holidays' in q['sql'] for q in queries), 1)

    def test_archived_and_foreign_links_retained_but_inert(self):
        for identity in ('A', 'U'):
            query("INSERT INTO curriculum.module_calendar_holidays(module_catalogue_id,calendar_holiday_id,decision) VALUES ('M1',%s,'include')", [identity])
        calendar = prepare_module_calendars(self.modules())[0]['holidayCalendar']
        self.assertEqual(calendar['effectiveHolidays'], [])
        self.assertEqual(calendar['editableHolidayIds'], ['H'])
        self.assertEqual(len(calendar['decisions']), 2)

    def test_actual_runtime_module_lookup_uses_stored_decisions(self):
        query("INSERT INTO curriculum.module_calendar_holidays(module_catalogue_id,calendar_holiday_id,decision) VALUES ('M1','H','include')")
        self.assertTrue(effective_module_calendar({'module_catalogue_id': 'M1'})['effectiveHolidays'])

    def test_explicit_false_blocks_official_include(self):
        query("INSERT INTO curriculum.module_calendar_holidays(module_catalogue_id,calendar_holiday_id,decision) VALUES ('M1','H','include')")
        module = {**self.modules()[0], 'observe_public_holidays': False}
        self.assertEqual(prepare_module_calendars([module])[0]['holidayCalendar']['effectiveHolidays'], [])

    def test_customized_weekends_preserve_cohort_exclusion(self):
        module = {**self.modules()[0], 'weekend_days_mode': 'override', 'weekend_days': ['Friday']}
        self.assertEqual(prepare_module_calendars([module])[0]['holidayCalendar']['effectiveHolidays'], [])

    def snapshot(self, country='US', year=2030, *, identity='public-U', age=0):
        row = {'id': identity, 'source': 'calendarific', 'country': country,
               'label': 'Synthetic', 'startDate': f'{year}-02-01', 'endDate': f'{year}-02-01'}
        query('INSERT INTO curriculum.country_holiday_calendars VALUES (%s,%s,%s,%s,%s)',
              [country, year, datetime.now(timezone.utc) - timedelta(days=age), '', json.dumps([row])])

    def snapshot_queries(self, captured):
        return [q['sql'] for q in captured if 'select * from "curriculum"."country_holiday_calendars"' in q['sql'].lower()]

    def test_international_batch_reads_once_across_countries_years_and_periods(self):
        for country in ('US', 'SA'):
            for year in (2030, 2031):
                self.snapshot(country, year, identity=f'{country}-{year}')
        # Distinct periods/countries and shared snapshot rows, with no canonical
        # identities: reading remains supported but persistence stays disabled.
        modules = [{**self.modules()[i % 2], 'module_catalogue_id': f'M{i + 1}', 'calendar_country_code': country,
                    'start_date': f'2030-01-{i + 1:02d}', 'end_date': '2031-12-31'}
                   for i, country in enumerate(['US', 'SA'] * 6)]
        with CaptureQueriesContext(connection) as captured:
            result = prepare_module_calendars(modules)
        self.assertEqual(len(self.snapshot_queries(captured)), 1)
        self.assertEqual(len(captured), 6)  # Four other reads + schema probe + one coherent definition/snapshot SELECT.
        for row in result:
            calendar = row['holidayCalendar']
            expected = [f'{row["calendar_country_code"]}-{year}' for year in (2030, 2031)]
            self.assertEqual([h['id'] for h in calendar['effectiveHolidays']], expected)
            self.assertFalse(any(h['editable'] for h in calendar['effectiveHolidays']))

    def test_empty_snapshot_collection_is_read_once_and_remains_unavailable(self):
        modules = [{**row, 'calendar_country_code': 'US', 'start_date': f'2030-01-0{i + 1}'}
                   for i, row in enumerate(self.modules())]
        with CaptureQueriesContext(connection) as captured:
            result = prepare_module_calendars(modules)
        self.assertEqual(len(self.snapshot_queries(captured)), 1)
        for row in result:
            self.assertIn('Sync US public holidays for 2030', row['_calendar_error'])
            self.assertNotIn('holidayCalendar', row)

    def test_expired_country_does_not_contaminate_another_module(self):
        self.snapshot('US', age=30)
        self.snapshot('SA', identity='SA-current')
        modules = [{**row, 'calendar_country_code': country}
                   for row, country in zip(self.modules(), ('US', 'SA'))]
        with CaptureQueriesContext(connection) as captured:
            result = prepare_module_calendars(modules)
        self.assertEqual(len(self.snapshot_queries(captured)), 1)
        self.assertIn('Sync US public holidays for 2030', result[0]['_calendar_error'])
        self.assertEqual([h['id'] for h in result[1]['holidayCalendar']['effectiveHolidays']], ['SA-current'])

    def test_snapshot_cache_is_operation_local_and_decisions_are_module_local(self):
        self.snapshot()
        query("INSERT INTO curriculum.module_calendar_holidays(module_catalogue_id,calendar_holiday_id,decision) VALUES ('M1','U','exclude')")
        modules = [{**row, 'calendar_country_code': 'US'} for row in self.modules()]
        with CaptureQueriesContext(connection) as first_queries:
            first = prepare_module_calendars(modules)
        self.assertEqual(first[0]['holidayCalendar']['effectiveHolidays'], [])
        self.assertEqual([h['id'] for h in first[1]['holidayCalendar']['effectiveHolidays']], ['public-U'])
        query("UPDATE curriculum.country_holiday_calendars SET holidays='[]'::jsonb")
        with CaptureQueriesContext(connection) as next_queries:
            second = prepare_module_calendars(modules)
        self.assertEqual(len(self.snapshot_queries(first_queries)), 1)
        self.assertEqual(len(self.snapshot_queries(next_queries)), 1)
        self.assertEqual([r['holidayCalendar']['effectiveHolidays'] for r in second], [[], []])
        self.assertEqual([h['id'] for h in first[1]['holidayCalendar']['effectiveHolidays']], ['public-U'])

    def test_gb_disabled_and_undated_inputs_do_not_load_snapshots(self):
        cases = [self.modules(), [{**r, 'calendar_country_code': 'US', 'observe_public_holidays': False}
                                 for r in self.modules()],
                 [{**self.modules()[0], 'cohort_id': None, 'calendar_country_code': 'US',
                   'start_date': None, 'end_date': None}]]
        for modules in cases:
            with CaptureQueriesContext(connection) as captured:
                result = prepare_module_calendars(modules)
            self.assertEqual(self.snapshot_queries(captured), [])
            if modules[0]['start_date'] is None:
                self.assertIn('Set delivery dates', result[0]['_calendar_error'])
