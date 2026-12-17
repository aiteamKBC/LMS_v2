"""Actual learner calendar readers over disposable synthetic PostgreSQL only."""
import copy
import json
import ast
from pathlib import Path
from datetime import date
from types import SimpleNamespace
from unittest.mock import patch, Mock

from django.db import connection, connections, transaction
from django.core.cache import cache
from django.http import JsonResponse
from django.test import RequestFactory
from django.test.utils import CaptureQueriesContext

from curriculum_api.catalogue.tests.module_calendar_postgresql import ModuleCalendarPostgreSQL, query
from curriculum_api.delivery_calendar import CalendarUnavailable, module_session_plan_for_count
from learner_api.weekly_calendar import prepare_weekly_calendars
from learner_api import response_cache
from coach_api.tests_support.views_source import coach_views_source


class LearnerCalendarIntegration3D2(ModuleCalendarPostgreSQL):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        for column in ('source_type text', 'week_boundary_mode text', 'week_starts_on text',
                       'weeks_number integer', 'schedule_mode text', 'weekly_schedule jsonb',
                       'session_holidays jsonb', 'session_overrides jsonb', 'sessions_number integer',
                       'session_week_day text', 'session_start_time text', 'session_end_time text',
                       'title text', 'group_id text', 'deleted_at timestamp', 'is_programme_deleted boolean',
                       'library_state text', 'status text'):
            query('ALTER TABLE curriculum.modules ADD COLUMN ' + column)
        query('CREATE TABLE curriculum.groups(group_id text PRIMARY KEY, session_week_day text,session_start_time text,session_end_time text)')
        query('''CREATE TABLE curriculum.weeks(id text PRIMARY KEY,module_catalogue_id text,title text,
              learning_outcomes jsonb,display_order integer,week_number integer,deleted_at timestamp,
              is_programme_deleted boolean,library_state text,status text)''')
        query('CREATE TABLE curriculum.cache_epoch(id integer PRIMARY KEY,epoch bigint NOT NULL)')
        query('INSERT INTO curriculum.cache_epoch VALUES (1,0)')

    def setUp(self):
        super().setUp()
        cache.clear()
        query("UPDATE curriculum.cohorts SET calendar_country_code='GB'")
        query("UPDATE curriculum.modules SET calendar_country_code=NULL,observe_public_holidays=NULL,weekend_days_mode='inherit',weekend_days='{}',start_date='2030-02-01',end_date='2030-02-28',sessions_number=4,weeks_number=4,session_week_day='Friday',title='Synthetic',week_boundary_mode=NULL,status='active'")
        query('DELETE FROM curriculum.weeks')
        query('UPDATE curriculum.cache_epoch SET epoch=0')

    def schedule(self, mid='M1', **changes):
        return dict(id=mid, title='Synthetic', start_date=date(2030,2,1), end_date=date(2030,2,24), sessions_number=4,
                    weeks_number=4, cohort_id='C', session_week_day='Friday', **changes)

    def include(self, mid='M1', identity='H'):
        query('INSERT INTO curriculum.module_calendar_holidays(module_catalogue_id,calendar_holiday_id,decision) VALUES (%s,%s,\'include\')', [mid,identity])

    def attach(self, rows):
        from learner_api.training_plan_dashboard import attach_curriculum_slots
        output = {row['id']:{} for row in rows}
        attach_curriculum_slots(rows, output, {row['id']:4 for row in rows}, strict=True)
        return output

    def test_training_identity_decisions_and_sibling_isolation(self):
        self.include()
        output = self.attach([self.schedule(), self.schedule('M2')])
        self.assertTrue(output['M1']['curriculumSlots'][0]['holidays'])
        self.assertFalse(output['M2']['curriculumSlots'][0]['holidays'])

    def test_normalized_null_false_empty_and_missing_remain_distinct(self):
        query("UPDATE curriculum.modules SET calendar_country_code='SA',observe_public_holidays=false,weekend_days_mode='override',weekend_days='{}' WHERE module_catalogue_id='M1'")
        projected = prepare_weekly_calendars([self.schedule()])[0]
        self.assertEqual(projected['module_catalogue_id'], 'M1')
        policy = projected['holidayCalendar']['effectivePolicy']
        self.assertEqual((policy['country'],policy['observePublicHolidays'],policy['weekendDays']), ('SA',False,[]))
        inherited = prepare_weekly_calendars([self.schedule(calendar_country_code=None,observe_public_holidays=None,weekend_days_mode='inherit')])[0]
        self.assertEqual(inherited['holidayCalendar']['effectivePolicy']['country'], 'GB')
        self.assertTrue(inherited['holidayCalendar']['effectivePolicy']['observePublicHolidays'])

    def test_archived_foreign_and_identity_collision_are_not_effective(self):
        self.include(identity='A'); self.include(identity='U')
        query("INSERT INTO curriculum.calendar_holidays(id,source_record_id,source_kind,country_code,is_archived,label,start_date,end_date) VALUES ('COLLISION','public-H','local','GB',false,'Other','2030-02-02','2030-02-02')")
        self.addCleanup(lambda: query("DELETE FROM curriculum.calendar_holidays WHERE id='COLLISION'"))
        prepared = prepare_weekly_calendars([self.schedule()])[0]
        # The local source with a colliding public ID remains independent of
        # the canonical official H exclusion. Archived/foreign rows are inert.
        self.assertEqual([h['calendarHolidayId'] for h in prepared['holidayCalendar']['effectiveHolidays']], ['COLLISION'])
        self.assertEqual(len(prepared['holidayCalendar']['decisions']), 2)

    def test_empty_module_calendar_does_not_load_unavailable_parent_snapshot(self):
        query("UPDATE curriculum.cohorts SET calendar_country_code='US'")
        with CaptureQueriesContext(connection) as captured:
            output = self.attach([self.schedule(calendar_country_code='GB',observe_public_holidays=False)])
        self.assertTrue(output['M1']['curriculumSlots'])
        self.assertFalse(self.snapshot_queries(captured))

    def test_missing_and_expired_snapshots_raise_not_empty_schedule(self):
        query("UPDATE curriculum.cohorts SET calendar_country_code='US'")
        for age in (None,35):
            if age is not None:
                self.snapshot(age=age)
            with self.assertRaises(CalendarUnavailable):
                self.attach([self.schedule()])

    def test_last_known_good_snapshot_is_used_after_failed_attempt(self):
        query("UPDATE curriculum.cohorts SET calendar_country_code='US'")
        self.snapshot()
        query("UPDATE curriculum.country_holiday_calendars SET last_error='Synthetic failed attempt'")
        self.assertTrue(self.attach([self.schedule()])['M1']['curriculumSlots'][0]['holidays'])

    def test_batched_context_1_10_100_has_constant_queries(self):
        for number in range(13,101):
            query("INSERT INTO curriculum.modules(module_catalogue_id,cohort_id,start_date,end_date,calendar_country_code,observe_public_holidays,weekend_days_mode,weekend_days) VALUES (%s,'C','2030-02-01','2030-02-28',NULL,NULL,'inherit','{}')", [f'M{number}'])
        self.addCleanup(lambda: query("DELETE FROM curriculum.modules WHERE substring(module_catalogue_id from 2)::integer>12"))
        query("UPDATE curriculum.cohorts SET calendar_country_code='US'")
        self.snapshot()
        counts=[]
        coach_counts=[]
        # Metadata probes are warmed independently of each measured operation.
        prepare_weekly_calendars([self.schedule()])
        for count in (1,10,100):
            with CaptureQueriesContext(connection) as captured:
                result = self.attach([self.schedule(f'M{i}') for i in range(1,count+1)])
            self.assertEqual(len(result), count)
            self.assertEqual(len(self.snapshot_queries(captured)), 1)
            self.assertTrue(all(q['sql'].lstrip().upper().startswith(('SELECT','WITH')) for q in captured))
            self.assertFalse(any('england_holidays' in q['sql'] or 'authored_holidays' in q['sql'] for q in captured))
            counts.append(len(captured))
            collect,env=self.coach_collect(module_ids=[f'M{i}' for i in range(1,count+1)])
            with CaptureQueriesContext(connection) as captured:
                coach_result=collect('synthetic@example.test','Coach',include_past=True)
            self.assertEqual(len(coach_result),count*4)
            self.assertEqual(len(self.snapshot_queries(captured)),1)
            self.assertEqual(env['authoring_fetch_all'].call_count,4)
            coach_counts.append(len(captured))
        self.assertEqual(counts, [6, 6, 6])
        self.assertEqual(coach_counts,[coach_counts[0]]*3)
        print('3D2 learner calendar total read queries for 1/10/100:', counts)
        print('3D2 coach calendar SQL reads for 1/10/100 (four mocked business fetches excluded):',coach_counts)

    def test_calendar_and_grid_modes_use_existing_owned_plans(self):
        self.include()
        for mode in (None,'calendar'):
            row = self.schedule(week_boundary_mode=mode,week_starts_on='Monday')
            prepared = prepare_weekly_calendars([row])[0]
            from curriculum_api.delivery_calendar import module_session_plan_for_weeks
            expected = (module_session_plan_for_weeks if mode=='calendar' else module_session_plan_for_count)(prepared,4)
            self.assertEqual(self.attach([row])['M1']['curriculumSlots'],expected['slots'])

    def test_calendar_reading_week_keeps_authored_week_identity(self):
        from learner_api.training_plan_dashboard import attach_curriculum_slots
        self.include()
        row=self.schedule(week_boundary_mode='calendar',week_starts_on='Monday')
        output={'M1':{}}
        authored={('M1',i):dict(id=f'W{i}',title=f'Week {i}',learningOutcomes=[f'Outcome {i}']) for i in range(1,5)}
        attach_curriculum_slots([row],output,{'M1':4},authored,strict=True)
        slots=output['M1']['curriculumSlots']
        self.assertEqual(slots[0]['type'],'reading-week')
        self.assertEqual(slots[0]['weekId'],'W1')
        self.assertEqual(slots[1]['weekId'],'W2')

    def metadata(self, settings=None):
        return {'schedule_modules':{'M1':{**self.schedule(),'module_catalogue_id':'M1'}},
                'weeks':[('W1','M1','Week 1',1,1)],
                'schedule_components':[('L1','M1','W1','Lecture','live_session',settings or {}),
                                       ('R1','M1','W1','Reading','reading',{})]}

    def test_builder_preserves_explicit_activity_date_and_input(self):
        from learner_api.builder_activity_dates import read_builder_activity_dates
        metadata=self.metadata({'sessionDate':'2029-11-12','dueTiming':'before'})
        original=copy.deepcopy(metadata)
        output=read_builder_activity_dates(Mock(),['M1'],resolved_metadata=metadata)
        self.assertEqual(output['L1']['date'],'2029-11-12')
        self.assertEqual(output['L1']['due_timing'],'before')
        self.assertEqual(metadata,original)

    def test_builder_preserves_booked_timestamp_and_meeting_identity(self):
        from learner_api.builder_activity_dates import read_builder_activity_dates
        settings={'teamsStartDateTimeUtc':'2029-11-12T15:00:00Z','teamsLiveSessionId':'synthetic-series','teamsSessionNumber':1}
        metadata=self.metadata(settings)
        output=read_builder_activity_dates(Mock(),['M1'],resolved_metadata=metadata)
        self.assertEqual(output['L1']['date'],'2029-11-12')
        self.assertEqual(metadata['schedule_components'][0][-1],settings)

    def test_builder_unavailable_retains_stored_date_but_rejects_derived_date(self):
        from learner_api.builder_activity_dates import read_builder_activity_dates
        query("UPDATE curriculum.cohorts SET calendar_country_code='US'")
        metadata=self.metadata({'sessionDate':'2029-11-12'})
        with self.assertRaises(CalendarUnavailable):
            read_builder_activity_dates(Mock(),['M1'],resolved_metadata=metadata)
        metadata['schedule_components']=metadata['schedule_components'][:1]
        original=copy.deepcopy(metadata)
        output=read_builder_activity_dates(Mock(),['M1'],resolved_metadata=metadata)
        self.assertEqual(output['L1']['date'],'2029-11-12')
        self.assertEqual(metadata,original)

    def test_personal_schedule_uses_module_decision_not_parent_snapshot(self):
        from learner_api.personal_learning_reads import learning_schedule
        query("UPDATE curriculum.cohorts SET calendar_country_code='US'")
        query("UPDATE curriculum.modules SET calendar_country_code='GB',observe_public_holidays=false WHERE module_catalogue_id='M1'")
        result=learning_schedule({'module_id':'M1'})
        self.assertEqual(result['modules'][0]['id'],'M1')
        self.assertTrue(result['modules'][0]['curriculumSlots'])

    def test_weekly_reader_uses_actual_module_calendars_with_existing_order(self):
        from coach_api.weekly_learning import read_weekly_learning
        self.include()
        modules=[self.schedule(),self.schedule('M2')]
        authored=[{'id':f'{mid}-W{i}','module_catalogue_id':mid,'week_number':i,
                   'title':f'Week {i}','holiday_note_enabled':False} for mid in ('M1','M2') for i in (1,2)]
        source=SimpleNamespace(pk=101,email='synthetic@example.test',_canonical_profile={'id':248})
        profile=Mock()
        profile.progress_entries.filter.return_value.filter.return_value.values.return_value=[]
        context=SimpleNamespace(source=source,profile=profile)
        for selected in ('M1','M2'):
            with patch('coach_api.weekly_learning.connections'), \
                 patch('coach_api.weekly_learning.read_weekly_live_evidence',return_value=([],[])), \
                 patch('learner_api.learning_plan._effective_plan_ids',return_value=['M1','M2']), \
                 patch('learner_api.canonical_learning.curriculum_module_ids_for',return_value=[]), \
                 patch('learner_api.canonical_learning.weekly_hour_records',return_value=[]), \
                 patch('learner_api.training_plan_dashboard.rows',side_effect=[modules,authored,[],[],[]]):
                result=read_weekly_learning(context,module_id=selected)
            self.assertEqual({week['moduleId'] for week in result['weeks']},{'M1','M2'})
            actual=next(w for w in result['weeks'] if w['id']==result['selectedWeek']['weekId'])
            self.assertEqual(actual['moduleId'],selected)

    def coach_collect(self, *, allowed=True, module_ids=('M1',), occurrences=(), row_changes=None):
        # Compile the complete original function AST: no copied policy. Its
        # I/O and access dependencies are explicit doubles; calendar calls are real.
        path=Path(__file__).resolve().parents[1]/'coach_api/views.py'
        tree=ast.parse(coach_views_source())  # views.py is a facade over its moved modules
        names={'collect_live_session_events','build_live_session_calendar_event'}
        selected=[n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name in names]
        self.assertEqual({n.name for n in selected},names)
        from datetime import datetime,timezone,time
        from django.utils import timezone as django_timezone
        rows=[{**self.schedule(mid),'module_name':mid,'_meta':{'module_catalogue_id':mid,'cohort_id':'C'},**(row_changes or {})} for mid in module_ids]
        weeks=[{'id':f'{mid}-W{i}','module_catalogue_id':mid,'week_number':i,'title':f'Week {i}'} for mid in module_ids for i in range(1,5)]
        tables={'weeks':weeks,'components':[], 'series':[{'id':'S1','module_catalogue_id':'M1','timezone':'Europe/London'}] if occurrences else [], 'occurrences':list(occurrences)}
        fetch=Mock(side_effect=lambda table,*a,**kw:copy.deepcopy(tables[table]))
        env=dict(date=date,datetime=datetime,datetime_timezone=timezone,timezone=django_timezone,
            TIMETABLE_DEFAULT_DURATION_MINUTES=60,clean_text=lambda v:str(v or '').strip(),
            parse_int=lambda v,default=0:int(v or default),parse_date=lambda v:date.fromisoformat(str(v)),
            parse_time_value=lambda v:time.fromisoformat(v) if v else None,schedule_time_parts=lambda _:('', ''),
            coach_has_live_session_access=Mock(return_value=allowed),fetch_official_assigned_groups=Mock(return_value=[{'id':'G'}]),
            get_program_config_rows=lambda:[],program_config_by_id=lambda rows:{},
            active_week_rows=lambda rows:rows,active_component_rows=lambda rows:rows,authoring_fetch_all=fetch,
            AUTHORING_WEEKS_TABLE='weeks',AUTHORING_COMPONENTS_TABLE='components',LIVE_SESSIONS_TABLE='series',LIVE_SESSION_OCCURRENCES_TABLE='occurrences',
            authoring_modules_as_training_rows=lambda **kw:copy.deepcopy(rows),is_operational_training_row=lambda row:True,
            programme_identity=lambda row,configs:{'name':'Programme','sourceId':'P'},
            actual_cohort_identity=lambda row,p:{'id':'C','name':'Cohort'},actual_group_identity=lambda row,c:{'id':'G','name':'Group'},
            live_session_matches_assigned_group=lambda **kw:True,live_session_matches_curriculum_scope=lambda **kw:True,
            delivery_days_per_week=lambda row:1)
        exec(compile(ast.Module(body=selected,type_ignores=[]),str(path),'exec'),env)
        return env['collect_live_session_events'],env

    def test_coach_fallback_invokes_owned_module_plan_and_retains_order(self):
        collect,env=self.coach_collect(module_ids=('M2','M1'))
        self.include()
        with patch('curriculum_api.delivery_calendar.module_session_plan_for_count',wraps=module_session_plan_for_count) as planner:
            result=collect('synthetic@example.test','Coach',include_past=True)
        self.assertEqual([call.args[0]['module_catalogue_id'] for call in planner.call_args_list],['M2','M1'])
        self.assertFalse(planner.call_args_list[0].args[0]['holidayCalendar']['effectiveHolidays'])
        self.assertTrue(planner.call_args_list[1].args[0]['holidayCalendar']['effectiveHolidays'])
        self.assertEqual([r['module'] for r in result],['M2']*4+['M1']*4)

    def test_coach_booked_and_historical_occurrence_date_link_identity_unchanged(self):
        from datetime import datetime,timezone
        occurrence=dict(id='O1',live_session_id='S1',session_number=1,scheduled_start=datetime(2020,1,1,9,tzinfo=timezone.utc),
                        scheduled_end=datetime(2020,1,1,10,tzinfo=timezone.utc),join_url='https://synthetic.invalid/join',status='completed')
        collect,_=self.coach_collect(occurrences=[occurrence])
        result=collect('synthetic@example.test','Coach',include_past=True)
        saved=next(r for r in result if r['occurrenceId']=='O1')
        self.assertEqual((saved['date'],saved['meetingLink'],saved['status']),('2020-01-01',occurrence['join_url'],'completed'))
        self.assertEqual(saved['startsAt'],occurrence['scheduled_start'].isoformat())
        self.assertNotIn('O1',[r['occurrenceId'] for r in collect('synthetic@example.test','Coach')])

    def test_coach_permission_denial_does_not_read_calendar_or_business_rows(self):
        collect,env=self.coach_collect(allowed=False)
        with CaptureQueriesContext(connection) as captured:
            self.assertEqual(collect('synthetic@example.test','Coach'),[])
        env['authoring_fetch_all'].assert_not_called()
        self.assertEqual(len(captured),0)

    def test_coach_saved_final_occurrence_survives_removed_derived_slot(self):
        from datetime import datetime,timezone
        self.include()
        occurrence=dict(id='O4',live_session_id='S1',session_number=4,
            scheduled_start=datetime(2020,1,1,9,tzinfo=timezone.utc),
            scheduled_end=datetime(2020,1,1,10,tzinfo=timezone.utc),join_url='https://synthetic.invalid/last',status='completed')
        collect,_=self.coach_collect(occurrences=[occurrence],row_changes={'week_boundary_mode':'calendar','week_starts_on':'Monday'})
        result=collect('synthetic@example.test','Coach',include_past=True)
        saved=next(row for row in result if row['occurrenceId']=='O4')
        self.assertEqual(saved['date'],'2020-01-01')
        self.assertEqual(saved['meetingLink'],occurrence['join_url'])
        self.assertEqual(saved['startsAt'],occurrence['scheduled_start'].isoformat())
        self.assertEqual(saved['status'],'completed')

    def compile_handler(self,path,name,env):
        # Execute the entire production body. Decorators are omitted only to
        # isolate error mapping; authentication remains covered by its tests.
        path=Path(__file__).resolve().parents[1]/path
        source=coach_views_source() if path==Path(__file__).resolve().parents[1]/'coach_api/views.py' else path.read_text(encoding='utf-8-sig')
        node=next(n for n in ast.parse(source).body if isinstance(n,ast.FunctionDef) and n.name==name)
        node.decorator_list=[]
        exec(compile(ast.Module(body=[node],type_ignores=[]),str(path),'exec'),env)
        return env[name]

    def test_personal_endpoint_maps_only_calendar_unavailable_to_503(self):
        import functools
        from django.db import DatabaseError
        env=dict(functools=functools,csrf_exempt=lambda fn:fn,JsonResponse=JsonResponse,
            DatabaseError=DatabaseError,DeclaredCompletionError=type('DeclaredCompletionError',(ValueError,),{}),
            authenticate_request=Mock(return_value=SimpleNamespace(role='admin')))
        endpoint=self.compile_handler('learner_api/personal_learning.py','endpoint',env)
        request=RequestFactory().get('/synthetic/')
        for exception,status in ((CalendarUnavailable('Calendar unavailable'),503),(ValueError('Bad value'),400)):
            response=endpoint(Mock(side_effect=exception))(request)
            self.assertEqual(response.status_code,status)
            self.assertEqual(json.loads(response.content),{'error':str(exception)})
            self.assertEqual(response['Cache-Control'],'no-store')

    def test_training_dashboard_calendar_unavailable_uses_existing_503_shape(self):
        from contextlib import nullcontext
        from old_otjh.service import ServiceError
        source=SimpleNamespace()
        model=SimpleNamespace(DoesNotExist=type('DoesNotExist',(Exception,),{}))
        measurement=SimpleNamespace(stage=lambda _:nullcontext())
        env=dict(__name__='learner_api.training_plan_dashboard',__package__='learner_api',
            SOURCE_MODELS={'commercial':model},JsonResponse=JsonResponse,ServiceError=ServiceError,
            measure_projection=lambda *a,**kw:nullcontext(measurement),canonical_learning=Mock(),
            install_canonical_training_plan=Mock(),read_dashboard=Mock(side_effect=CalendarUnavailable('Required calendar unavailable')))
        env['canonical_learning'].require_profile.return_value={'id':248}
        handler=self.compile_handler('learner_api/training_plan_dashboard.py','training_plan_dashboard',env)
        with patch('learner_api.case_file_sources.source_for_case_file',return_value=source):
            response=handler(RequestFactory().get('/synthetic/'),'commercial',1)
        self.assertEqual(response.status_code,503)
        env['read_dashboard'].assert_called_once()
        self.assertEqual(json.loads(response.content),{'error':'Required calendar unavailable'})

    def test_coach_calendar_failure_reaches_existing_http_503(self):
        import sys
        from types import ModuleType
        collect,env=self.coach_collect()
        query("UPDATE curriculum.cohorts SET calendar_country_code='US'")
        env.update(fetch_owner_active_learner_profiles=lambda _:[],fetch_caseload_timetable_profiles=lambda _:[],
            build_learner_profile_map=lambda _: {},coach_staff_display_name=lambda _:'Coach',logger=Mock())
        generated=self.compile_handler('coach_api/views.py','collect_generated_timetable',env)
        with self.assertRaises(CalendarUnavailable):generated('synthetic@example.test')
        validator=Mock();validator.iso_date.return_value=None
        env.update(authenticated_coach_email=lambda _:'synthetic@example.test',ObjectValidator=lambda _:validator,
            ValidationError=type('ValidationError',(Exception,),{}),
            coach_error=lambda request,code,message,status:JsonResponse({'error':message,'code':code},status=status))
        handler=self.compile_handler('coach_api/views.py','coach_timetable',env)
        writer=ModuleType('learner_api.catchup_outcomes');writer.sync_catchup_outcomes=Mock()
        with patch.dict(sys.modules,{'learner_api.catchup_outcomes':writer}):
            response=handler(RequestFactory().get('/synthetic/'))
        self.assertEqual(response.status_code,503)
        self.assertEqual(json.loads(response.content)['code'],'database_unavailable')

    def cache_view(self,name='dashboard-weekly'):
        calls=[]
        @response_cache.cached_learner_read(name,default_ttl=60)
        def view(request,kind,pk):
            calls.append(pk)
            return JsonResponse({'value':len(calls)})
        request=RequestFactory().get('/learner_api/weekly/commercial/1/?module=M1')
        request.login_account=SimpleNamespace(pk=501,role='learner')
        return view,request,calls

    def test_cache_definition_change_under_same_id_invalidates_after_commit(self):
        view,request,calls=self.cache_view()
        view(request,kind='commercial',pk=1)
        self.assertEqual(view(request,kind='commercial',pk=1)['X-Learner-Cache'],'hit')
        with transaction.atomic():
            query("UPDATE curriculum.calendar_holidays SET start_date='2030-02-02' WHERE id='H'")
            query('UPDATE curriculum.cache_epoch SET epoch=epoch+1 WHERE id=1')
        view(request,kind='commercial',pk=1)
        self.assertEqual(len(calls),2)

    def test_cache_no_uncommitted_publication_and_rollback_reuses_committed_value(self):
        view,request,calls=self.cache_view()
        first=view(request,kind='commercial',pk=1).content
        try:
            with transaction.atomic():
                query('UPDATE curriculum.cache_epoch SET epoch=epoch+1 WHERE id=1')
                pending=view(request,kind='commercial',pk=1)
                self.assertNotIn('X-Learner-Cache',pending)
                raise ValueError('synthetic rollback')
        except ValueError:
            pass
        self.assertEqual(view(request,kind='commercial',pk=1).content,first)
        self.assertEqual(len(calls),2)

    def test_cache_enrolment_transaction_bypasses_cached_response(self):
        view,request,calls=self.cache_view()
        view(request,kind='commercial',pk=1)
        with transaction.atomic(using='enrolment'):
            self.assertNotIn('X-Learner-Cache',view(request,kind='commercial',pk=1))
        self.assertEqual(len(calls),2)

    def test_cache_isolates_learner_viewer_query_and_noncalendar_reads(self):
        view,request,calls=self.cache_view()
        view(request,kind='commercial',pk=1)
        view(request,kind='commercial',pk=2)
        request.login_account.pk=502
        view(request,kind='commercial',pk=1)
        request.GET=request.GET.copy();request.GET['module']='M2'
        request.META['QUERY_STRING']='module=M2'
        view(request,kind='commercial',pk=1)
        self.assertEqual(len(calls),4)
        other,request,other_calls=self.cache_view('metrics')
        other(request,kind='commercial',pk=1)
        query('UPDATE curriculum.cache_epoch SET epoch=epoch+1')
        self.assertEqual(other(request,kind='commercial',pk=1)['X-Learner-Cache'],'hit')
        self.assertEqual(len(other_calls),1)

    def test_cache_epoch_failure_disables_cache_without_fake_version(self):
        view,request,calls=self.cache_view()
        with patch('curriculum_api.catalogue.api.cache_generation.calendar_read_generation',side_effect=RuntimeError('unavailable')):
            for _ in range(2):
                self.assertNotIn('X-Learner-Cache',view(request,kind='commercial',pk=1))
        self.assertEqual(len(calls),2)

    def test_cache_epoch_changed_during_response_is_not_published(self):
        calls=[]
        @response_cache.cached_learner_read('dashboard-weekly',default_ttl=60)
        def view(request,kind,pk):
            calls.append(pk)
            if len(calls)==1:query('UPDATE curriculum.cache_epoch SET epoch=epoch+1')
            return JsonResponse({'value':len(calls)})
        _,request,_=self.cache_view()
        view(request,kind='commercial',pk=1)
        response=view(request,kind='commercial',pk=1)
        self.assertNotIn('X-Learner-Cache',response)
        self.assertEqual(len(calls),2)
        self.assertEqual(view(request,kind='commercial',pk=1)['X-Learner-Cache'],'hit')

    def test_narrow_generation_matches_existing_reader_and_compatibility_export(self):
        from curriculum_api.catalogue.api.cache_generation import calendar_read_generation
        from curriculum_api.catalogue.infrastructure.cache_composition import read_shared_curriculum_epoch_row
        from curriculum_api.delivery_calendar import calendar_read_generation as compatibility_read
        query('UPDATE curriculum.cache_epoch SET epoch=37 WHERE id=1')
        with CaptureQueriesContext(connection) as captured:
            self.assertEqual(read_shared_curriculum_epoch_row(), 37)
            self.assertEqual(calendar_read_generation(), 37)
            self.assertEqual(compatibility_read(), 37)
        self.assertEqual(len(captured), 3)
        self.assertEqual(len({item['sql'] for item in captured}), 1)
        self.assertTrue(captured[0]['sql'].lower().startswith('select '))

    def test_committed_epoch_from_another_connection_retires_both_module_keys(self):
        from curriculum_api.catalogue.api.cache_generation import calendar_read_generation
        view, request, calls = self.cache_view()
        second = RequestFactory().get('/learner_api/weekly/commercial/1/?module=M2')
        second.login_account = request.login_account
        for item in (request, second):
            view(item, kind='commercial', pk=1)
            self.assertEqual(view(item, kind='commercial', pk=1)['X-Learner-Cache'], 'hit')
        # Distinct PostgreSQL connection, same disposable database. This is not
        # a multi-process/shared-cache test: only the shared epoch is exercised.
        with transaction.atomic(using='enrolment'):
            with connections['enrolment'].cursor() as cursor:
                cursor.execute('UPDATE curriculum.cache_epoch SET epoch=epoch+1 WHERE id=1')
            self.assertEqual(calendar_read_generation(), 0)
        self.assertEqual(calendar_read_generation(), 1)
        for item in (request, second):
            self.assertNotIn('X-Learner-Cache', view(item, kind='commercial', pk=1))
        self.assertEqual(len(calls), 4)

    def test_writer_without_epoch_publication_remains_an_explicit_cache_limitation(self):
        view, request, calls = self.cache_view()
        first = view(request, kind='commercial', pk=1).content
        query("UPDATE curriculum.calendar_holidays SET label='Changed without epoch' WHERE id='H'")
        response = view(request, kind='commercial', pk=1)
        self.assertEqual(response['X-Learner-Cache'], 'hit')
        self.assertEqual(response.content, first)
        self.assertEqual(len(calls), 1)
