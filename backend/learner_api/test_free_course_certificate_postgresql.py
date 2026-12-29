"""Real PostgreSQL selector regressions, run only by the isolated cluster runner.

No catalogue, mapper, identity, completion or certificate-progress mocks. The
certificate gate's enrolment adapter alone uses a synthetic source identity.
"""
import os
import importlib
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from django.db import connections

from . import certificate_progress, certificates, free_course_attempts
from . import free_courses_view as view
from .free_course_hours import accepted_activity_seconds
from .free_course_progress import save_completion

CLUSTER_DIRECTORY = None  # Set only by validate_free_course_certificates_postgresql.py.
CLUSTER_DATABASE = None  # Set only by an isolated container runner.

DDL = '''
CREATE SCHEMA curriculum;
CREATE SCHEMA "Learner";
CREATE TABLE curriculum.free_courses (
 id text PRIMARY KEY,course_name text,description text,cover_image_url text,
 display_order integer,week_count integer,component_count integer,total_otjh numeric,
 status text);
CREATE TABLE curriculum.free_course_weeks (
 id text PRIMARY KEY,course_id text REFERENCES curriculum.free_courses(id),
 week_number integer,title text,summary text,learning_outcomes jsonb,status text,
 holiday_note_enabled boolean,holiday_note text,legacy_copied_from_week_id text,
 display_order integer,deleted_at timestamptz);
CREATE TABLE curriculum.free_programme_components (
 id text PRIMARY KEY,free_module_id text REFERENCES curriculum.free_course_weeks(id),
 type text,title text,description text,expected_otjh numeric,display_order integer,
 settings_json jsonb,deleted_at timestamptz);
CREATE TABLE curriculum.quizzes (id bigint PRIMARY KEY);
CREATE TABLE curriculum.quiz_free_component_links (
 quiz_id bigint NOT NULL REFERENCES curriculum.quizzes(id),
 component_id varchar(128) NOT NULL REFERENCES curriculum.free_programme_components(id),
 created_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,unlinked_at timestamptz,
 PRIMARY KEY(quiz_id,component_id));
CREATE UNIQUE INDEX quiz_free_component_active_uniq
 ON curriculum.quiz_free_component_links(component_id) WHERE unlinked_at IS NULL;
CREATE TABLE curriculum.historical_components (
 id text PRIMARY KEY,title text,source_section_ref text,source_section_title text,
 historical_only boolean,deleted_at timestamptz);
CREATE TABLE "Learner".learners (
 id bigint PRIMARY KEY,enrolment_id bigint UNIQUE,learner_type text,
 lifecycle_status text,programme_status text,coach_name text,coach_email text);
CREATE TABLE "Learner".learner_free_courses (
 id bigserial PRIMARY KEY,learner_id bigint REFERENCES "Learner".learners(id),
 free_course_ref text REFERENCES curriculum.free_courses(id),position integer);
CREATE TABLE "Learner".learner_free_course_historical_activities (
 assignment_id bigint REFERENCES "Learner".learner_free_courses(id),
 historical_component_ref text REFERENCES curriculum.historical_components(id),
 source_position integer,display_ordinal integer,
 existing_free_component_ref text REFERENCES curriculum.free_programme_components(id));
CREATE TABLE "Learner".learner_free_course_progress (
 id bigserial PRIMARY KEY,learner_id bigint REFERENCES "Learner".learners(id),
 free_course_ref text REFERENCES curriculum.free_courses(id),
 component_ref text REFERENCES curriculum.free_programme_components(id),
 is_completed boolean,activity_state text,completed_at timestamptz,status text,deleted_at timestamptz,
 UNIQUE(learner_id,component_ref));
CREATE TABLE "Learner".learner_progress_entries (
 id bigint PRIMARY KEY,learner_id bigint,free_course_ref text,free_component_ref text,
 actual_seconds bigint,accepted boolean,deleted_at timestamptz);
CREATE TABLE "Learner".subject_activity_attempts (
 id uuid PRIMARY KEY,learner_id bigint REFERENCES "Learner".learners(id),
 free_component_ref text REFERENCES curriculum.free_programme_components(id),
 source_activity_snapshot jsonb,historical_component_ref text,kind text,definition jsonb,answers jsonb,
 score_percent numeric,passed boolean,completed boolean,submitted_at timestamptz);
CREATE TABLE "Learner".certificate_templates (id bigint PRIMARY KEY,certificate_type text);
CREATE TABLE "Learner".learner_certificates (
 id bigint PRIMARY KEY,certificate_number text,learner_kind text,learner_id bigint,
 template_id bigint,template_version integer,status text,progress_percent numeric,
 snapshot jsonb,issued_at timestamptz,pdf_blob_url text,verification_token uuid,module_ref text,module_title text);
'''


class FreeCourseCertificatePostgreSQLTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if CLUSTER_DIRECTORY is None and CLUSTER_DATABASE is None:
            raise RuntimeError('Use the isolated PostgreSQL runner; shared databases are forbidden')
        cls.db = connections['default']
        with cls.db.cursor() as cursor:
            cursor.execute("SELECT current_database(),current_setting('data_directory'),current_setting('neon.branch_id',true)")
            name,directory,branch=cursor.fetchone()
            assert name=='free_course_certificate_tests' and not branch
            if CLUSTER_DIRECTORY is not None:
                assert Path(directory).resolve()==Path(CLUSTER_DIRECTORY).resolve()
            else:
                assert CLUSTER_DATABASE == name
            cursor.execute(DDL)
        migration = importlib.import_module('learner_api.migrations.0053_free_course_historical_actual_seconds')
        with cls.db.schema_editor() as editor:
            migration.forward(None, editor)

    def sql(self,query,params=None):
        with self.db.cursor() as cursor:
            cursor.execute(query,params)
            return cursor.fetchall() if cursor.description else None

    def setUp(self):
        self.sql('''TRUNCATE "Learner".learner_certificates,"Learner".certificate_templates,
          "Learner".subject_activity_attempts,
          "Learner".learner_progress_entries,"Learner".learner_free_course_progress,
          "Learner".learner_free_course_historical_activities,curriculum.historical_components,
          "Learner".learner_free_courses,"Learner".learners,
          curriculum.quiz_free_component_links,curriculum.quizzes,
          curriculum.free_programme_components,curriculum.free_course_weeks,curriculum.free_courses RESTART IDENTITY''')
        self.sql("INSERT INTO curriculum.free_courses VALUES ('A','Synthetic course','','',0,1,6,4,'active'),('B','Other course','','',1,1,159,0,'active')")
        self.sql("INSERT INTO curriculum.free_course_weeks(id,course_id,week_number,title,status,display_order) VALUES ('WA','A',1,'Week','active',0),('WB','B',1,'Other','active',0)")
        self.sql('''INSERT INTO curriculum.free_programme_components(id,free_module_id,type,title,expected_otjh,display_order,settings_json)
          VALUES ('READ','WA','reading','Read',1,0,'{"readingContent":"<p>Read</p>","completionConfirmationRequired":true}'),
          ('VIDEO','WA','video','Video',1,1,'{"videoUrl":"https://example.invalid/video"}'),
          ('AUDIO','WA','podcast','Audio',1,2,'{"audioUrl":"https://example.invalid/audio"}'),
          ('QUIZ','WA','quiz','Quiz',1,3,'{"linkedQuizId":999}'),
          ('OPTIONAL','WA','reading','Optional',0,4,'{"readingContent":"<p>Extra</p>"}'),
          ('OPTIONAL-QUIZ','WA','quiz','Optional quiz',0,5,'{"linkedQuizId":1000}')''')
        self.sql("INSERT INTO curriculum.free_programme_components(id,free_module_id,type,title,expected_otjh,display_order,settings_json) SELECT 'H'||n,'WB','reading','Historical control',0,n,'{}'::jsonb FROM generate_series(1,159) n")
        self.sql("INSERT INTO \"Learner\".learners(id,enrolment_id,learner_type,lifecycle_status,programme_status) VALUES (1,1001,'commercial','active','active'),(2,1002,'commercial','active','active'),(3,1003,'apprenticeship','active','active')")
        self.sql("INSERT INTO \"Learner\".learner_free_courses(learner_id,free_course_ref,position) VALUES (1,'A',0),(1,'B',1),(2,'A',0),(3,'A',0)")
        self.sql('''INSERT INTO "Learner".learner_free_course_progress(learner_id,free_course_ref,component_ref,is_completed,activity_state,completed_at,status)
          SELECT 1,'A',id,id IN ('READ','VIDEO','AUDIO','OPTIONAL'),
          CASE WHEN id='READ' THEN 'reading_viewed' WHEN id IN ('VIDEO','AUDIO','OPTIONAL') THEN 'completed' ELSE 'not_started' END,
          NULL,'active' FROM curriculum.free_programme_components WHERE free_module_id='WA' ''')
        self.sql('''INSERT INTO "Learner".learner_free_course_progress(learner_id,free_course_ref,component_ref,is_completed,activity_state,completed_at,status)
          SELECT 1,'B',id,true,'reading_viewed',NULL,'active' FROM curriculum.free_programme_components WHERE free_module_id='WB' ''')
        self.sql("INSERT INTO \"Learner\".learner_progress_entries VALUES (1,1,NULL,NULL,3600,true,NULL)")
        self.sql("INSERT INTO \"Learner\".certificate_templates VALUES (1,'progress-achievement')")
        self.sql('''INSERT INTO "Learner".learner_certificates VALUES
          (1,'SYNTHETIC-CERT','commercial',1,1,1,'issued',100,'{"trackableTotal":4,"trackableDone":4}',
           '2020-01-01T00:00:00Z','', '11111111-1111-1111-1111-111111111111','free:A','Synthetic course')''')
        self.source=SimpleNamespace(pk=1001,learner_type='commercial',username='Synthetic learner')

    def progress(self,source=None,course='A'):
        return certificate_progress.free_course_progress(source or self.source,'free:'+course)

    def test_real_batched_and_unbatched_selector_maps_positive_and_zero(self):
        for batching in ('true','false'):
            with self.subTest(batching=batching),patch.dict(os.environ,{'CURRICULUM_BATCHED_READS':batching}):
                courses,weeks,components=view._scoped_rows(['A'])
                self.assertEqual(set(courses),{'A'})
                detail=view._course_detail('A',courses['A'],weeks,components,view._completed_refs(1,['A']))
                activities={a['componentId']:a for w in detail['weeks'] for a in w['activities']}
                self.assertEqual(activities['READ']['expectedOtjh'],1)
                self.assertEqual(activities['OPTIONAL']['expectedOtjh'],0)
                self.assertTrue(activities['READ']['completed'])
                self.assertFalse(activities['QUIZ']['completed'])

    def test_required_optional_quiz_and_exact_certificate_gate(self):
        result=self.progress()
        self.assertEqual((result['trackableDone'],result['trackableTotal'],result['progressPercent']),(3,4,75))
        with patch.object(certificates,'_load_source',return_value=self.source):
            self.assertFalse(certificates._module_eligibility('commercial',1001,'free:A',{'minimumProgress':80})['eligible'])
            self.sql("UPDATE \"Learner\".learner_free_course_progress SET is_completed=true,activity_state='completed' WHERE component_ref='QUIZ'")
            self.assertTrue(certificates._module_eligibility('commercial',1001,'free:A',{'minimumProgress':80})['eligible'])
        self.assertEqual(self.progress()['trackableTotal'],4)

    def test_new_viewed_reading_requires_confirmation_and_does_not_inherit_history(self):
        self.sql("INSERT INTO \"Learner\".learner_free_course_progress(learner_id,free_course_ref,component_ref,is_completed,activity_state,status) VALUES(2,'A','READ',false,'reading_viewed','active')")
        source=SimpleNamespace(pk=1002,learner_type='commercial')
        self.assertEqual(self.progress(source)['trackableDone'],0)
        self.sql("UPDATE \"Learner\".learner_free_course_progress SET is_completed=true,activity_state='completed' WHERE learner_id=2 AND component_ref='READ'")
        self.assertEqual(self.progress(source)['trackableDone'],1)
        self.assertEqual(self.progress()['trackableDone'],3)

    def test_assignment_and_role_ownership_are_real_database_scoped(self):
        from .models import LearnerProfile
        apprentice=SimpleNamespace(pk=1003,learner_type='apprenticeship')
        self.assertEqual(self.progress(apprentice)['trackableDone'],0)
        with self.assertRaises(ValueError): self.progress(apprentice,'B')
        with self.assertRaises(LearnerProfile.DoesNotExist):
            self.progress(SimpleNamespace(pk=1001,learner_type='apprenticeship'))

    def test_zero_only_course_remains_ineligible_without_fallback(self):
        self.assertEqual((self.progress(course='B')['trackableDone'],self.progress(course='B')['trackableTotal']),(0,0))

    def test_unavailable_required_content_remains_required_and_archived_content_is_excluded(self):
        self.sql("UPDATE curriculum.free_programme_components SET settings_json='{}' WHERE id='QUIZ'")
        self.assertEqual(self.progress()['trackableTotal'],4)
        self.sql("UPDATE curriculum.free_programme_components SET deleted_at='2020-01-01' WHERE id='AUDIO'")
        self.assertEqual((self.progress()['trackableDone'],self.progress()['trackableTotal']),(2,3))

    def test_reads_preserve_159_historical_controls_dates_hours_and_issued_certificates(self):
        tables=['"Learner".learner_free_course_progress','"Learner".learner_progress_entries',
                '"Learner".learner_certificates']
        def fingerprints():
            return [self.sql("SELECT count(*),md5(string_agg(md5(to_jsonb(t)::text),'' ORDER BY id)) FROM "+table+' t') for table in tables]
        before=fingerprints()
        hours=accepted_activity_seconds(1,['A'])
        self.assertEqual(sum(hours.values()),10800)
        for _ in range(2): self.progress()
        with connections['enrolment'].cursor() as cursor:
            self.assertEqual(certificates._issued_certificate(cursor,'commercial',1,module_ref='free:A')[0],1)
            self.assertIsNone(certificates._issued_certificate(cursor,'commercial',2,module_ref='free:A'))
        self.assertEqual(hours,accepted_activity_seconds(1,['A']))
        self.assertEqual(before,fingerprints())
        self.assertEqual(self.sql("SELECT count(*) FROM \"Learner\".learner_free_course_progress WHERE free_course_ref='B' AND is_completed AND activity_state='reading_viewed' AND completed_at IS NULL")[0][0],159)

    def _complete(self, learner_id=2, course_id='A', component_id='READ'):
        with free_course_attempts.active_learner_write(learner_id) as cursor:
            free_course_attempts.require_active_component(
                cursor, learner_id, course_id, component_id,
            )
            return save_completion(
                learner_id, component_id, course_id, '2026-11-29T10:00:00Z',
            )

    def test_transactional_completion_is_idempotent_and_main_ledger_neutral(self):
        before=self.sql('SELECT count(*),sum(actual_seconds) FROM "Learner".learner_progress_entries')[0]
        self.assertEqual(accepted_activity_seconds(2,['A']),{})
        self.assertTrue(self._complete())
        self.assertTrue(self._complete())
        self.assertEqual(accepted_activity_seconds(2,['A']),{('A','READ'):3600})
        self.assertEqual(self.sql('SELECT count(*),sum(actual_seconds) FROM "Learner".learner_progress_entries')[0],before)
        self.assertEqual(self.sql('SELECT count(*) FROM "Learner".learner_free_course_progress WHERE learner_id=2 AND component_ref=\'READ\'')[0][0],1)

    def test_completion_retry_preserves_historical_seconds(self):
        self._complete()
        self.sql('''UPDATE "Learner".learner_free_course_progress
            SET historical_actual_seconds=17590 WHERE learner_id=2 AND component_ref='READ' ''')
        before = self.sql('SELECT count(*),sum(actual_seconds) FROM "Learner".learner_progress_entries')
        self._complete()
        self._complete()
        self.assertEqual(accepted_activity_seconds(2, ['A']), {('A', 'READ'): 17590})
        self.assertEqual(self.sql('SELECT count(*),sum(actual_seconds) FROM "Learner".learner_progress_entries'), before)

    def test_concurrent_completion_counts_expected_hours_once(self):
        def worker():
            connections.close_all()
            try:
                return self._complete()
            finally:
                connections.close_all()
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes=list(pool.map(lambda _value: worker(), range(2)))
        self.assertEqual(outcomes,[True,True])
        self.assertEqual(accepted_activity_seconds(2,['A']),{('A','READ'):3600})

    def test_assignment_and_course_ownership_are_rechecked_in_transaction(self):
        with self.assertRaises(LookupError):
            self._complete(2,'B','H1')
        with self.assertRaises(LookupError):
            self._complete(999,'A','READ')
        self.assertEqual(self.sql('SELECT count(*) FROM "Learner".learner_free_course_progress WHERE learner_id=2')[0][0],0)

    def test_failed_and_passed_quiz_attempts_only_write_attempts_and_progress(self):
        before=self.sql('SELECT count(*),sum(actual_seconds) FROM "Learner".learner_progress_entries')[0]
        quiz={'id':999,'questions':[]}
        failed_id=str(uuid4())
        failed={'componentId':'QUIZ','grade':40,'passed':False,'passingGrade':80,'breakdown':[]}
        self.assertFalse(free_course_attempts.save(2,'A','QUIZ',failed_id,quiz,{},failed)['passed'])
        self.assertEqual(self.sql('SELECT count(*) FROM "Learner".learner_free_course_progress WHERE learner_id=2')[0][0],0)
        passed_id=str(uuid4())
        passed={**failed,'grade':100,'passed':True}
        saved=free_course_attempts.save(2,'A','QUIZ',passed_id,quiz,{},passed)
        self.assertTrue(saved['passed'])
        self.assertEqual(free_course_attempts.save(2,'A','QUIZ',passed_id,quiz,{},passed),saved)
        self.assertEqual(self.sql('SELECT count(*) FROM "Learner".subject_activity_attempts WHERE learner_id=2')[0][0],2)
        self.assertEqual(accepted_activity_seconds(2,['A']),{('A','QUIZ'):3600})
        self.assertEqual(self.sql('SELECT count(*),sum(actual_seconds) FROM "Learner".learner_progress_entries')[0],before)

    def test_outer_transaction_rollback_removes_completion(self):
        with self.assertRaisesRegex(RuntimeError,'rollback'), \
                free_course_attempts.active_learner_write(2) as cursor:
            free_course_attempts.require_active_component(cursor,2,'A','VIDEO')
            self.assertTrue(save_completion(2,'VIDEO','A','2026-11-29T10:00:00Z'))
            raise RuntimeError('rollback')
        self.assertEqual(self.sql("SELECT count(*) FROM \"Learner\".learner_free_course_progress WHERE learner_id=2 AND component_ref='VIDEO'")[0][0],0)
