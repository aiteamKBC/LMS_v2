"""Real calendar consumers over disposable, synthetic PostgreSQL fixtures only."""
import copy
import json
from unittest.mock import Mock, patch

from django.db import connection
from django.test.utils import CaptureQueriesContext

from curriculum_api.catalogue.tests.module_calendar_postgresql import ModuleCalendarPostgreSQL, query
from curriculum_api.catalogue.infrastructure import session_plan_composition as plans
from curriculum_api.catalogue.infrastructure import session_calendar_composition as sessions
from curriculum_api.catalogue.infrastructure import tutor_availability_composition as tutors
from curriculum_api.catalogue.infrastructure.calendar_runtime import module_schedule_view
from curriculum_api.delivery_calendar import hydrate_module_calendars
from curriculum_api.catalogue.infrastructure.module_calendar import effective_module_calendar
from curriculum_api.catalogue.infrastructure.country_calendar_reads import CalendarUnavailable


class CalendarIntegration3D1(ModuleCalendarPostgreSQL):
    def setUp(self):
        super().setUp()
        query("UPDATE curriculum.modules SET calendar_country_code=NULL,observe_public_holidays=NULL,weekend_days_mode='inherit',weekend_days='{}'")
        query("UPDATE curriculum.cohorts SET calendar_country_code='GB'")

    def schedule(self, identity='M1', **changes):
        return dict(module_catalogue_id=identity, cohort_id='C', start_date='2030-02-01',
                    end_date='2030-02-24', sessions_number=4, weeks_number=4,
                    session_week_day='Friday', tutor_name='Synthetic Tutor', **changes)

    def include(self, identity='H'):
        query("INSERT INTO curriculum.module_calendar_holidays(module_catalogue_id,calendar_holiday_id,decision) VALUES ('M1',%s,'include')", [identity])

    def test_calendar_warning_uses_module_include_and_sibling_empty(self):
        self.include()
        modules = [self.schedule(), self.schedule('M2')]
        links = {row['module_catalogue_id']: [{'date':'2030-02-01','componentId':row['module_catalogue_id']}]
                 for row in modules}
        with CaptureQueriesContext(connection) as captured:
            result = sessions.build_sessions_from_authoring_modules(modules, {'C':[]}, session_links=links)
        self.assertEqual([row['skippedHolidays'] for row in result], [['2030-02-01'], []])
        self.assertEqual([row['date'] for row in result], ['2030-02-01'] * 2)
        self.assertTrue(all(item['sql'].lstrip().upper().startswith('SELECT') for item in captured))

    def test_module_exclude_archived_and_foreign_do_not_warn(self):
        query('DELETE FROM curriculum.cohort_calendar_holidays')
        query("INSERT INTO curriculum.module_calendar_holidays(module_catalogue_id,calendar_holiday_id,decision) VALUES ('M1','H','exclude')")
        self.include('A')
        self.include('U')
        result = sessions.build_sessions_from_authoring_modules([self.schedule()],
            {'C':[{'id':'public-H','startDate':'2030-02-01'}]},
            session_links={'M1':[{'date':'2030-02-01','componentId':'saved'}]})
        self.assertEqual(result[0]['skippedHolidays'], [])

    def test_projection_omitted_policy_preserves_saved_configuration(self):
        query("UPDATE curriculum.modules SET calendar_country_code='SA',observe_public_holidays=false,weekend_days_mode='override',weekend_days='{}' WHERE module_catalogue_id='M1'")
        source = self.schedule()
        projected = module_schedule_view(source)
        self.assertNotIn('calendar_policy', projected)
        self.assertEqual(effective_module_calendar(projected)['effectivePolicy']['country'], 'SA')
        self.assertFalse(effective_module_calendar(projected)['effectivePolicy']['observePublicHolidays'])
        self.assertEqual(effective_module_calendar(projected)['effectivePolicy']['weekendDays'], [])
        self.assertEqual(source, self.schedule())

    def test_projection_explicit_null_still_requests_inheritance(self):
        query("UPDATE curriculum.modules SET calendar_country_code='SA',observe_public_holidays=false WHERE module_catalogue_id='M1'")
        projected = module_schedule_view({**self.schedule(), 'calendarPolicy':None})
        self.assertIn('calendar_policy', projected)
        self.assertIsNone(projected['calendar_policy'])
        self.assertEqual(effective_module_calendar(projected)['effectivePolicy']['country'], 'GB')

    def test_projection_keeps_normalized_false_empty_and_free_course_identity(self):
        source = {**self.schedule(), 'calendar_country_code':'SA','observe_public_holidays':False,
                  'weekend_days_mode':'override','weekend_days':[], 'source_type':'free_course'}
        projected = module_schedule_view(source)
        for key in ('calendar_country_code','observe_public_holidays','weekend_days_mode','weekend_days','source_type'):
            self.assertEqual(projected[key], source[key])

    def test_valid_module_never_reads_missing_or_expired_parent_snapshot(self):
        for age in (None, 35):
            query('DELETE FROM curriculum.country_holiday_calendars')
            if age is not None:
                self.snapshot('SA', age=age)
            query("UPDATE curriculum.cohorts SET calendar_country_code='SA'")
            query("UPDATE curriculum.modules SET calendar_country_code='GB' WHERE module_catalogue_id='M1'")
            with patch.object(plans, 'module_cohort_selected_holidays', side_effect=AssertionError('Irrelevant parent read')):
                for prepare in (False, True):
                    row = hydrate_module_calendars([self.schedule()])[0] if prepare else self.schedule()
                    self.assertTrue(plans.module_session_plan_for_count(row, 4)['sessions'])
                    self.assertTrue(plans.module_session_plan_for_weeks(row, 4)['sessions'])

    def test_required_inherited_snapshot_unavailable_is_not_empty(self):
        query("UPDATE curriculum.cohorts SET calendar_country_code='SA'")
        with self.assertRaises(CalendarUnavailable):
            plans.module_session_plan_for_count(self.schedule(), 4)
        self.snapshot('SA', age=35)
        with self.assertRaises(CalendarUnavailable):
            plans.module_session_plan_for_weeks(self.schedule(), 4)

    def test_resolved_calendar_ignores_irrelevant_parent_error_marker(self):
        row = hydrate_module_calendars([self.schedule()])[0]
        plan = plans.module_session_plan_for_count(row, 4, holidays=[{'_calendarError':'Expired parent'}])
        self.assertEqual(len(plan['sessions']), 4)
        self.assertEqual(plan['skippedHolidays'], [])

    def test_snapshot_does_not_select_irrelevant_parent_calendar(self):
        from curriculum_api.catalogue.application.session_calendar import calendar_snapshot_from_rows
        row = hydrate_module_calendars([self.schedule()])[0]
        result = calendar_snapshot_from_rows([row], [{'id':'C','calendarError':'Expired parent'}], [], [],
            select_holidays=Mock(side_effect=AssertionError('Unnecessary parent read')),
            read_links=Mock(return_value={}), build_authored_sessions=Mock(return_value=[]))
        self.assertEqual(result, {'sessions':[], 'undatedSessionCount':0})

    def test_calendar_and_grid_modes_keep_their_existing_different_dates(self):
        self.include()
        row = hydrate_module_calendars([self.schedule()])[0]
        grid = plans.module_session_plan_for_count(row, 4)
        study = plans.module_session_plan_for_weeks({**row,'week_boundary_mode':'calendar','week_starts_on':'Monday'}, 4)
        self.assertEqual([item['date'] for item in grid['sessions']], ['2030-02-01','2030-02-08','2030-02-15','2030-02-22'])
        self.assertEqual(study['slots'][0]['type'], 'reading-week')
        self.assertNotIn('2030-02-01', [item['date'] for item in study['sessions']])

    def test_tutor_context_uses_module_decisions_and_does_not_mutate_inputs(self):
        self.include()
        source = [self.schedule(week_boundary_mode='calendar',week_starts_on='Monday'),
                  self.schedule('M2',week_boundary_mode='calendar',week_starts_on='Monday')]
        before = copy.deepcopy(source)
        with patch.object(tutors, 'safe_group_delivery_rows', return_value={}):
            context = tutors.tutor_conflict_context(source)
        left, right = context['stored']
        self.assertEqual(len(left['holidayCalendar']['effectiveHolidays']), 1)
        self.assertEqual(right['holidayCalendar']['effectiveHolidays'], [])
        self.assertNotEqual(left['_session_dates'][1], right['_session_dates'][1])
        self.assertEqual(source, before)

    def test_tutor_batch_query_counts_1_10_100(self):
        for number in range(13, 101):
            query("INSERT INTO curriculum.modules(module_catalogue_id,cohort_id,start_date,end_date,weekend_days_mode,weekend_days) VALUES (%s,'C','2030-02-01','2030-02-28','inherit','{}') ON CONFLICT DO NOTHING", [f'M{number}'])
        query("UPDATE curriculum.modules SET calendar_country_code='US'")
        self.snapshot('US')
        measurements = []
        for count in (1, 10, 100):
            rows = [self.schedule(f'M{n}') for n in range(1, count + 1)]
            with patch.object(tutors, 'safe_group_delivery_rows', return_value={}), CaptureQueriesContext(connection) as captured:
                context = tutors.tutor_conflict_context(rows)
            sql = [entry['sql'] for entry in captured]
            snapshots = self.snapshot_queries(captured)
            self.assertEqual(len(context['stored']), count)
            self.assertEqual(len(snapshots), 1)
            self.assertEqual(sum('FROM curriculum.module_calendar_holidays' in q for q in sql), 1)
            calendar_sql = [q for q in sql if any(table in q.lower() for table in (
                'from curriculum.calendar_countries', 'from curriculum.cohorts', 'from curriculum.modules',
                'from curriculum.module_calendar_holidays', 'from curriculum.cohort_calendar_holidays',
                'from curriculum.calendar_holidays'))]
            self.assertEqual(len(calendar_sql), 6)
            self.assertEqual(sum('FROM curriculum.calendar_countries' in q for q in sql), 1)
            self.assertLessEqual(len(sql), 7)  # One additional cold table-existence probe, not calendar data.
            self.assertTrue(all(q.lstrip().upper().startswith(('SELECT', 'WITH')) for q in sql))
            measurements.append({'modules':count,'operation_queries_with_group_rows_supplied':len(sql),
                                 'calendar_queries':len(calendar_sql),'snapshot_queries':len(snapshots)})
        print('BATCH_3D1_QUERY_COUNTS '+json.dumps(measurements))
