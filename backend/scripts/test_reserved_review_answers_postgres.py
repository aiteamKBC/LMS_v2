"""Test reserved answer constraints in a new verified disposable PostgreSQL cluster."""
import importlib
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import test_source_activity_ksbs_postgres as isolated


def run(config):
    migration = importlib.import_module('curriculum_api.migrations.0105_reserved_review_answer_fields')

    class ReservedAnswers(unittest.TestCase):
        def setUp(self):
            self.db = psycopg.connect(**config, autocommit=True)
            self.addCleanup(self.db.close)
            self.assertIsNone(self.db.execute("SELECT current_setting('neon.branch_id',true)").fetchone()[0])
            self.db.execute('''DROP SCHEMA IF EXISTS curriculum CASCADE; CREATE SCHEMA curriculum;
                CREATE TABLE curriculum.review_types(id text PRIMARY KEY,code text UNIQUE);
                CREATE TABLE curriculum.review_templates(id text PRIMARY KEY,review_type_id text);
                CREATE TABLE curriculum.review_instances(id text PRIMARY KEY,review_template_id text,
                    definition_snapshot jsonb,UNIQUE(id,review_template_id));
                CREATE TABLE curriculum.review_fields(id varchar(128) PRIMARY KEY,review_id text,UNIQUE(id,review_id));
                CREATE TABLE curriculum.review_instance_answers(id text PRIMARY KEY,review_instance_id text NOT NULL,
                    review_template_id text NOT NULL,field_id varchar(128) NOT NULL,answer jsonb,
                    answered_at timestamptz DEFAULT '2020-01-01',
                    CONSTRAINT ordinary_field_fk FOREIGN KEY(field_id) REFERENCES curriculum.review_fields(id),
                    CONSTRAINT ordinary_template_fk FOREIGN KEY(field_id,review_template_id) REFERENCES curriculum.review_fields(id,review_id),
                    CONSTRAINT instance_scope_fk FOREIGN KEY(review_instance_id,review_template_id) REFERENCES curriculum.review_instances(id,review_template_id));
                INSERT INTO curriculum.review_types VALUES('TYPE-MCM','mcm'),('TYPE-PR','progress_review');
                INSERT INTO curriculum.review_templates VALUES('T1','TYPE-MCM'),('T2','TYPE-PR');
                INSERT INTO curriculum.review_instances VALUES
                    ('I1','T1','{"reviewTypeCode":"mcm"}'),('I2','T2','{"reviewTypeCode":"progress_review"}'),
                    ('I3','T1','{}');
                INSERT INTO curriculum.review_fields VALUES('F1','T1'),('F2','T2');
                INSERT INTO curriculum.review_instance_answers(id,review_instance_id,review_template_id,field_id,answer)
                    VALUES('A0','I1','T1','F1','{"original":true}');''')
            self.original = self.db.execute("SELECT to_jsonb(t) FROM curriculum.review_instance_answers t WHERE id='A0'").fetchone()[0]
            with self.assertRaises(psycopg.errors.ForeignKeyViolation):
                self.insert('__mcm_agreed_targets_v1__')
            with self.db.transaction():
                migration.forward(None, SimpleNamespace(connection=SimpleNamespace(vendor='postgresql'), execute=self.db.execute))

        def insert(self, field, instance='I1', template='T1', key='A1'):
            self.db.execute('''INSERT INTO curriculum.review_instance_answers
                (id,review_instance_id,review_template_id,field_id,answer) VALUES(%s,%s,%s,%s,'[]')''',
                [key,instance,template,field])

        def test_both_reserved_keys_preserve_original_values(self):
            self.insert('__mcm_agreed_targets_v1__')
            self.insert('__mcm_previous_target_outcomes_v1__',key='A2')
            row=self.db.execute("SELECT to_jsonb(t)-'catalogue_field_id' FROM curriculum.review_instance_answers t WHERE id='A0'").fetchone()[0]
            self.assertEqual(row,self.original)
            self.assertEqual(self.db.execute('SELECT count(*) FROM curriculum.review_instance_answers WHERE catalogue_field_id IS NULL').fetchone()[0],2)

        def test_unknown_and_wrong_template_fields_rejected(self):
            for field in ('MISSING','F2','__unrecognised_system_key__'):
                with self.assertRaises(psycopg.errors.ForeignKeyViolation):self.insert(field)

        def test_reserved_fields_require_native_mcm(self):
            with self.assertRaises(psycopg.errors.CheckViolation):self.insert('__mcm_agreed_targets_v1__','I2','T2')
            self.insert('__mcm_agreed_targets_v1__','I3','T1')

        def test_reserved_fields_keep_instance_template_fk(self):
            with self.assertRaises(psycopg.errors.ForeignKeyViolation):self.insert('__mcm_agreed_targets_v1__','I1','T2')
            with self.assertRaises(psycopg.errors.ForeignKeyViolation):self.insert('__mcm_agreed_targets_v1__','MISSING','T1')

        def test_catalogue_field_deletion_and_reparenting_stay_restricted(self):
            restricted=(psycopg.errors.ForeignKeyViolation,psycopg.errors.RestrictViolation)
            with self.assertRaises(restricted):self.db.execute("DELETE FROM curriculum.review_fields WHERE id='F1'")
            with self.assertRaises(restricted):self.db.execute("UPDATE curriculum.review_fields SET review_id='T2' WHERE id='F1'")

        def test_generated_route_cannot_be_supplied_to_bypass_fk(self):
            with self.assertRaises(psycopg.errors.GeneratedAlways):
                self.db.execute("INSERT INTO curriculum.review_instance_answers VALUES('BAD','I1','T1','MISSING','[]',now(),NULL)")

        def test_partial_batch_rolls_back(self):
            with self.assertRaises(psycopg.errors.ForeignKeyViolation):
                with self.db.transaction():
                    self.insert('__mcm_agreed_targets_v1__')
                    self.insert('MISSING',key='A2')
            self.assertEqual(self.db.execute('SELECT count(*) FROM curriculum.review_instance_answers').fetchone()[0],1)

    result=unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(ReservedAnswers))
    return result.wasSuccessful()


if __name__ == '__main__':
    isolated.run=run
    raise SystemExit(isolated.main())
