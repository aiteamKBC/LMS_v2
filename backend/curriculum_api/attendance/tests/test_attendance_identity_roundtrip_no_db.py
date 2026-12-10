"""Synthetic link/unlink lifecycle with real rules/audit persisted in SQLite.

Uses the existing AST endpoint harness, so Django settings, PostgreSQL and
mail are never loaded. SQLite adapts placeholders and omits FOR UPDATE only;
this does not validate PostgreSQL locking or downstream OTJ persistence.
Run: python -B -m curriculum_api.attendance.tests.test_attendance_identity_roundtrip_no_db
"""
import copy
import json
import sqlite3
import types
import unittest
from contextlib import contextmanager
from unittest.mock import Mock, patch

from ...meetings.tests import test_session_results_no_db as harness


class IdentityRoundtripTests(unittest.TestCase):
    def setUp(self):
        self.fixture = harness.EndpointTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.ns = self.fixture.ns
        self.db = sqlite3.connect(':memory:')
        self.db.row_factory = sqlite3.Row
        self.addCleanup(self.db.close)
        self.db.executescript('''
            ATTACH DATABASE ':memory:' AS curriculum;
            CREATE TABLE curriculum.modules (module_catalogue_id TEXT PRIMARY KEY);
            INSERT INTO curriculum.modules VALUES ('M'), ('OTHER');
            CREATE TABLE curriculum.live_session_attendance_identity_rules (
                module_catalogue_id TEXT, identity_kind TEXT, identity_value TEXT,
                learner_profile_id INTEGER, canonical_email TEXT, display_name TEXT,
                active INTEGER, revision INTEGER, updated_at TEXT,
                PRIMARY KEY (module_catalogue_id, identity_kind, identity_value));
            CREATE TABLE curriculum.live_session_attendance_identity_audit (
                module_catalogue_id TEXT, identity_kind TEXT, identity_value TEXT,
                revision INTEGER, actor TEXT, before_snapshot TEXT, after_snapshot TEXT);
        ''')
        db = self.db

        class Cursor:
            def __enter__(self):
                self.cursor = db.cursor()
                return self

            def __exit__(self, *_args):
                self.cursor.close()

            def execute(self, sql, params):
                self.cursor.execute(sql.replace('%s', '?').replace(' FOR UPDATE', ''), params)

            def fetchone(self):
                return self.cursor.fetchone()

        @contextmanager
        def atomic(**_kwargs):
            with db:
                yield

        self.ns['connections'] = {'default': types.SimpleNamespace(cursor=Cursor)}
        self.ns['transaction'] = types.SimpleNamespace(atomic=atomic)
        self.ns['identity_rules'] = lambda modules: self.rules(modules[0])
        self.ns['attendance_alias_rows'] = lambda *_args: []
        self.record = {'id': 'R1', 'occurrence_id': 'O1', 'email': 'visitor@example.test',
                       'display_name': 'Visitor', 'total_attendance_seconds': 3600, 'intervals': []}
        self.records = [self.record]
        self.learner = {'learner_profile_id': 7, 'learner_email': 'student@example.test',
                        'learner_name': 'Synthetic Student'}
        reporting = types.ModuleType('learner_api.teams_attendance')
        reporting.sync_verified_teams_attendance_reporting = Mock(return_value=1)
        self.reporting = reporting.sync_verified_teams_attendance_reporting
        stub = patch.dict('sys.modules', {'learner_api.teams_attendance': reporting})
        stub.start()
        self.addCleanup(stub.stop)

    def rules(self, module='M'):
        return [dict(row) for row in self.db.execute(
            'SELECT * FROM curriculum.live_session_attendance_identity_rules WHERE module_catalogue_id=?', (module,))]

    def write(self, action='link', **extra):
        # Same writer used by coach linking and Curriculum corrections. Role
        # boundaries are separately exercised by run_unmatched_attendance_checks.
        req = self.fixture.req('staff', method='POST')
        req.body = json.dumps({'action': action, 'moduleId': 'M', 'learnerProfileId': 7,
                               'aliasEmail': self.record['email'], 'sourceRecordIds': ['R1'], **extra}).encode()
        self.ns['read'].side_effect = [
            [{'id': 'O1', 'module_catalogue_id': 'M'}], [self.learner], copy.deepcopy(self.records),
        ]
        return self.ns['link_attendance_alias'](req, 'S1', 1)

    def projection(self, occurrence='O1', module='M'):
        source = [{**copy.deepcopy(row), 'occurrence_id': occurrence} for row in self.records]
        learners = {'student@example.test': {'name': 'Synthetic Student', 'learnerProfileId': 7}}
        resolved = harness.apply_reviewed_identities(source, rules=self.rules(module), learners=learners)
        unmatched = harness.unmatched_roster([
            row for row in resolved if row.get('identityReviewRequired') or row.get('email') not in learners
        ], complete=True)
        register = harness.session_roster(learners, resolved, complete=True)
        student = next(row for row in register if row['email'] == 'student@example.test')
        return len(unmatched), student['seconds']

    def test_module_link_then_unlink_restores_review_and_preserves_evidence_and_audit(self):
        original = copy.deepcopy(self.records)
        self.assertEqual(self.projection(), (1, 0))
        linked = self.write()
        self.assertEqual(linked.status_code, 200)
        self.assertEqual(linked['scope'], 'module')
        self.assertEqual(self.projection(), (0, 3600))
        self.assertEqual(self.projection('O2'), (0, 3600))
        self.assertEqual(self.projection(module='OTHER'), (1, 0))
        unlinked = self.write('unlink', expectedRevision=1, expectedLearnerProfileId=7)
        self.assertEqual(unlinked.status_code, 200)
        self.assertEqual(self.projection(), (1, 0))
        self.assertEqual(self.projection('O2'), (1, 0))
        self.assertEqual(self.records, original)
        self.assertEqual(self.rules()[0]['active'], 0)
        snapshots = [json.loads(row[0]) for row in self.db.execute(
            'SELECT after_snapshot FROM curriculum.live_session_attendance_identity_audit ORDER BY revision')]
        self.assertEqual([row['active'] for row in snapshots], [True, False])
        self.assertEqual(self.reporting.call_count, 2)
        self.reporting.assert_called_with(module_refs=['M'])

    def test_duplicate_guest_link_is_session_only_and_unlink_restores_both_guests(self):
        self.record.update(email='', display_name='Unknown Guest')
        self.records.append({**self.record, 'id': 'R2'})
        self.assertEqual(self.projection(), (2, 0))
        linked = self.write()
        self.assertEqual(linked.status_code, 200)
        self.assertEqual(linked['scope'], 'session')
        self.assertEqual(self.projection(), (1, 3600))
        self.assertEqual(self.projection('O2'), (2, 0))
        unlinked = self.write('unlink', expectedRevision=1, expectedLearnerProfileId=7)
        self.assertEqual(unlinked.status_code, 200)
        self.assertEqual(self.projection(), (2, 0))

    def test_stale_unlink_cannot_remove_the_saved_identity(self):
        self.assertEqual(self.write().status_code, 200)
        result = self.write('unlink', expectedRevision=0, expectedLearnerProfileId=7)
        self.assertEqual(result.status_code, 409)
        self.assertEqual(self.projection(), (0, 3600))
        self.assertEqual(self.db.execute(
            'SELECT count(*) FROM curriculum.live_session_attendance_identity_audit').fetchone()[0], 1)

    def test_duplicate_link_is_idempotent_without_extra_audit(self):
        self.assertEqual(self.write().status_code, 200)
        self.assertEqual(self.write().status_code, 200)
        self.assertEqual(self.projection(), (0, 3600))
        self.assertEqual(self.rules()[0]['revision'], 1)
        self.assertEqual(self.db.execute(
            'SELECT count(*) FROM curriculum.live_session_attendance_identity_audit').fetchone()[0], 1)


if __name__ == '__main__':
    unittest.main(verbosity=2)
