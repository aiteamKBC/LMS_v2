"""Isolated PostgreSQL contract tests for provisional Monthly Log reconstruction."""
import json
import os
import threading
import unittest
import uuid

import psycopg
from django.core.management.base import CommandError

from audit_api.management.commands import (
    reconstruct_provisional_monthly_logs as reconstruction,
)

PARENT_DDL = '''
CREATE SCHEMA "Learner";
CREATE TABLE "Learner".learners (
    id bigint PRIMARY KEY,
    aptem_id bigint NOT NULL,
    CONSTRAINT learners_aptem_id_uniq UNIQUE (aptem_id),
    CONSTRAINT learners_id_aptem_identity_uniq UNIQUE (id, aptem_id)
);
INSERT INTO "Learner".learners (id, aptem_id) VALUES (51, 101), (52, 102);
'''


def plan(learner_id=51, aptem_id=101, source_ref='la:1:2'):
    return {'rows': [{
        'learner_id': learner_id,
        'aptem_id': aptem_id,
        'month': '2026-08',
        'source_ref': source_ref,
        'payload': {'actual_hours': 1.25, 'ksbs': ['K1']},
        'fields': ['actual', 'ksb'],
        'formula_rule': reconstruction.FORMULA_RULE,
    }]}


class ProvisionalRowsPostgreSQLTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dsn = os.environ['LMS_ISOLATED_PG_DSN']
        cls.db = psycopg.connect(cls.dsn, autocommit=True)
        branch = cls.db.execute(
            "SELECT current_setting('neon.branch_id',true)"
        ).fetchone()[0]
        if cls.db.info.host not in {'127.0.0.1', 'localhost'} or branch:
            raise RuntimeError('Provisional-row tests require a local non-Neon PostgreSQL cluster.')

    @classmethod
    def tearDownClass(cls):
        cls.db.close()

    def setUp(self):
        self.db.execute('DROP SCHEMA IF EXISTS structured_manual_activities CASCADE')
        self.db.execute('DROP SCHEMA IF EXISTS "Learner" CASCADE')
        self.db.execute(PARENT_DDL)
        with self.db.cursor() as cursor:
            reconstruction.Command()._ensure_table(cursor)

    @staticmethod
    def _apply(cursor, rows):
        reconstruction.Command()._apply(cursor, rows, str(uuid.uuid4()))

    def test_fresh_provisioning_matches_the_validated_contract(self):
        constraints = dict(self.db.execute('''
            SELECT conname, pg_get_constraintdef(oid) || ':' || convalidated::text
              FROM pg_constraint
             WHERE conrelid='"Learner".monthly_log_provisional_rows'::regclass
        ''').fetchall())
        self.assertEqual(set(constraints), {
            'monthly_log_provisional_rows_pkey',
            'monthly_log_provisional_rows_learner_fk',
            'monthly_log_provisional_rows_identity_fk',
            'monthly_log_provisional_rows_learner_scope_uniq',
            'monthly_log_provisional_rows_aptem_id_month_source_ref_key',
        })
        self.assertEqual(
            constraints['monthly_log_provisional_rows_learner_fk'],
            'FOREIGN KEY (learner_id) REFERENCES "Learner".learners(id) ON DELETE RESTRICT:true',
        )
        self.assertEqual(
            constraints['monthly_log_provisional_rows_identity_fk'],
            'FOREIGN KEY (learner_id, aptem_id) REFERENCES "Learner".learners(id, aptem_id) ON DELETE RESTRICT:true',
        )
        indexes = {
            row[0] for row in self.db.execute('''
                SELECT indexname FROM pg_indexes
                 WHERE schemaname='Learner' AND tablename='monthly_log_provisional_rows'
            ''').fetchall()
        }
        self.assertEqual(indexes, {
            'monthly_log_provisional_rows_pkey',
            'monthly_log_provisional_rows_learner_scope_uniq',
            'monthly_log_provisional_rows_aptem_id_month_source_ref_key',
            'monthly_log_provisional_rows_learner_month_status_idx',
            'monthly_log_provisional_rows_aptem_id_month_status_idx',
        })
        self.assertIsNone(
            self.db.execute(
                "SELECT to_regclass('structured_manual_activities.monthly_log_provisional_rows')"
            ).fetchone()[0]
        )

    def test_postgresql_rejects_missing_and_mismatched_owners(self):
        statement = '''INSERT INTO "Learner".monthly_log_provisional_rows
            (run_id,learner_id,aptem_id,month,source_ref,payload,provisional_fields,
             formula_rule,created_by)
            VALUES (%s,%s,%s,'2026-08',%s,'{}','[]','test','test')'''
        with self.assertRaises(psycopg.errors.ForeignKeyViolation) as mismatch:
            self.db.execute(statement, [uuid.uuid4(), 51, 102, 'mismatch'])
        self.assertEqual(mismatch.exception.diag.constraint_name,
                         'monthly_log_provisional_rows_identity_fk')
        with self.assertRaises(psycopg.errors.ForeignKeyViolation) as missing:
            self.db.execute(statement, [uuid.uuid4(), 999, 999, 'missing'])
        self.assertIn(missing.exception.diag.constraint_name, {
            'monthly_log_provisional_rows_learner_fk',
            'monthly_log_provisional_rows_identity_fk',
        })

    def test_writer_is_idempotent_and_both_unique_scopes_prevent_duplicates(self):
        with self.db.cursor() as cursor:
            self._apply(cursor, plan())
            self._apply(cursor, plan())
        row = self.db.execute('''SELECT count(*),learner_id,aptem_id,payload->>'actual_hours'
            FROM "Learner".monthly_log_provisional_rows
            GROUP BY learner_id,aptem_id,payload->>'actual_hours' ''').fetchone()
        self.assertEqual(row, (1, 51, 101, '1.25'))
        with self.assertRaises(psycopg.errors.UniqueViolation) as duplicate:
            self.db.execute('''INSERT INTO "Learner".monthly_log_provisional_rows
                (run_id,learner_id,aptem_id,month,source_ref,payload,provisional_fields,
                 formula_rule,created_by)
                VALUES (%s,51,101,'2026-08','la:1:2','{}','[]','test','test')''',
                [uuid.uuid4()])
        self.assertIn(duplicate.exception.diag.constraint_name, {
            'monthly_log_provisional_rows_learner_scope_uniq',
            'monthly_log_provisional_rows_aptem_id_month_source_ref_key',
        })

    def test_concurrent_reconstruction_is_idempotent(self):
        barrier = threading.Barrier(2)
        errors = []

        def worker():
            try:
                with psycopg.connect(self.dsn) as db, db.cursor() as cursor:
                    barrier.wait()
                    self._apply(cursor, plan())
            except (psycopg.Error, CommandError, threading.BrokenBarrierError) as error:
                errors.append(error)

        threads = [threading.Thread(target=worker) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(10)
        self.assertFalse(errors)
        self.assertTrue(all(not thread.is_alive() for thread in threads))
        self.assertEqual(
            self.db.execute(
                'SELECT count(*) FROM "Learner".monthly_log_provisional_rows'
            ).fetchone()[0],
            1,
        )

    def test_writer_failure_rolls_back_the_transaction(self):
        with (
            self.assertRaises(CommandError),
            psycopg.connect(self.dsn) as db,
            db.cursor() as cursor,
        ):
            self._apply(cursor, plan(source_ref='valid'))
            self._apply(cursor, plan(learner_id=51, aptem_id=102, source_ref='invalid'))
        self.assertEqual(
            self.db.execute(
                'SELECT count(*) FROM "Learner".monthly_log_provisional_rows'
            ).fetchone()[0],
            0,
        )

    def test_owner_identity_change_and_deletion_are_restricted(self):
        with self.db.cursor() as cursor:
            self._apply(cursor, plan())
        with self.assertRaises(psycopg.errors.ForeignKeyViolation):
            self.db.execute('UPDATE "Learner".learners SET aptem_id=201 WHERE id=51')
        with self.assertRaises(psycopg.errors.ForeignKeyViolation):
            self.db.execute('UPDATE "Learner".learners SET id=61 WHERE id=51')
        with self.assertRaises(psycopg.errors.ForeignKeyViolation):
            self.db.execute('DELETE FROM "Learner".learners WHERE id=51')
        saved = self.db.execute('''SELECT learner_id,aptem_id,source_ref,formula_rule,
                                          provisional_fields
                                     FROM "Learner".monthly_log_provisional_rows''').fetchone()
        self.assertEqual(saved[:4], (51, 101, 'la:1:2', reconstruction.FORMULA_RULE))
        fields = json.loads(saved[4]) if isinstance(saved[4], str) else saved[4]
        self.assertEqual(fields, ['actual', 'ksb'])


if __name__ == '__main__':
    unittest.main()
