"""Opt-in PostgreSQL checks for the canonical learning identity write contract.

The suite creates its own schemas in a disposable local database.  It refuses
remote servers and the Development database so normal test discovery is safe.
"""
import os
import unittest
from urllib.parse import urlparse

import psycopg
from psycopg.rows import dict_row, tuple_row

from learner_api import lms_alias_reconciliation as reconciliation


@unittest.skipUnless(
    os.environ.get('RUN_SCHEMA_COMPAT_POSTGRES_TESTS') == '1',
    'requires an explicitly disposable local PostgreSQL database',
)
class SchemaCompatibilityPostgresTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        url = os.environ['SCHEMA_COMPAT_TEST_DATABASE_URL']
        parsed = urlparse(url)
        if parsed.hostname not in {'127.0.0.1', 'localhost', '::1'}:
            raise RuntimeError('Schema compatibility writes require a loopback server.')
        if parsed.path.lstrip('/') != 'schema_compat_test':
            raise RuntimeError('Schema compatibility writes require schema_compat_test.')
        cls.connection = psycopg.connect(url, row_factory=dict_row, autocommit=True)
        identity = cls.connection.execute(
            "SELECT current_database() AS database"
        ).fetchone()
        if identity['database'] != 'schema_compat_test':
            raise RuntimeError('Connected database is not the disposable local fixture.')
        cls._create_schema()

    @classmethod
    def tearDownClass(cls):
        cls.connection.close()
        super().tearDownClass()

    @classmethod
    def _create_schema(cls):
        cls.connection.execute('CREATE SCHEMA curriculum')
        cls.connection.execute('CREATE SCHEMA "Learner"')
        cls.connection.execute('CREATE TABLE curriculum.components (id text PRIMARY KEY)')
        cls.connection.execute('CREATE SEQUENCE "Learner".learner_progress_entries_id_seq')
        cls.connection.execute('''CREATE TABLE "Learner".learner_progress_entries (
            id bigint PRIMARY KEY,
            learner_id bigint NOT NULL,
            entry_order integer NOT NULL,
            kind text NOT NULL,
            module_ref text,
            module_title text,
            component_ref text,
            component_title text,
            component_type text,
            quiz_ref text,
            attempt integer,
            achieved_score numeric,
            total_score numeric,
            passed boolean,
            programme_id text,
            source_system text NOT NULL,
            source_activity_id text NOT NULL,
            canonical_activity_key text NOT NULL,
            activity_status text,
            accepted boolean NOT NULL,
            actual_seconds bigint,
            actual_basis text,
            reporting_month varchar NOT NULL,
            source_payload jsonb NOT NULL,
            sync_run_id bigint,
            curriculum_component_ref text,
            curriculum_component_fk text REFERENCES curriculum.components(id)
        )''')
        cls.connection.execute('''CREATE TABLE "Learner".learner_activity_sources (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            learner_id bigint NOT NULL,
            programme_id text,
            source_system text NOT NULL,
            source_activity_id text NOT NULL,
            canonical_activity_key text NOT NULL,
            activity_type text NOT NULL,
            title text NOT NULL,
            activity_status text,
            completed boolean NOT NULL,
            accepted boolean NOT NULL,
            actual_seconds bigint,
            actual_basis text,
            source_payload jsonb NOT NULL,
            source_updated_at timestamptz,
            sync_run_id bigint,
            canonical_progress_id bigint REFERENCES "Learner".learner_progress_entries(id),
            source_fingerprint text NOT NULL,
            curriculum_component_ref text,
            source_course_ref text,
            source_catalog_activity_id text,
            deleted_at timestamptz
        )''')
        cls.connection.execute('''CREATE UNIQUE INDEX learner_activity_sources_identity
            ON "Learner".learner_activity_sources
            (learner_id,source_system,source_activity_id) WHERE deleted_at IS NULL''')

    def setUp(self):
        self.connection.execute('''TRUNCATE "Learner".learner_activity_sources,
            "Learner".learner_progress_entries RESTART IDENTITY''')

    @staticmethod
    def _action():
        return {
            'learner_id': 101,
            'enrolment_id': 202,
            'aptem_id': 303,
            'programme_id': 'programme-1',
            'activity_type': 'material',
            'source_activity_id': 'material:activity-1',
            'source_activity_title': 'Historical activity',
            'activity_status': 'completed',
            'canonical_activity_key': 'lms:material:activity-1',
            'candidate_kind': 'material',
            'source_course_ref': 'course-1',
            'source_course_title': 'Historical course',
            'source_catalog_activity_id': 'activity-1',
            'source_learner_ids': [303],
            'completion_signals': ['result-completed'],
            'curriculum_module_ref': 'module-1',
            'curriculum_component_ref': 'retired-component-1',
            'source_updated_at': None,
        }

    def test_current_schema_has_no_retired_identity_columns(self):
        rows = self.connection.execute('''SELECT table_name,column_name
            FROM information_schema.columns
            WHERE table_schema='Learner'
              AND table_name IN ('learner_progress_entries','learner_activity_sources')
              AND column_name IN ('enrolment_id','aptem_id')''').fetchall()
        self.assertEqual(rows, [])

    def test_canonical_write_preserves_lineage_and_is_idempotent(self):
        action = self._action()
        with self.connection.transaction():
            with self.connection.cursor(row_factory=tuple_row) as cursor:
                progress_id = reconciliation._insert_progress_entry(cursor, action, 1, 404)
                created = reconciliation._insert_activity_source(
                    cursor, action, progress_id, action['canonical_activity_key'], 404
                )
                duplicate = reconciliation._insert_activity_source(
                    cursor, action, progress_id, action['canonical_activity_key'], 404
                )
        self.assertTrue(created)
        self.assertFalse(duplicate)
        progress = self.connection.execute('''SELECT learner_id,programme_id,
            source_activity_id,canonical_activity_key,curriculum_component_ref,
            curriculum_component_fk,source_payload
            FROM "Learner".learner_progress_entries''').fetchone()
        source = self.connection.execute('''SELECT learner_id,programme_id,
            source_activity_id,canonical_activity_key,canonical_progress_id,source_payload
            FROM "Learner".learner_activity_sources''').fetchone()
        self.assertEqual(progress['learner_id'], 101)
        self.assertEqual(progress['programme_id'], 'programme-1')
        self.assertEqual(progress['source_activity_id'], 'material:activity-1')
        self.assertEqual(progress['canonical_activity_key'], 'lms:material:activity-1')
        self.assertEqual(progress['curriculum_component_ref'], 'retired-component-1')
        self.assertIsNone(progress['curriculum_component_fk'])
        self.assertEqual(source['canonical_progress_id'], progress_id)
        for row in (progress, source):
            self.assertEqual(row['source_payload']['identity_lineage'], {
                'canonical_learner_id': 101,
                'account_enrolment_id': 202,
                'aptem_id': 303,
            })

    def test_failed_write_rolls_back_progress_and_source_together(self):
        action = self._action()
        with self.assertRaises(RuntimeError):
            with self.connection.transaction():
                with self.connection.cursor(row_factory=tuple_row) as cursor:
                    progress_id = reconciliation._insert_progress_entry(cursor, action, 1, 505)
                    reconciliation._insert_activity_source(
                        cursor, action, progress_id, action['canonical_activity_key'], 505
                    )
                    raise RuntimeError('force transaction rollback')
        progress_count = self.connection.execute(
            'SELECT count(*) AS count FROM "Learner".learner_progress_entries'
        ).fetchone()['count']
        source_count = self.connection.execute(
            'SELECT count(*) AS count FROM "Learner".learner_activity_sources'
        ).fetchone()['count']
        self.assertEqual((progress_count, source_count), (0, 0))


if __name__ == '__main__':
    unittest.main()
