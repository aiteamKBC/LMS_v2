"""Persisted country/schedule regressions for the verified local PostgreSQL runner."""
import copy
import importlib
import threading
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from django.db import connection, connections
from coach_api.tests_support.persisted_fixtures import curriculum_session

from . import country_calendars as calendars, views
from .calendar_policy import normalise_policy
from .tests import CurriculumPersistenceTransactionHarness


def official(country):
    return dict(id=f'calendarific:{country}', label=f'Synthetic {country} public holiday',
                startDate='2026-09-23', endDate='2026-09-23', source='calendarific', country=country)


class CountryCalendarPersistenceTests(CurriculumPersistenceTransactionHarness):
    def setUp(self):
        super().setUp()
        curriculum_session(self, self.client)
        migration = importlib.import_module('curriculum_api.migrations.0090_delivery_calendars')
        with connection.schema_editor() as editor:
            migration.add_delivery_calendars(None, editor)
        # Authoring synchronizes KSB child rows through the real SQL path. The
        # shared Teams fixture provisions their parent, but not this unmanaged
        # child model, so provide its current ORM schema in the disposable DB.
        from learner_api.models import LearnerProgressKsb
        with connection.cursor() as cursor:
            # Legacy reporting fields are externally managed and absent from
            # the ORM fixture; the real KSB synchronization query reads this
            # text month column (as in tests_learner_activity_status).
            cursor.execute('ALTER TABLE "Learner".learner_progress_entries ADD COLUMN IF NOT EXISTS reporting_month text')
            cursor.execute('ALTER TABLE "Learner".learner_progress_entries ADD COLUMN IF NOT EXISTS curriculum_component_ref text')
            cursor.execute('SELECT to_regclass(%s)', ['"Learner".learner_progress_ksbs'])
            missing = cursor.fetchone()[0] is None
        if missing:
            with connection.schema_editor() as editor:
                editor.create_model(LearnerProgressKsb)
        with connection.cursor() as cursor:
            cursor.execute(f'DELETE FROM {views.table_name(calendars.TABLE)}')
        views.invalidate_curriculum_cache()

    def import_calendar(self, country):
        with patch.object(calendars, 'fetch_holidays', return_value=[official(country)]):
            return calendars.ensure_calendar(country, 2026)

    def test_cohort_country_survives_partial_rename_and_explicit_inheritance_restores_default(self):
        self.import_calendar('SA')
        egypt = self.import_calendar('EG')
        selected = normalise_policy({'country': 'SA'})
        response = self.post_json('/curriculum_api/curriculum/cohorts/', dict(
            name='Synthetic Saudi cohort', programme='Synthetic programme', startDate='2026-09-01',
            durationMonths=3, calendarPolicy=selected))
        self.assertEqual(response.status_code, 201, response.content)
        identifier = response.json()['cohort']['id']
        # Simulate a saved policy from before manual closures were retired.
        # Reading and renaming must not fail or erase its historical evidence.
        historical = {**selected, 'manualHolidays': [dict(id='retired:1', startDate='2026-09-30')]}
        with connection.cursor() as cursor:
            cursor.execute(f'UPDATE {views.table_name(views.COHORT_AUTHORING_DETAILS_TABLE)} '
                           'SET calendar_policy = %s WHERE cohort_id = %s',
                           [views.json_db_value(historical), identifier])
        views.invalidate_curriculum_cache()
        self.assertEqual([row['country'] for row in views.cohort_selected_holidays_by_cohort([identifier])[identifier]], ['SA'])
        response = self.patch_json(f'/curriculum_api/curriculum/cohorts/{identifier}/', {'name': 'Renamed Saudi cohort'})
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(views.parse_json_value(views.fetch_cohort_row(identifier)['calendar_policy'], None), historical)
        self.assertEqual(next(row for row in calendars.saved_calendars() if row['country'] == 'EG'), egypt)
        response = self.patch_json(f'/curriculum_api/curriculum/cohorts/{identifier}/', {'calendarPolicy': None})
        self.assertEqual(response.status_code, 200, response.content)
        self.assertIsNone(views.fetch_cohort_row(identifier)['calendar_policy'])

    def test_module_inherits_foreign_holidays_without_rewriting_weeks_on_rename(self):
        self.import_calendar('SA')
        tree = self.tree_payload()
        tree['cohorts'][0]['calendarPolicy'] = normalise_policy({'country': 'SA'})
        tree['cohorts'][0]['durationMonths'] = 3
        tree['cohorts'][0]['endDate'] = '2026-11-30'
        tree['cohorts'][0]['groups'][0]['modules'] = []
        response = self.post_json('/curriculum_api/curriculum/programmes/tree/', tree)
        self.assertEqual(response.status_code, 200, response.content)
        response = self.post_json('/curriculum_api/curriculum/groups/GROUP-DATA-1/modules/', dict(
            moduleName='Synthetic inherited Saudi module', startDate='2026-09-21', endDate='2026-10-04',
            weeks=2, sessionsNumber=2, scheduleMode='custom', weekBoundaryMode='calendar', weekStartsOn='Monday',
            weeklySchedule=[dict(day='Wednesday', startTime='09:00', endTime='10:00')], tutor='Unassigned',
            calendarPolicy=None))
        self.assertEqual(response.status_code, 200, response.content)
        identifier = response.json()['created'][0]['catalogueId']
        structure = views.get_authoring_structure_payload(identifier)
        self.assertIsNone(structure['calendarPolicy'])
        self.assertEqual(structure['weekStartsOn'], 'Monday')
        before = copy.deepcopy(structure['weekStructure'])
        row = views.authoring_fetch_all(views.AUTHORING_MODULES_TABLE, 'module_catalogue_id = %s', [identifier])[0]
        plan = views.module_session_plan_for_weeks(row, 2)
        self.assertEqual([item['date'] for item in plan['sessions']], ['2026-09-30'])
        self.assertTrue(plan['weeks'][0]['holidayWeek'])
        response = self.patch_json(f'/curriculum_api/curriculum/modules/{identifier}/', {'name': 'Renamed inherited module'})
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(views.get_authoring_structure_payload(identifier)['weekStructure'], before)

    def test_simultaneous_first_imports_share_one_provider_request_and_one_record(self):
        barrier = threading.Barrier(2)

        def load():
            try:
                barrier.wait(timeout=10)
                return calendars.ensure_calendar('SA', 2026)['id']
            finally:
                connections['default'].close()

        with patch.object(calendars, 'fetch_holidays', return_value=[official('SA')]) as fetch:
            with ThreadPoolExecutor(max_workers=2) as pool:
                self.assertEqual(list(pool.map(lambda _: load(), range(2))), ['SA:2026', 'SA:2026'])
        fetch.assert_called_once_with('SA', 2026)
        self.assertEqual(len(calendars.saved_calendars()), 1)
