"""Storage-contract tests for the provisional Monthly Logs reconstruction."""
from pathlib import Path
from unittest.mock import MagicMock

from django.core.management.base import CommandError
from django.test import SimpleTestCase

from audit_api.management.commands import (
    reconstruct_provisional_monthly_logs as reconstruction,
)


class ReconstructionStorageTests(SimpleTestCase):
    def test_writer_and_provisioning_use_only_the_learner_relation(self):
        cursor = MagicMock()
        reconstruction.Command()._ensure_table(cursor)
        sql = '\n'.join(call.args[0] for call in cursor.execute.call_args_list)

        self.assertEqual(reconstruction.TABLE, '"Learner".monthly_log_provisional_rows')
        self.assertIn('CREATE TABLE IF NOT EXISTS "Learner".monthly_log_provisional_rows', sql)
        self.assertIn('learner_id bigint NOT NULL', sql)
        self.assertIn('REFERENCES "Learner".learners(id) ON DELETE RESTRICT', sql)
        self.assertIn('monthly_log_provisional_rows_identity_fk', sql)
        self.assertIn(
            'REFERENCES "Learner".learners(id, aptem_id) ON DELETE RESTRICT', sql
        )
        self.assertIn('UNIQUE (learner_id, month, source_ref)', sql)
        self.assertIn('monthly_log_provisional_rows_learner_month_status_idx', sql)
        self.assertIn('monthly_log_provisional_rows_aptem_id_month_status_idx', sql)
        self.assertNotIn('structured_manual_activities.monthly_log_provisional_rows', sql)
        self.assertNotIn('monthly_log_provisional_lookup', sql)

    def test_upsert_uses_only_the_learner_relation(self):
        cursor = MagicMock()
        cursor.fetchone.return_value = (51, 101)
        cursor.rowcount = 1
        plan = {'rows': [{
            'learner_id': 51,
            'aptem_id': 101,
            'month': '2026-08',
            'source_ref': 'la:1:2',
            'payload': {'actual_hours': 1},
            'fields': ['actual'],
            'formula_rule': 'test-rule',
        }]}

        reconstruction.Command()._apply(cursor, plan, '00000000-0000-0000-0000-000000000001')
        sql = cursor.execute.call_args.args[0]
        all_sql = '\n'.join(call.args[0] for call in cursor.execute.call_args_list)

        self.assertIn('INSERT INTO "Learner".monthly_log_provisional_rows', sql)
        self.assertIn('pg_advisory_xact_lock', all_sql)
        self.assertIn('ON CONFLICT (learner_id, month, source_ref)', sql)
        self.assertIn('WHERE "Learner".monthly_log_provisional_rows.aptem_id=EXCLUDED.aptem_id', sql)
        self.assertIn('"Learner".monthly_log_provisional_rows.provisional_fields', sql)
        self.assertNotIn('structured_manual_activities.monthly_log_provisional_rows', sql)

    def test_upsert_rejects_mismatched_canonical_and_aptem_identity(self):
        cursor = MagicMock()
        cursor.fetchone.return_value = (51, 999)
        plan = {'rows': [{
            'learner_id': 51, 'aptem_id': 101, 'month': '2026-08',
            'source_ref': 'la:1:2', 'payload': {}, 'fields': [], 'formula_rule': 'test-rule',
        }]}

        with self.assertRaises(CommandError):
            reconstruction.Command()._apply(
                cursor, plan, '00000000-0000-0000-0000-000000000001'
            )
        self.assertEqual(cursor.execute.call_count, 1)

    def test_learner_resolution_rejects_missing_or_ambiguous_canonical_identity(self):
        for owners in ([], [(51, 101), (52, 101)]):
            with self.subTest(owners=owners):
                cursor = MagicMock()
                cursor.fetchall.return_value = owners
                with self.assertRaises(CommandError):
                    reconstruction.Command()._learner(cursor, 101)

    def test_promotion_scripts_scope_provisional_rows_by_canonical_owner(self):
        sql_root = Path(__file__).resolve().parents[1] / 'sql'
        for name in (
            '2026-09-22_promote_monthly_log_reconstruction.sql',
            '2026-09-22_promote_safe_remaining_monthly_log_conflicts.sql',
        ):
            with self.subTest(name=name):
                sql = (sql_root / name).read_text(encoding='utf-8')
                self.assertIn('FROM "Learner".monthly_log_provisional_rows p', sql)
                self.assertIn('owner.id = p.learner_id', sql)
                self.assertIn('owner.aptem_id = p.aptem_id', sql)
                self.assertIn('p.learner_id = c.learner_id', sql)
                self.assertNotIn(
                    'FROM structured_manual_activities.monthly_log_provisional_rows', sql
                )
