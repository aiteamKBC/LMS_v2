"""Exercise the real history query and date constraint in a disposable local cluster."""
import importlib
from copy import deepcopy
from pathlib import Path
import socket
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

import psycopg
from psycopg.types.json import Jsonb

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import test_source_activity_ksbs_postgres as isolated


def run(config):
    from django.conf import settings
    from django.apps import AppConfig
    backend=Path(__file__).resolve().parents[1]
    app_names=['django.contrib.auth','django.contrib.contenttypes']+[p.parent.name for p in backend.glob('*/models.py')]
    settings.configure(SECRET_KEY='synthetic-history-tests',USE_TZ=True,TIME_ZONE='Europe/London',
        DATABASES={name:{'ENGINE':'django.db.backends.sqlite3','NAME':':memory:'} for name in ('default','enrolment')},
        INSTALLED_APPS=[AppConfig(name,importlib.import_module(name)) for name in app_names])
    from django.db.backends.base.base import BaseDatabaseWrapper
    with patch.object(BaseDatabaseWrapper, 'ensure_connection', side_effect=AssertionError('Django DB forbidden')), \
         patch.object(socket.socket, 'connect', side_effect=AssertionError('Startup network forbidden')), \
         patch.object(socket, 'getaddrinfo', side_effect=AssertionError('Startup DNS forbidden')):
        import django
        django.setup()
        from learner_api.free_course_attempts import HISTORY_SQL
    migration = importlib.import_module('learner_api.migrations.0052_verified_historical_quiz_dates')

    class HistoryTests(unittest.TestCase):
        def setUp(self):
            self.db = psycopg.connect(**config, autocommit=True)
            self.addCleanup(self.db.close)
            self.assertIsNone(self.db.execute("SELECT current_setting('neon.branch_id',true)").fetchone()[0])
            self.db.execute('DROP SCHEMA IF EXISTS "Learner" CASCADE')
            self.db.execute('''CREATE SCHEMA "Learner";
                CREATE TABLE "Learner".subject_activity_attempts (
                  id uuid PRIMARY KEY, learner_id bigint NOT NULL, free_component_ref text,
                  historical_component_ref text,source_activity_fk bigint,enrolment_id bigint,
                  aptem_id bigint,group_id bigint,activity_id bigint,monthly_target_id bigint,
                  kind text NOT NULL,passed bool,completed bool NOT NULL,score_percent numeric,
                  definition jsonb NOT NULL,source_activity_snapshot jsonb,
                  started_at timestamptz NOT NULL DEFAULT now(),submitted_at timestamptz)''')
            with self.db.transaction():
                migration.forward(None, SimpleNamespace(connection=SimpleNamespace(vendor='postgresql'), execute=self.db.execute))
            self.row = dict(id=str(uuid4()),learner_id=1,free_component_ref='COMP',kind='quiz',passed=False,
                completed=False,score_percent=20,started_at=None,submitted_at=None,
                definition={'source_system':'old_lms','historical_import':True,'historical_attempt_finalized':True},
                source_activity_snapshot={'origin':'production_old_lms_quiz_history',
                    'original_attempt':{'attempt_id':123,'status':'failed','started_at':'2024-05-01 10:00:00'}})

        def insert(self, row):
            columns=list(row)
            self.db.execute('INSERT INTO "Learner".subject_activity_attempts ('+','.join(columns)+') SELECT '
                +','.join(columns)+' FROM jsonb_populate_record(NULL::"Learner".subject_activity_attempts,%s)',[Jsonb(row)])

        def test_verified_failed_history_preserves_unknown_dates_and_original_score(self):
            self.insert(self.row)
            row=self.db.execute(HISTORY_SQL,[1,'COMP']).fetchone()
            self.assertEqual((row[1],row[2],row[3],row[4]),(20,False,False,None))
            self.assertIsNone(self.db.execute('SELECT started_at FROM "Learner".subject_activity_attempts').fetchone()[0])

        def test_historical_history_remains_owner_and_component_scoped(self):
            self.insert(self.row)
            self.assertEqual(self.db.execute(HISTORY_SQL,[2,'COMP']).fetchall(),[])
            self.assertEqual(self.db.execute(HISTORY_SQL,[1,'OTHER']).fetchall(),[])

        def test_current_attempt_still_requires_start_time(self):
            with self.assertRaises(psycopg.errors.CheckViolation):
                self.insert(dict(self.row,definition={}))

        def retained_result(self):
            row=deepcopy(self.row)
            row.update(passed=True,completed=True,score_percent=80)
            row['source_activity_snapshot']={
                'origin':'production_old_lms_quiz_history',
                'original_group_id':10,'original_activity_id':20,
                'original_attempt':{'attempt_number':2,'status':'passed'},
                'original_result_identity':{'source_format':'old_lms_raw_page',
                    'source_account_id':30,'course_id':10,'quiz_id':20},
                'original_answers':[{'question_id':1,'correct':True}],
                'original_result':{'quiz_result':{'attempt_number':2,'attempted':True,
                    'passed':True,'score':8,'maximum_score':10,
                    'answers':[{'question_id':1,'correct':True}]}}}
            return row

        def test_retained_numbered_result_needs_no_invented_id_or_dates(self):
            row=self.retained_result()
            self.insert(row)
            actual=self.db.execute(HISTORY_SQL,[1,'COMP']).fetchone()
            self.assertEqual(actual[1:5],(80,True,True,None))
            stored=self.db.execute('SELECT started_at,source_activity_snapshot FROM "Learner".subject_activity_attempts').fetchone()
            self.assertIsNone(stored[0])
            self.assertNotIn('attempt_id',stored[1]['original_attempt'])
            self.assertEqual(stored[1],row['source_activity_snapshot'])

        def test_unproved_or_conflicting_retained_result_cannot_waive_dates(self):
            for field,value in [('attempt_number',3),('attempted',False),('passed',False),
                                ('score',7),('maximum_score',0),('score','invalid'),
                                ('answers',[])]:
                row=self.retained_result()
                row['source_activity_snapshot']['original_result']['quiz_result'][field]=value
                with self.subTest(field=field,value=value),self.assertRaises(psycopg.errors.CheckViolation):
                    self.insert(row)
            for field,value in [('course_id',11),('quiz_id',21),('source_account_id',None),
                                ('source_format','unverified')]:
                row=self.retained_result()
                row['source_activity_snapshot']['original_result_identity'][field]=value
                with self.subTest(field=field),self.assertRaises(psycopg.errors.CheckViolation):
                    self.insert(row)

        def test_unfinished_or_string_flagged_import_is_not_admitted(self):
            for change in ({'historical_attempt_finalized':False},{'historical_attempt_finalized':'true'}):
                with self.subTest(change=change),self.assertRaises(psycopg.errors.CheckViolation):
                    self.insert(dict(self.row,definition=dict(self.row['definition'],**change)))

        def test_legacy_identity_or_wrong_original_outcome_cannot_waive_start_date(self):
            for change in ({'enrolment_id':4},{'source_activity_fk':5},{'passed':True,'completed':True}):
                with self.subTest(change=change),self.assertRaises(psycopg.errors.CheckViolation):
                    self.insert(dict(self.row,**change))

        def test_known_date_draft_stays_hidden_and_existing_passed_import_stays_visible(self):
            known=dict(self.row,started_at='2026-01-01T10:00:00Z',definition={'source_system':'old_lms','historical_import':True})
            self.insert(known)
            self.assertEqual(self.db.execute(HISTORY_SQL,[1,'COMP']).fetchall(),[])
            self.insert(dict(known,id=str(uuid4()),passed=True,completed=True))
            self.assertEqual(len(self.db.execute(HISTORY_SQL,[1,'COMP']).fetchall()),1)

        def test_install_is_repeatable_without_rewriting_history(self):
            self.insert(self.row)
            before=self.db.execute('SELECT to_jsonb(t) FROM "Learner".subject_activity_attempts t').fetchall()
            with self.db.transaction():
                migration.forward(None,SimpleNamespace(connection=SimpleNamespace(vendor='postgresql'),execute=self.db.execute))
            self.assertEqual(self.db.execute('SELECT to_jsonb(t) FROM "Learner".subject_activity_attempts t').fetchall(),before)

    return unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(HistoryTests)).wasSuccessful()


if __name__ == '__main__':
    isolated.run = run
    raise SystemExit(isolated.main())
