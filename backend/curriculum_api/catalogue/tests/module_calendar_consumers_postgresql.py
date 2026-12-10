"""Synthetic stored decisions through actual preview, date and Teams boundaries."""
import json
from datetime import date
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.db import connection, transaction
from django.test import RequestFactory
from django.test.utils import CaptureQueriesContext

from curriculum_api.catalogue.tests.module_calendar_postgresql import ModuleCalendarPostgreSQL, query
from curriculum_api.catalogue.infrastructure.module_calendar import preview_module_calendar, hydrate_module_calendars
from curriculum_api.catalogue.infrastructure.delivery_calendar_runtime import date_non_delivery_reason, module_holidays
from curriculum_api.catalogue.infrastructure.session_plan_composition import module_delivery_session_plan


class ModuleCalendarConsumers(ModuleCalendarPostgreSQL):
    def test_draft_decisions_preview_and_date_validation_match_without_writes(self):
        before = query('SELECT * FROM curriculum.module_calendar_holidays')
        with CaptureQueriesContext(connection) as captured:
            calendar = preview_module_calendar('M1', {'holidayDecisionScope':['H'],
                'holidayDecisions':[{'calendarHolidayId':'H','decision':'include'}]})
            module = {'module_catalogue_id':'M1','holidayCalendar':calendar}
            self.assertTrue(date_non_delivery_reason('2030-02-01', module))
            self.assertEqual(module_holidays(module, []), calendar['effectiveHolidays'])
        self.assertTrue(all(item['sql'].lstrip().upper().startswith('SELECT') for item in captured))
        self.assertEqual(query('SELECT * FROM curriculum.module_calendar_holidays'), before)
        self.assertEqual(preview_module_calendar('M2', {})['effectiveHolidays'], [])

    def test_preview_custom_settings_keep_exclusions_and_official_veto(self):
        custom = {'calendarPolicy': {'country':'GB','observePublicHolidays':True,'weekendDays':['Friday']}}
        self.assertEqual(preview_module_calendar('M1', custom)['effectiveHolidays'], [])
        query("INSERT INTO curriculum.module_calendar_holidays(module_catalogue_id,calendar_holiday_id,decision) VALUES ('M1','H','include')")
        custom['calendarPolicy']['observePublicHolidays'] = False
        self.assertEqual(preview_module_calendar('M1', custom)['effectiveHolidays'], [])

    def test_http_preview_ignores_forged_calendar_and_keeps_private_preview(self):
        from curriculum_api.catalogue.api.calendar_composition import curriculum_preview_module_session_plan
        draft = {'moduleCatalogueId':'M1','startDate':'2030-02-01','numberOfSessions':2,'weekDays':'Friday',
            'holidayCalendar':{'effectiveHolidays':[]},'holidayDecisionScope':['H'],
            'holidayDecisions':[{'calendarHolidayId':'H','decision':'include'}],
            'calendarPolicy':{'country':'GB','observePublicHolidays':True,'weekendDays':['Saturday','Sunday'],
                'manualHolidays':[{'id':'manual:draft','label':'Draft closure','startDate':'2030-02-08','endDate':'2030-02-08'}]}}
        req = RequestFactory().post('/preview/',data=json.dumps(draft),content_type='application/json')
        with CaptureQueriesContext(connection) as captured:
            response = curriculum_preview_module_session_plan(req)
        self.assertEqual(response.status_code,200,response.content)
        result=json.loads(response.content)
        self.assertEqual(result['holidayCalendar']['effectiveHolidays'][0]['calendarHolidayId'],'H')
        self.assertEqual([s['date'] for s in result['sessions']], ['2030-02-01','2030-02-08'])
        self.assertEqual([s['cause'] for s in result['slots']], ['holiday','holiday'])
        self.assertTrue(all(q['sql'].lstrip().upper().startswith('SELECT') for q in captured))
        self.assertEqual(query('SELECT * FROM curriculum.module_calendar_holidays'),[])

    def test_calendar_week_preview_keeps_manual_and_session_closures(self):
        calendar=preview_module_calendar('M1',{})
        closure={'id':'manual:draft','label':'Draft closure','startDate':'2030-02-08','endDate':'2030-02-08','source':'authored'}
        module={'module_catalogue_id':'M1','holidayCalendar':calendar,'session_week_day':'Friday',
            'calendarPolicy':{**calendar['effectivePolicy'],'manualHolidays':[closure]},
            'sessionHolidays':[{**closure,'id':'manual:session','startDate':'2030-02-15','endDate':'2030-02-15'}]}
        plan=module_delivery_session_plan(module,3,date(2030,2,1))
        self.assertEqual([s['date'] for s in plan['sessions']], ['2030-02-01','2030-02-08','2030-02-15'])
        self.assertEqual([s['cause'] for s in plan['slots']], ['', 'holiday', 'holiday'])

    def test_batched_hydration_does_not_repeat_queries_for_prepared_rows(self):
        with CaptureQueriesContext(connection) as captured:
            rows=hydrate_module_calendars([{'module_catalogue_id':'M1'},{'module_catalogue_id':'M2'}])
        self.assertEqual(len(captured),6)
        with CaptureQueriesContext(connection) as captured:
            repeated=hydrate_module_calendars(rows)
        self.assertEqual(len(captured),0)
        self.assertEqual(rows,repeated)

    def test_actual_teams_date_validation_obeys_module_exclude_without_provider(self):
        from curriculum_api.meetings.infrastructure import calendar_verification as boundary
        query('DELETE FROM curriculum.cohort_calendar_holidays')
        query("INSERT INTO curriculum.module_calendar_holidays(module_catalogue_id,calendar_holiday_id,decision) VALUES ('M1','H','exclude')")
        row=self.modules()[0]
        with patch.object(boundary,'authoring_module_exists',return_value=row), \
             patch.object(boundary,'get_holiday_rows_safe',return_value=[]), \
             patch.object(boundary,'module_cohort_selected_holidays',return_value=[]):
            self.assertEqual(boundary.teams_non_delivery_reason(['2030-02-01T10:00:00Z'],module_catalogue_id='M1'),'')
            query("UPDATE curriculum.module_calendar_holidays SET decision='include'")
            self.assertTrue(boundary.teams_non_delivery_reason(['2030-02-01T10:00:00Z'],module_catalogue_id='M1'))

    def test_authoring_composition_defers_only_opted_in_invalidation(self):
        from curriculum_api.catalogue.api import authoring_composition as boundary
        from curriculum_api.catalogue.application import module_authoring
        invalidate=Mock()
        def writer(*args,**kwargs):
            kwargs['invalidate_curriculum_cache']()
            return {'synthetic':True}
        with patch.object(boundary,'invalidate_curriculum_cache',invalidate), \
             patch.object(module_authoring,'save_module_authoring_structure',side_effect=writer):
            with transaction.atomic():
                boundary.save_module_authoring_structure('M1',{},defer_invalidation=True)
                invalidate.assert_not_called()
            invalidate.assert_called_once_with()
            invalidate.reset_mock()
            with self.assertRaises(ValueError),transaction.atomic():
                boundary.save_module_authoring_structure('M1',{},defer_invalidation=True)
                raise ValueError('Synthetic rollback')
            invalidate.assert_not_called()
            boundary.save_module_authoring_structure('M1',{})
            invalidate.assert_called_once_with()

    def test_actual_owner_guard_refuses_another_editor_and_nonstaff(self):
        from curriculum_api.catalogue.api import module_collaboration as owner
        from login import sessions
        request=RequestFactory().patch('/module/')
        store=Mock()
        store.read.return_value={'members':{'editor':{'account':'other'}},'leases':{}}
        with patch.object(owner,'enabled',return_value=True),patch.object(owner,'get_store',return_value=store), \
             patch.object(sessions,'authenticate_request',return_value=SimpleNamespace(role='staff',pk=7)):
            response=owner.check_structure_save(request,'M1',{}, {'holidayDecisions':[{'calendarHolidayId':'H','decision':'include'}]}, {'collaboration':{'editorId':'editor'}})
            self.assertEqual(response.status_code,403)
        with patch.object(owner,'enabled',return_value=True), \
             patch.object(sessions,'authenticate_request',return_value=SimpleNamespace(role='learner',pk=7)):
            self.assertEqual(owner.check_structure_save(request,'M1',{}, {}, {}).status_code,403)
