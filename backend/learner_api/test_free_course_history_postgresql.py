"""Real PostgreSQL migration, ownership, read-only and projection regressions."""
import importlib
import json
import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from uuid import UUID

from django.db import connections, DatabaseError, transaction
from django.test import RequestFactory
from login import permissions
from . import free_course_history as history, free_course_attempts, free_courses_view as view
from .test_free_course_certificate_postgresql import DDL

CLUSTER_DIRECTORY = None


class HistoricalReviewPostgreSQLTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        assert CLUSTER_DIRECTORY is not None, 'Use the isolated history runner'
        with connections['enrolment'].cursor() as c:
            c.execute("SELECT current_setting('data_directory'),current_setting('neon.branch_id',true)")
            directory, branch = c.fetchone()
            from pathlib import Path
            assert Path(directory).resolve() == Path(CLUSTER_DIRECTORY).resolve() and not branch
            c.execute('DROP SCHEMA IF EXISTS \"Learner\" CASCADE; DROP SCHEMA IF EXISTS curriculum CASCADE')
            c.execute(DDL)
            c.execute('ALTER TABLE \"Learner\".learners ADD COLUMN uuid uuid')
            c.execute('CREATE TABLE curriculum.quiz_free_component_links (component_id text,quiz_id bigint,unlinked_at timestamptz)')
            c.execute('''CREATE TABLE curriculum.historical_components (
              id varchar PRIMARY KEY,title text,historical_only boolean,deleted_at timestamptz,
              source_section_ref text,source_section_title text,source_payload jsonb);
              ALTER TABLE \"Learner\".subject_activity_attempts
                ADD COLUMN source_activity_fk bigint, ADD COLUMN enrolment_id bigint,
                ADD COLUMN aptem_id bigint, ADD COLUMN group_id bigint, ADD COLUMN activity_id bigint,
                ADD COLUMN monthly_target_id bigint, ADD COLUMN started_at timestamptz,
                ADD CONSTRAINT subject_attempt_identity_required CHECK (true),
                ADD CONSTRAINT subject_attempt_legacy_identity_required CHECK (true);''')
            migration = importlib.import_module('learner_api.migrations.0043_free_course_historical_review')
            migration.install(None, SimpleNamespace(connection=connections['enrolment'], execute=c.execute))

    def sql(self, sql, args=None):
        with connections['enrolment'].cursor() as c:
            c.execute(sql,args)
            return c.fetchall() if c.description else None

    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"LEARNER_API_REQUIRE_AUTH": "1"}))
        self.sql('''TRUNCATE \"Learner\".learner_free_course_historical_activities,
          \"Learner\".subject_activity_attempts,\"Learner\".learner_free_course_progress,
          \"Learner\".learner_progress_entries,\"Learner\".learner_free_courses,\"Learner\".learners,
          curriculum.historical_components,curriculum.free_programme_components,
          curriculum.free_course_weeks,curriculum.free_courses RESTART IDENTITY''')
        self.sql("INSERT INTO curriculum.free_courses(id,course_name,status) VALUES ('A','Course A','active'),('B','Course B','active')")
        self.sql("INSERT INTO curriculum.free_course_weeks(id,course_id,title,status) VALUES ('WA','A','Native A','active'),('WB','B','Native B','active')")
        self.sql("INSERT INTO \"Learner\".learners(id,enrolment_id,learner_type,lifecycle_status) VALUES (1,101,'commercial','active'),(2,102,'commercial','active'),(3,103,'commercial','active')")
        self.sql("INSERT INTO \"Learner\".learner_free_courses(learner_id,free_course_ref) VALUES (1,'A'),(1,'B'),(2,'B'),(3,'A')")
        for course in ('A','B'):
            for n in range(24):
                component = f'{course}{n:02}'
                self.sql("INSERT INTO curriculum.free_programme_components(id,free_module_id,type,title,expected_otjh,display_order,settings_json) VALUES (%s,%s,'reading',%s,0,%s,%s::jsonb)", [component,'W'+course,component,n,json.dumps({'readingContent':'Text'})])
                for owner in ([1,3] if course=='A' else [1,2]):
                    done = owner!=2 or n<22
                    self.sql('''INSERT INTO \"Learner\".learner_free_course_progress(learner_id,free_course_ref,component_ref,is_completed,activity_state,status)
                      VALUES (%s,%s,%s,%s,%s,'active')''',[owner,course,component,done,'completed' if done else 'not_started'])
        self.sql("INSERT INTO curriculum.free_programme_components(id,free_module_id,type,title,deleted_at) VALUES ('ARCHIVED','WB','quiz','Old','2020-01-01')")
        self.sql('''INSERT INTO \"Learner\".subject_activity_attempts(id,learner_id,free_component_ref,source_activity_snapshot,kind,definition,answers,score_percent,passed,completed,started_at,submitted_at)
          VALUES (%s,2,'ARCHIVED','{}','quiz','{}','{"secret":"own evidence"}',95,true,true,'2020-01-01','2020-01-02')''',[str(UUID(int=6))])
        for course in ('A','B'):
            for n,pos in enumerate([5,9,13,17,21,24],1):
                hid = f'{course}H{n}'
                payload={'free_course_review':{'questions':[{'id':'Q','text':'Frozen question','options':[{'text':'Choice','correct':True}]}],'passingGrade':70 if course=='B' else None},'private':'DO NOT EXPOSE'}
                self.sql("INSERT INTO curriculum.historical_components VALUES (%s,%s,true,NULL,'S','Historical section',%s::jsonb)",[hid,hid,json.dumps(payload)])
                for assignment in ([1] if course=='A' else [2,3]):
                    self.sql('INSERT INTO \"Learner\".learner_free_course_historical_activities VALUES (%s,%s,%s,%s,%s)',[assignment,hid,'ARCHIVED' if hid=='BH6' else None,n*4,pos])
                if course=='B' and n<6:
                    with transaction.atomic(using='enrolment'):
                        self.sql("SET LOCAL lms.historical_recovery='verified-original-attempts'")
                        self.sql('''INSERT INTO \"Learner\".subject_activity_attempts(id,learner_id,historical_component_ref,source_activity_snapshot,kind,definition,answers,score_percent,passed,completed,started_at,submitted_at)
                          VALUES (%s,2,%s,'{}','quiz','{}','{}',100,true,true,'2020-01-01','2020-01-02')''',[str(UUID(int=n)),hid])
        self.sql("UPDATE \"Learner\".learners SET uuid=('00000000-0000-0000-0000-' || lpad(id::text,12,'0'))::uuid")
        self.factory=RequestFactory()

    def endpoint(self, fn, owner=1, **kw):
        request=self.factory.get('/')
        with patch.object(permissions,'authenticate_request',return_value=SimpleNamespace(role='learner',subject_type='learner',subject_id=100+owner)), \
             patch.object(view,'_resolve_source',return_value=(SimpleNamespace(pk=owner),None)), \
             patch.object(view,'accepted_activity_seconds',return_value={}), \
             patch.object(view,'achievements_by_course',return_value={}):
            return fn(request,kind='commercial',pk=100+owner,**kw)

    def test_exact_three_progress_pairs_and_unrelated_control(self):
        for owner,course,expected in [(1,'A',24),(1,'B',24),(2,'B',28),(3,'A',24)]:
            with self.subTest(owner=owner,course=course):
                response=self.endpoint(view.free_course_detail,owner,course_id=course)
                self.assertEqual(response.status_code,200,response.content)
                detail=json.loads(response.content)['freeCourse']
                items=[a for w in detail['weeks'] for a in w['activities']]
                self.assertEqual(len(items),24 if owner==3 else 30)
                self.assertEqual(sum(a['completed'] for a in items),expected)
                if owner!=3:
                    self.assertEqual([i+1 for i,x in enumerate(detail['activityOrder']) if x.startswith('history:')],[5,9,13,17,21,24])
                response=self.endpoint(view.free_courses,owner)
                self.assertEqual(response.status_code,200,response.content)
                card=next(c for c in json.loads(response.content)['freeCourses'] if c['freeCourseId']==course)
                self.assertEqual((card['completedActivities'],card['activityCount']),(expected,len(items)))

    def test_review_owner_no_keys_or_other_learner_answers(self):
        a=history.review(1,'history:BH6',['B']); b=history.review(2,'history:BH6',['B'])
        self.assertEqual(a['attempts'],[]);self.assertEqual(b['attempts'][0]['grade'],95)
        self.assertNotIn('secret',json.dumps(b,default=str));self.assertNotIn('correct',json.dumps(b,default=str))
        self.assertNotIn('private',json.dumps(b,default=str))
        self.assertIsNone(history.review(3,'history:AH1',['A']))
        self.assertIsNone(history.review(2,'history:AH1',['A']))
        self.assertIsNone(history.review(1,'history:AH1',['B']))
        self.assertIsNone(history.review(1,'AH1',['A']))
        self.assertIsNone(history.review(1,'history:missing',['A']))
        self.assertIsNone(history.review(1,'history:AH1',['A'])['passingGrade'])

    def test_post_routes_reject_without_writes(self):
        account=SimpleNamespace(role='learner',subject_type='learner',subject_id=101)
        for fn,body,kwargs in [(view.complete_free_course_activity,{'componentId':'history:AH1'},{}),
             (view.submit_free_course_quiz,{'answers':{}},{'component_id':'history:AH1'})]:
            with patch.object(permissions,'authenticate_request',return_value=account),patch.object(view,'_resolve_source',return_value=(SimpleNamespace(pk=1),None)):
                response=fn(self.factory.post('/',json.dumps(body),content_type='application/json'),kind='commercial',pk=101,**kwargs)
                self.assertEqual(response.status_code,409,response.content)
        with connections['enrolment'].cursor() as c:
            with self.assertRaises(LookupError):free_course_attempts.require_active_component(c,1,'A','history:AH1')
            with self.assertRaises(LookupError):free_course_attempts.require_active_component(c,2,'B','ARCHIVED')

    def test_original_attempt_immutable_and_recovery_gate(self):
        for sql in ["UPDATE \"Learner\".subject_activity_attempts SET score_percent=0 WHERE historical_component_ref IS NOT NULL",
                    "DELETE FROM \"Learner\".subject_activity_attempts WHERE historical_component_ref IS NOT NULL",
                    "UPDATE \"Learner\".subject_activity_attempts SET score_percent=0 WHERE free_component_ref='ARCHIVED'"]:
            with self.assertRaises(DatabaseError),transaction.atomic(using='enrolment'):self.sql(sql)
        with self.assertRaises(DatabaseError),transaction.atomic(using='enrolment'):
            self.sql('''INSERT INTO \"Learner\".subject_activity_attempts(id,learner_id,historical_component_ref,source_activity_snapshot,kind,definition,submitted_at)
              VALUES (%s,1,'AH1','{}','quiz','{}','2020-01-01')''',[str(UUID(int=99))])
        self.assertEqual(self.sql('SELECT count(*) FROM \"Learner\".subject_activity_attempts')[0][0],6)

    def test_no_summary_hours_changes_or_archived_reactivation_on_reads(self):
        tables=['\"Learner\".subject_activity_attempts','\"Learner\".learner_free_course_progress','\"Learner\".learner_progress_entries','curriculum.free_programme_components']
        def state():return [self.sql('SELECT md5(jsonb_agg(to_jsonb(t) ORDER BY id)::text) FROM '+t+' t') for t in tables]
        before=state()
        history.activities(1,['A','B']);history.review(2,'history:BH6',['B'])
        self.assertEqual(self.endpoint(view.free_course_detail,2,course_id='B').status_code,200)
        self.assertEqual(before,state())
        self.assertIsNotNone(self.sql("SELECT deleted_at FROM curriculum.free_programme_components WHERE id='ARCHIVED'")[0][0])

    def test_recovery_sql_first_run_idempotency_rollback_and_drift(self):
        from scripts.prepare_free_course_history_recovery import render
        def objects(table,where=''):
            return [json.loads(r[0]) if isinstance(r[0],str) else r[0] for r in self.sql('SELECT to_jsonb(t) FROM '+table+' t '+where)]
        catalogue=objects('curriculum.historical_components')
        links=objects('"Learner".learner_free_course_historical_activities')
        attempts=objects('"Learner".subject_activity_attempts','WHERE historical_component_ref IS NOT NULL')
        original=objects('"Learner".subject_activity_attempts',"WHERE free_component_ref='ARCHIVED'")[0]
        self.sql('TRUNCATE "Learner".learner_free_course_historical_activities,"Learner".subject_activity_attempts,curriculum.historical_components')
        self.sql('INSERT INTO "Learner".subject_activity_attempts SELECT * FROM jsonb_populate_record(NULL::"Learner".subject_activity_attempts,%s::jsonb)',[json.dumps(original)])
        baseline={}
        for table in ['"Learner".subject_activity_attempts','"Learner".learner_free_course_progress','curriculum.historical_components','curriculum.free_programme_components']:
            expression="to_jsonb(t)-'historical_component_ref'" if table.endswith('subject_activity_attempts') else 'to_jsonb(t)'
            count,digest=self.sql("SELECT count(*),md5(string_agg(md5(("+expression+")::text),',' ORDER BY md5(("+expression+")::text))) FROM "+table+' t')[0]
            baseline[table]={'count':count,'hash':digest}
        trigger_rows=self.sql("SELECT tgname,pg_get_triggerdef(oid),pg_get_functiondef(tgfoid) FROM pg_trigger WHERE tgrelid='\"Learner\".subject_activity_attempts'::regclass AND NOT tgisinternal")
        triggers=[dict(tgname=r[0],definition=r[1],function=r[2]) for r in trigger_rows]
        owners=[dict(id=r[0],learner_id=r[1],free_course_ref=r[2],uuid=str(r[3])) for r in self.sql('SELECT e.id,e.learner_id,e.free_course_ref,l.uuid FROM "Learner".learner_free_courses e JOIN "Learner".learners l ON l.id=e.learner_id WHERE e.learner_id IN (1,2)')]
        expected=[dict(learner_id=1,course_id='A',total=30,completed=24),dict(learner_id=1,course_id='B',total=30,completed=24),dict(learner_id=2,course_id='B',total=30,completed=28)]
        bundle=dict(catalogue=catalogue,links=links,attempts=attempts,baseline=baseline,owners=owners,attempt_triggers=triggers,expected_progress=expected)
        sql=render(bundle,isolated_test=True)
        self.assertTrue(sql.rstrip().endswith('ROLLBACK;'))
        self.sql(sql)
        self.assertEqual(self.sql('SELECT count(*) FROM curriculum.historical_components')[0][0],0)
        # Commit is permitted ONLY in this newly provisioned isolated synthetic DB.
        committed=sql.rsplit('ROLLBACK;',1)[0]+'COMMIT;'
        self.sql(committed);self.sql(committed)
        self.assertEqual(self.sql('SELECT count(*) FROM "Learner".subject_activity_attempts')[0][0],6)
        self.sql("UPDATE curriculum.free_programme_components SET title='drift' WHERE id='A00'")
        try:
            with self.assertRaises(DatabaseError):self.sql(sql)
        finally:self.sql('ROLLBACK')
        try:
            with self.assertRaises(DatabaseError):self.sql(render(bundle))
        finally:self.sql('ROLLBACK')

    def test_historical_endpoint_authentication_and_assignment_gate(self):
        account=SimpleNamespace(role='learner',subject_type='learner',subject_id=103)
        with patch.object(permissions,'authenticate_request',return_value=account):
            response=view.free_course_quiz(self.factory.get('/'),kind='commercial',pk=101,component_id='history:AH1')
            self.assertEqual(response.status_code,404)
        self.assertEqual(self.endpoint(view.free_course_quiz,3,component_id='history:AH1').status_code,404)
        self.sql("UPDATE curriculum.free_courses SET status='inactive' WHERE id='A'")
        self.assertIsNone(history.review(1,'history:AH1',['A']))

    def test_archived_reuse_cannot_be_submitted_even_if_catalogue_reactivated(self):
        self.sql("UPDATE curriculum.free_programme_components SET deleted_at=NULL WHERE id='ARCHIVED'")
        with connections['enrolment'].cursor() as c:
            with self.assertRaises(LookupError):free_course_attempts.require_active_component(c,2,'B','ARCHIVED')
        with self.assertRaises(DatabaseError),transaction.atomic(using='enrolment'):
            self.sql('''INSERT INTO "Learner".learner_free_course_progress(learner_id,free_course_ref,component_ref,is_completed)
              VALUES (2,'B','ARCHIVED',true)''')
