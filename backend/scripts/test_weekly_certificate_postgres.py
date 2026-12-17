"""Certificate GET/POST and both weekly projections on fresh local PostgreSQL.

The shared runner creates and verifies a disposable loopback cluster. Only
synthetic data is written; calendar placement/external attendance are fixtures.
"""
from contextlib import ExitStack
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace
from threading import Barrier
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def run(config):
    port = config['port']
    local = f'postgresql://postgres@127.0.0.1:{port}/postgres'
    os.environ.update(DJANGO_SETTINGS_MODULE='config.settings', DJANGO_USE_SQLITE='false',
        DATABASE_URL=local, DATABASEURL=local, Database_url=local, ENROLMENT_DATABASE_URL=local,
        NEW_ENDPOINT_URL='', DB_POOL='false', RUN_APP_ON_TEST_BRANCH='false', USE_SECURITY_TEST_BRANCH='false',
        ASSISTANT_CONVERSATIONS_DATABASE_URL='', TICKETING_DATABASE_URL='', AUDIT_DATABASE_URL='',
        AUDIT_CLONE_DATABASE_URL='', KBC_ATTENDANCE_DATABASE_URL='', CURRICULUM_WARM='0', CACHE_URL='', REDIS_URL='')
    os.environ['LASR-ADUTIOD-CLNE'] = ''
    from django.conf import settings
    from django.db.backends.base.base import BaseDatabaseWrapper
    assert set(settings.DATABASES) == {'default', 'enrolment'}
    original = BaseDatabaseWrapper.ensure_connection
    def guarded(db):
        target = db.settings_dict
        assert target['HOST'] == '127.0.0.1' and int(target['PORT']) == port and target['NAME'] == 'postgres'
        return original(db)
    settings.CACHES = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}}
    from django.apps import AppConfig
    apps = [AppConfig.create(name) for name in settings.INSTALLED_APPS]
    for app in apps:
        app.ready = lambda: None
    settings.INSTALLED_APPS = apps
    import requests
    import urllib.request
    with ExitStack() as stack:
        stack.enter_context(patch.object(BaseDatabaseWrapper, 'ensure_connection', guarded))
        stack.enter_context(patch.object(requests.sessions.Session, 'request', side_effect=AssertionError('HTTP forbidden')))
        stack.enter_context(patch.object(urllib.request, 'urlopen', side_effect=AssertionError('HTTP forbidden')))
        import django
        django.setup()
        from django.db import connections, transaction
        from django.test import RequestFactory
        from learner_api import certificates, weekly_certificate
        from learner_api.models import LearnerProgressEntry
        from coach_api import weekly_learning
        from curriculum_api.catalogue.api.web_week_points import read_configurations

        def sql(statement, params=None):
            with connections['enrolment'].cursor() as cursor:
                cursor.execute(statement, params)
                return cursor.fetchall() if cursor.description else []
        assert sql("SELECT host(inet_server_addr()),inet_server_port(),current_setting('neon.branch_id',true)") == [('127.0.0.1', port, None)]
        assert sql("SELECT count(*) FROM pg_namespace WHERE nspname IN ('curriculum','Learner')") == [(0,)]
        sql('''CREATE SCHEMA curriculum; CREATE SCHEMA "Learner";
            CREATE TABLE curriculum.modules(module_catalogue_id text PRIMARY KEY,title text,status text,
                start_date date DEFAULT '2026-12-07',end_date date DEFAULT '2026-12-13',sessions_number int DEFAULT 1,
                cohort_id text,group_id text,session_overrides jsonb DEFAULT '{}',weekly_schedule jsonb DEFAULT '{}',
                calendar_country_code text,observe_public_holidays bool DEFAULT false,weekend_days_mode text,weekend_days int[],
                week_boundary_mode text,week_starts_on int,schedule_mode text,source_type text,source_id text,
                session_week_day text,session_start_time text,session_end_time text);
            CREATE TABLE curriculum.weeks(id text PRIMARY KEY,module_catalogue_id text,title text,status text,
                week_number int DEFAULT 1,display_order int DEFAULT 1,summary text DEFAULT '',learning_outcomes jsonb DEFAULT '[]',
                holiday_note_enabled bool DEFAULT false,holiday_note text DEFAULT '');
            CREATE TABLE curriculum.components(id text PRIMARY KEY,week_id text,module_catalogue_id text,type text,title text,
                status text DEFAULT 'active',display_order int,expected_otjh numeric,
                settings_json jsonb DEFAULT '{"readingContent":"Synthetic"}',live_sessions_link text);
            CREATE TABLE curriculum.web_week_points(week_id text PRIMARY KEY,module_id text,points_json text,revision int,
                updated_by bigint,updated_at timestamptz);
            CREATE TABLE curriculum.groups(group_id text,session_week_day text,session_start_time text,session_end_time text);
            CREATE TABLE curriculum.source_courses(source_system text,source_course_ref text,curriculum_module_ref text,source_payload jsonb,deleted_at timestamptz);
            CREATE TABLE curriculum.quiz_component_links(component_id text,quiz_id bigint);
            CREATE TABLE curriculum.quizzes(id bigint PRIMARY KEY,title text,duration int,time_unit text,questions int);
            CREATE TABLE curriculum.ksb_standard_definitions(id bigint PRIMARY KEY,ksb_code text,ksb_description text,standard_ref text,standard_version text);
            CREATE TABLE curriculum.ksb_component_mappings(id bigint,component_id text,standard_ksb_id bigint,status text,classification text,weight numeric,weight_class text,source_type text,source_id text);
            CREATE TABLE curriculum.live_sessions(id text,module_catalogue_id text,module_title text,start_datetime timestamp,duration_minutes int,join_url text,status text,repeat_pattern text);
            CREATE TABLE curriculum.live_session_occurrences(id text,live_session_id text,status text,scheduled_start timestamp,scheduled_end timestamp,attendance_report_id text,join_url text);
            CREATE TABLE curriculum.live_session_attendance(occurrence_id text,email text,total_attendance_seconds int);
            CREATE TABLE "Learner".learners(id bigint PRIMARY KEY,enrolment_id bigint);
            CREATE TABLE "Learner".learner_training_plan_modules(id bigint PRIMARY KEY,learner_id bigint,curriculum_module_id text,position int);
            CREATE TABLE "Learner".learner_training_plan_weeks(id bigint PRIMARY KEY,plan_module_id bigint,curriculum_week_id text,position int);
            CREATE TABLE "Learner".learner_training_plan_components(id bigint PRIMARY KEY,plan_week_id bigint,curriculum_component_id text,position int);
            CREATE TABLE "Learner".learner_progress_entries(id bigint GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,entry_order int DEFAULT 0,
                learner_id bigint,component_ref text,kind text,quiz_ref text,passed bool,submitted_at timestamptz,deleted_at timestamptz);
            CREATE TABLE "Learner".certificate_templates(id bigint PRIMARY KEY,version int,title text,body_text text,
                minimum_progress numeric,require_final_test bool,layout_config jsonb,certificate_type text,status text);
            CREATE TABLE "Learner".learner_certificates(id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,certificate_number text,
                learner_kind text,learner_id bigint,template_id bigint,template_version int,module_ref text,module_title text,
                progress_percent numeric,snapshot jsonb,issued_by text,issued_at timestamptz DEFAULT now(),pdf_blob_url text,
                verification_token uuid DEFAULT gen_random_uuid(),status text DEFAULT 'issued',
                UNIQUE(learner_kind,learner_id,template_id,template_version,module_ref));
            CREATE TABLE "Learner".certificate_audit_logs(actor_email text,action text,template_id bigint,certificate_id bigint,details jsonb);
            INSERT INTO "Learner".learners VALUES(1,7),(2,8);
            INSERT INTO "Learner".certificate_templates VALUES(1,1,'Synthetic','Completed',10,false,'{}','progress-achievement','published');
        ''')
        mid = 'MOD-KBC-PMP-M01-SMR'
        ref = f'week:{mid}:W1'
        sql('INSERT INTO curriculum.modules(module_catalogue_id,title,status) VALUES(%s,\'Synthetic module\',\'active\')', [mid])
        sql('INSERT INTO curriculum.weeks(id,module_catalogue_id,title,status) VALUES(\'W1\',%s,\'Synthetic week\',\'active\')', [mid])
        sql('INSERT INTO "Learner".learner_training_plan_modules VALUES(10,1,%s,1)', [mid])
        sql('INSERT INTO "Learner".learner_training_plan_weeks VALUES(11,10,\'W1\',1)')
        for index, (cid, kind, hours) in enumerate([('READ','reading',1),('QUIZ','quiz',1),('OPTIONAL','reading',0),
                ('BANK','quiz',0),('POSTER','reading',1),('LIVE','live_session',2),('CASE','reading',1)], 1):
            sql('INSERT INTO curriculum.components(id,week_id,module_catalogue_id,type,title,display_order,expected_otjh) VALUES(%s,\'W1\',%s,%s,%s,%s,%s)', [cid,mid,kind,cid,index,hours])
            sql('INSERT INTO "Learner".learner_training_plan_components VALUES(%s,11,%s,%s)', [index,cid,index])
        sql("INSERT INTO curriculum.quizzes VALUES(12,'Required quiz',10,'minutes',5),(13,'Optional bank',10,'minutes',5); INSERT INTO curriculum.quiz_component_links VALUES('QUIZ',12),('BANK',13)")
        points = [{'id':'P1','title':'Point 1','componentIds':['READ','QUIZ','OPTIONAL','BANK']},
                  {'id':'OV','title':'Live & Week Overview','componentIds':['POSTER','LIVE']},
                  {'id':'CS','title':'Week\u2019s Case Study: Synthetic','componentIds':['CASE']}]
        sql('INSERT INTO curriculum.web_week_points(week_id,module_id,points_json,revision) VALUES(\'W1\',%s,%s,1)', [mid,json.dumps(points)])
        source = SimpleNamespace(pk=7,email='synthetic@example.invalid',username='Synthetic',programme='',cohort='',group='',employer='',
            _canonical_profile={'id':1,'_canonical_plan_only':True},_canonical_training_plan=[{'moduleId':mid}])
        context = SimpleNamespace(source=source,profile=SimpleNamespace(progress_entries=LearnerProgressEntry.objects.using('enrolment').filter(learner_id=1,deleted_at__isnull=True)))
        def calendar(modules, spine, *args, **kwargs):
            for module in modules:
                spine[module['id']]['curriculumSlots'] = [{'date':'2026-12-07','slotNumber':1,'sessionNumber':1,'weekId':'W1','weekTitle':'Synthetic week','type':'live-session'}]
        stack.enter_context(patch('learner_api.learning_plan.install_canonical_training_plan_module_ids'))
        stack.enter_context(patch('learner_api.training_plan_dashboard.attach_curriculum_slots', side_effect=calendar))
        stack.enter_context(patch('learner_api.attendance_lectures.read_native_occurrences', return_value=[]))
        stack.enter_context(patch.object(weekly_learning,'read_weekly_live_evidence',return_value=([],[])))
        stack.enter_context(patch('learner_api.canonical_learning.weekly_hour_records',return_value=[]))
        stack.enter_context(patch.object(certificates,'_load_source',return_value=source))
        # Fixture mutations are isolated in this connection's outer transaction;
        # retain the actual shared SQL reader on that same synthetic database.
        stack.enter_context(patch.object(weekly_certificate,'read_configurations',
            side_effect=lambda ids: read_configurations(ids,db=connections['enrolment'])))
        def weekly_read(*args, **kwargs):
            return weekly_learning.read_weekly_learning(context,module_id=mid,physical_week_id='W1',module_navigation=True,home_projection=True)
        stack.enter_context(patch.object(weekly_certificate,'read_dashboard_weekly',side_effect=weekly_read))

        class CertificateFlow(unittest.TestCase):
            def setUp(self):
                self.atomic = transaction.atomic(using='enrolment')
                self.atomic.__enter__()
            def tearDown(self):
                transaction.set_rollback(True,using='enrolment')
                self.atomic.__exit__(None,None,None)
            def record(self, cid, *, owner=1, passed=None):
                sql('INSERT INTO "Learner".learner_progress_entries(learner_id,component_ref,kind,quiz_ref,passed,submitted_at) VALUES(%s,%s,%s,%s,%s,now())',
                    [owner,cid,'quiz' if cid=='QUIZ' else 'component','12' if cid=='QUIZ' else None,passed])
            def request(self, method):
                request = getattr(RequestFactory(),method)('/')
                request.login_account = SimpleNamespace(role='learner',subject_id=7,email='synthetic@example.invalid')
                view = certificates.learner_module_certificate_status if method=='get' else certificates.issue_learner_module_certificate
                response = view(request,kind='commercial',pk=7,module_ref=ref)
                return response.status_code,json.loads(response.content)
            def test_both_views_and_certificate_use_same_required_completion(self):
                for cid in ('READ','QUIZ'):
                    self.record(cid,passed=True if cid=='QUIZ' else None)
                    tab = weekly_learning.read_weekly_learning(context,module_id=mid,physical_week_id='W1',module_navigation=True,home_projection=False)
                    studio = weekly_read()
                    self.assertEqual(tab,studio)
                    code,data = self.request('get')
                    self.assertEqual(code,200)
                    self.assertEqual(data['eligibility']['eligible'],cid=='QUIZ')
                    self.assertEqual(data['eligibility']['trackableTotal'],2)
                    incomplete = {row['id'] for row in studio['selectedWeek']['activities'] if row['status']!='completed'}
                    self.assertTrue({'OPTIONAL','BANK','POSTER','LIVE','CASE'} <= incomplete)
                self.assertEqual(sql('SELECT count(*) FROM "Learner".learner_certificates'),[(0,)])
            def test_real_issuance_denies_incomplete_then_saves_once_and_preserves_history(self):
                self.record('READ')
                self.record('QUIZ',owner=2,passed=True)
                self.record('QUIZ',passed=False)
                self.assertEqual(self.request('post')[0],409)
                self.assertEqual(sql('SELECT count(*) FROM "Learner".learner_certificates'),[(0,)])
                self.record('QUIZ',passed=True)
                before = sql('SELECT * FROM "Learner".learner_progress_entries ORDER BY id')
                code,data = self.request('post')
                self.assertEqual(code,200)
                self.assertTrue(data['issued'])
                self.assertEqual(data['certificate']['snapshot']['trackableTotal'],2)
                repeated = self.request('post')[1]
                self.assertFalse(repeated['issued'])
                self.assertEqual(repeated['certificate'],data['certificate'])
                self.assertEqual(sql('SELECT count(*) FROM "Learner".learner_certificates'),[(1,)])
                self.assertEqual(sql('SELECT * FROM "Learner".learner_progress_entries ORDER BY id'),before)
                self.assertEqual(read_configurations({'W1'})['W1']['points'],points)
                saved_award = sql('SELECT * FROM "Learner".learner_certificates ORDER BY id')
                verified = certificates.verify_certificate(RequestFactory().get('/verify/'),
                    token=data['certificate']['verificationToken'])
                self.assertEqual(verified.status_code,200)
                presentation = json.loads(verified.content)
                self.assertTrue(presentation['valid'])
                self.assertEqual(presentation['certificate']['verificationToken'],data['certificate']['verificationToken'])
                self.assertEqual(presentation['certificate']['snapshot']['trackableTotal'],2)
                self.assertEqual(presentation['certificate']['moduleRef'],ref)
                self.assertEqual(sql('SELECT * FROM "Learner".learner_certificates ORDER BY id'),saved_award)
                self.assertEqual(sql('SELECT * FROM "Learner".learner_progress_entries ORDER BY id'),before)
            def test_required_reading_case_and_live_in_points_remain_gates_in_editorial_module(self):
                self.record('READ')
                self.record('QUIZ',passed=True)
                required = [('REQUIRED-READING','reading'),('REQUIRED-CASE','case_study'),('REQUIRED-LIVE','live_session')]
                for index,(cid,kind) in enumerate(required,20):
                    sql('INSERT INTO curriculum.components(id,week_id,module_catalogue_id,type,title,display_order,expected_otjh) VALUES(%s,\'W1\',%s,%s,%s,%s,1)',[cid,mid,kind,cid,index])
                    sql('INSERT INTO "Learner".learner_training_plan_components VALUES(%s,11,%s,%s)',[index,cid,index])
                expanded = json.loads(json.dumps(points))
                expanded[0]['componentIds'].extend(cid for cid,_ in required)
                sql('UPDATE curriculum.web_week_points SET points_json=%s WHERE week_id=\'W1\'',[json.dumps(expanded)])
                progress_before = sql('SELECT * FROM "Learner".learner_progress_entries ORDER BY id')
                for position,(cid,kind) in enumerate(required,2):
                    code,data = self.request('get')
                    self.assertEqual(code,200)
                    self.assertEqual((data['eligibility']['trackableDone'],data['eligibility']['trackableTotal']),(position,5))
                    self.assertFalse(data['eligibility']['eligible'])
                    self.assertEqual(self.request('post')[0],409)
                    self.assertEqual(sql('SELECT count(*) FROM "Learner".learner_certificates'),[(0,)])
                    self.record(cid)
                code,data = self.request('get')
                self.assertEqual(code,200)
                self.assertTrue(data['eligibility']['eligible'])
                self.assertEqual(data['eligibility']['trackableDone'],5)
                self.assertEqual(sql('SELECT * FROM "Learner".learner_progress_entries ORDER BY id')[:2],progress_before)
            def test_current_studio_uses_shared_store_with_conflicts_and_no_retired_writer(self):
                from curriculum_api.catalogue.api import web_week_points as shared
                from curriculum_api.catalogue.api.studio_week_points import studio_week_points
                from curriculum_api.catalogue.infrastructure import studio_week_points as retired
                from learner_api import studio_points
                self.assertIs(studio_week_points,shared.week_points)
                self.assertFalse(hasattr(retired,'save_configuration'))
                self.assertEqual(sql("SELECT to_regclass('curriculum.studio_week_points')"),[(None,)])
                before = sql('SELECT * FROM "Learner".learner_progress_entries ORDER BY id')
                updated = shared.validate_points([{'id':'SHARED','title':'Required lesson','componentIds':['READ','QUIZ']}],{'READ','QUIZ'})
                for invalid in ([*updated,*updated],[{'id':'X','title':'Foreign','componentIds':['FOREIGN']}],
                                [{'id':'X','title':'Duplicate','componentIds':['READ','READ']}]):
                    with self.assertRaises(ValueError):
                        shared.validate_points(invalid,{'READ','QUIZ'})
                self.assertEqual(shared.save_configuration(mid,'W1',updated,1,1,db=connections['enrolment']),2)
                with self.assertRaises(shared.RevisionConflict):
                    shared.save_configuration(mid,'W1',[],1,1,db=connections['enrolment'])
                with patch.object(studio_points.canonical_learning,'require_profile',return_value={'id':1,'learner_type':'commercial'}), \
                     patch.object(studio_points,'read_configurations',side_effect=lambda ids: shared.read_configurations(ids,db=connections['enrolment'])):
                    self.assertEqual(studio_points.learner_points('commercial',7)['weeks']['W1']['points'],updated)
                    self.assertEqual(shared.save_configuration(mid,'W1',[],2,1,db=connections['enrolment']),3)
                    self.assertEqual(studio_points.learner_points('commercial',7)['weeks']['W1']['points'],[])
                self.assertEqual(sql('SELECT * FROM "Learner".learner_progress_entries ORDER BY id'),before)
                self.assertEqual(sql("SELECT to_regclass('curriculum.studio_week_points')"),[(None,)])
        result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(CertificateFlow))
        if result.wasSuccessful():
            helper = CertificateFlow('test_real_issuance_denies_incomplete_then_saves_once_and_preserves_history')
            helper.record('READ')
            helper.record('QUIZ',passed=True)
            before = sql('SELECT * FROM "Learner".learner_progress_entries ORDER BY id')
            barrier = Barrier(2)
            def issue_concurrently(_):
                try:
                    barrier.wait(timeout=10)
                    return helper.request('post')
                finally:
                    connections.close_all()
            with ThreadPoolExecutor(max_workers=2) as workers:
                responses = list(workers.map(issue_concurrently,range(2)))
            assert [code for code,_ in responses] == [200,200]
            assert sorted(data['issued'] for _,data in responses) == [False,True]
            assert responses[0][1]['certificate'] == responses[1][1]['certificate']
            assert sql('SELECT count(*) FROM "Learner".learner_certificates') == [(1,)]
            assert sql('SELECT count(*) FROM "Learner".certificate_audit_logs') == [(1,)]
            assert sql('SELECT * FROM "Learner".learner_progress_entries ORDER BY id') == before
            print('Concurrent real issuance: two HTTP 200 responses, one certificate/audit record, identical returned certificate, unchanged progress: PASS')
        connections.close_all()
        return result.wasSuccessful()


if __name__ == '__main__':
    from scripts import test_source_activity_ksbs_postgres as isolated
    isolated.run = run
    raise SystemExit(isolated.main())
