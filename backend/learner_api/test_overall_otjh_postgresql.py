"""Historical monthly-credit constraints in the verified disposable local cluster."""
import importlib
import json
from types import SimpleNamespace

from django.db import connections, DatabaseError, transaction

from . import test_free_course_credits_postgresql as fixtures
from .overall_otjh import read_overall
from .free_course_credits import CreditConflict
from .credit_identity import IDENTITY_NAMESPACE, IDENTITY_RELATION, source_identity_keys

CLUSTER_DIRECTORY = None
HISTORICAL_POLICY = '00000000-0000-0000-0000-000000000003'


class HistoricalOverallCreditTests(fixtures.FreeCourseCreditTests):
    @classmethod
    def setUpClass(cls):
        fixtures.CLUSTER_DIRECTORY = CLUSTER_DIRECTORY
        super().setUpClass()
        migration = importlib.import_module('learner_api.migrations.0045_free_course_credit_reporting')
        with connections['enrolment'].cursor() as cursor:
            migration.install(None, SimpleNamespace(connection=connections['enrolment'], execute=cursor.execute))

    def setUp(self):
        super().setUp()
        self.sql('''INSERT INTO curriculum.free_course_credit_policy_versions VALUES
          (%s,'A',2,'historical','historical_import','exact historical evidence','{}','{"reviewed_owner_ids":["419"]}',
           'staff:synthetic',now(),'OTJ-FC-HISTORICAL-20261212-01')''', [HISTORICAL_POLICY])

    def historical_payload(self, **changes):
        payload = self.payload(policy_version_id=HISTORICAL_POLICY,
                               reporting_allocations=[dict(month='2025-10', seconds=2160), dict(month='2025-11', seconds=6000)])
        payload.update(changes)
        return payload

    def test_policy_requires_original_months(self):
        with self.assertRaises(DatabaseError):
            self.command(payload=self.payload(policy_version_id=HISTORICAL_POLICY))
        self.assertEqual(self.sql('SELECT count(*) FROM "Learner".free_course_credits'), [(0,)])

    def test_original_months_and_programme_boundary_survive_import(self):
        protected = self.sql('SELECT id,actual_seconds,accepted,reporting_month FROM "Learner".learner_progress_entries ORDER BY id')
        self.command(payload=self.historical_payload())
        result = read_overall({'id': 419}, records=[
            dict(id=900, learner_id=419, accepted=True, actual_seconds=7200, reporting_month='2026-10'),
            dict(id=693136, learner_id=419, accepted=True, actual_seconds=8160, reporting_month='2026-10', free_course_ref='A', free_component_ref='A1')])
        self.assertEqual(result['status'], 'ready')
        self.assertEqual(result['known_actual_seconds'], '15360')
        self.assertEqual(result['programme_actual_hours'], 2)
        self.assertEqual([(r['month'], r['known_actual_seconds']) for r in result['months']],
                         [('2025-10', '2160'), ('2025-11', '6000'), ('2026-10', '7200')])
        self.assertEqual(self.sql('SELECT id,actual_seconds,accepted,reporting_month FROM "Learner".learner_progress_entries ORDER BY id'), protected)

    def test_duration_correction_requires_consistent_audited_allocations(self):
        self.command(payload=self.historical_payload())
        with self.assertRaises(ValueError):
            self.command('correct', 1, dict(actual_seconds=9000))
        self.assertEqual(self.total(), 8160)
        self.command('correct', 1, dict(actual_seconds=9000, reporting_allocations=[dict(month='2025-10', seconds=3000), dict(month='2025-11', seconds=6000)]))
        self.assertEqual(self.total(), 9000)
        stored = self.sql('SELECT after_state->\'reporting_allocations\' FROM "Learner".free_course_credit_revisions WHERE operation=\'correct\'')[0][0]
        self.assertEqual(json.loads(stored) if isinstance(stored, str) else stored,
                         [dict(month='2025-10', seconds=3000), dict(month='2025-11', seconds=6000)])

    def test_month_changes_cannot_bypass_exact_audit(self):
        self.command(payload=self.historical_payload())
        with self.assertRaises(DatabaseError), transaction.atomic(using='enrolment'):
            self.sql('''UPDATE "Learner".free_course_credits SET version=version+1,
              reporting_allocations='[{"month":"2026-12","seconds":8160}]' ''')
        self.assertEqual(self.sql('SELECT reporting_allocations->0->>\'month\' FROM "Learner".free_course_credits'), [('2025-10',)])

    def test_database_rejects_duplicate_month_null_and_mismatched_total(self):
        for parts in ([dict(month='2025-11', seconds=4080)] * 2,
                      [dict(month=None, seconds=8160)], [dict(month='2025-11', seconds=None)],
                      [dict(month='2025-11', seconds=8159)], [dict(month='2025-13', seconds=8160)]):
            self.assertEqual(self.sql('SELECT "Learner".free_credit_allocations_valid(%s::jsonb,8160)', [json.dumps(parts)]), [(False,)])

    def test_historical_credit_is_preserved_after_course_unassignment(self):
        self.command(payload=self.historical_payload())
        self.sql('DELETE FROM "Learner".learner_free_course_historical_activities WHERE assignment_id=1')
        self.sql('DELETE FROM "Learner".learner_free_courses WHERE id=1')
        self.assertEqual(read_overall({'id': 419}, records=[])['known_actual_seconds'], '8160')

    def test_unreviewed_policy_scope_is_partial_even_with_known_credit(self):
        self.command(payload=self.historical_payload())
        self.sql('''INSERT INTO curriculum.free_course_credit_policy_versions VALUES
          ('00000000-0000-0000-0000-000000000004','A',3,'historical','historical_import',
           'exact historical evidence','{}','{}','staff:synthetic',now(),'test-unreviewed')''')
        result = read_overall({'id': 419}, records=[])
        self.assertEqual(result['status'], 'partial')
        self.assertIsNone(result['actual_hours'])
        self.assertEqual(result['known_actual_seconds'], '8160')

    def test_database_source_alias_blocks_double_credit_after_row_remapping(self):
        record = dict(id=900, learner_id=419, accepted=True, actual_seconds=8160,
                      reporting_month='2025-11', source_system='journal', source_activity_id='original:42')
        payload = self.historical_payload()
        payload['sources'].append(dict(namespace=IDENTITY_NAMESPACE, source_relation=IDENTITY_RELATION,
            source_key=next(iter(source_identity_keys(419, record))), fingerprint='synthetic-alias-evidence',
            evidence_role='credit_identity_alias', capture_ref='synthetic-fixture'))
        self.command(payload=payload)
        with self.assertRaises(CreditConflict):
            read_overall({'id': 419}, records=[record])
        self.assertEqual(read_overall({'id': 419}, records=[])['known_actual_seconds'], '8160')

    def test_proposal_months_are_applied_only_on_approval(self):
        self.command(payload=self.historical_payload())
        proposed = self.command('propose', 1, dict(actual_seconds=9000, reporting_allocations=[dict(month='2025-11', seconds=9000)]))
        self.assertEqual(self.total(), 8160)
        self.command('approve_proposal', 1, dict(proposal_id=proposed['revision_id']))
        self.assertEqual(self.total(), 9000)
        stored = self.sql('SELECT reporting_allocations FROM "Learner".free_course_credits')[0][0]
        self.assertEqual(json.loads(stored) if isinstance(stored, str) else stored, [dict(month='2025-11', seconds=9000)])
