"""Opt-in SELECT-only compatibility checks against the existing Dev schema.

Run only through validate_overall_otjh_readonly.py. No fixtures, DDL, seed,
commands, test database creation, migrations or application startup hooks.
"""
from decimal import Decimal
import unittest

from django.db import connections
from .canonical_learning import overall_facts_for
from .overall_otjh import read_overall


class ExistingSchemaOverallTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        with connections['enrolment'].cursor() as cursor:
            cursor.execute("SELECT current_database(),current_setting('neon.branch_id',true),current_setting('transaction_read_only')")
            if cursor.fetchone() != ('neondb', 'br-raspy-sky-abvs8lq9', 'on'):
                raise RuntimeError('Only attested read-only Dev is permitted')
            cursor.execute('''SELECT DISTINCT learner_id FROM "Learner".learner_progress_entries
                WHERE free_course_ref IS NOT NULL AND accepted AND deleted_at IS NULL
                ORDER BY learner_id LIMIT 3''')
            cls.owners = [row[0] for row in cursor.fetchall()]
            if not cls.owners:
                raise RuntimeError('Existing Free Course ledger sample required')

    def test_no_credit_tables_or_credit_migrations_needed(self):
        with connections['enrolment'].cursor() as cursor:
            for name in ('"Learner".free_course_credits', '"Learner".free_course_credit_sources',
                         '"Learner".free_course_credit_revisions', 'curriculum.free_course_credit_policy_versions'):
                cursor.execute('SELECT to_regclass(%s)', [name])
                self.assertIsNone(cursor.fetchone()[0])
            cursor.execute("SELECT count(*) FROM public.django_migrations WHERE app='learner_api' AND name ~ '^004[4-7]_'")
            self.assertEqual(cursor.fetchone()[0], 0)

    def test_loader_reads_existing_columns_and_preserves_owner_scope(self):
        for ident in self.owners:
            records, coverage = overall_facts_for({'id': ident})
            self.assertTrue(records)
            self.assertTrue(all(record['learner_id'] == ident for record in records))
            self.assertEqual(set(coverage), {'unrepresented_sources', 'unrepresented_completions'})
            self.assertTrue(all(value >= 0 for value in coverage.values()))

    def test_reader_executes_without_schema_changes_and_bounds_known_total(self):
        # Same materialized facts for the bound; live background writes cannot
        # create a false mismatch between two independent statements.
        for ident in self.owners:
            records, _ = overall_facts_for({'id': ident})
            result = read_overall({'id': ident}, records=records)
            self.assertIn(result['status'], ('ready', 'partial'))
            stored = sum((Decimal(str(row['actual_seconds'])) for row in records
                          if row['accepted'] and row['actual_seconds'] is not None), Decimal(0))
            self.assertLessEqual(Decimal(result['known_actual_seconds']), stored)
            allocated = sum((Decimal(row['known_actual_seconds']) for row in result['months']), Decimal(0))
            self.assertEqual(allocated + Decimal(result['unattributed_programme_seconds'])
                             + Decimal(result['unattributed_free_course_seconds']), Decimal(result['known_actual_seconds']))
            if result['status'] == 'partial':
                self.assertIsNone(result['actual_hours'])
                self.assertTrue(result['issues'])

    def test_complete_read_path_is_select_only(self):
        for ident in self.owners:
            statements = []
            def select_only(execute, sql, params, many, context):
                if not sql.lstrip().upper().startswith(('SELECT ', 'WITH ')):
                    raise AssertionError('Unexpected non-read statement')
                statements.append(sql)
                return execute(sql, params, many, context)
            with connections['enrolment'].execute_wrapper(select_only):
                result = read_overall({'id': ident})
            self.assertEqual(len(statements), 1)
            self.assertEqual(result['coverage'], 'existing_canonical_ledger')
