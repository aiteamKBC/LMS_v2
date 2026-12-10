"""Maintenance compatibility on a verified disposable PostgreSQL cluster.

Exercise actual readers and writers with current columns and synthetic records;
never invoke a maintenance CLI, Django startup, or external evidence service.
"""
import ast
from datetime import date, datetime, timezone
import os
from pathlib import Path
import re
import unittest
from unittest.mock import patch

from psycopg.types.json import Jsonb

from scripts import test_legacy_recovery_current_postgres as fixtures
from scripts import apply_additional_hours_approved_candidates as additional
from scripts import reconcile_11_closure_exception as closure
from scripts import reconcile_legacy_learning as learning
from scripts import repair_legacy_course_catalogue as catalogue
from scripts import correct_sharon_exact_cross_source as exact
from scripts import correct_sharon_run1266_duplicates as duplicates
from scripts import correct_sharon_nicholas_duplicates as selected


@unittest.skipUnless(os.environ.get('RUN_LEGACY_ACTUAL_LINK_TESTS') == '1',
                     'requires a verified disposable local PostgreSQL cluster')
class MaintenanceCurrentIdentityPostgresTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.CurrentRecoveryPostgresTests.setUpClass.__func__(cls)

    @classmethod
    def tearDownClass(cls):
        fixtures.CurrentRecoveryPostgresTests.tearDownClass.__func__(cls)

    def setUp(self):
        fixtures.CurrentRecoveryPostgresTests.setUp(self)
        self.owner = {'id': 1, 'programme_id': None}
        self.run = self.db.execute('''INSERT INTO "Learner".activity_sync_runs(run_key,run_kind,status)
            VALUES('synthetic-maintenance','synthetic','running') RETURNING id''').fetchone()['id']

    def tearDown(self):
        fixtures.CurrentRecoveryPostgresTests.tearDown(self)

    def insert(self, table, values):
        return additional.insert_row(self.db.cursor(), table, values)

    def progress(self, owner=1, seconds=1800):
        return self.insert('learner_progress_entries', {
            'learner_id': owner, 'entry_order': 1, 'kind': 'reading', 'component_title': 'Synthetic activity',
            'source_system': 'aptem', 'activity_status': 'Accepted', 'accepted': True,
            'actual_seconds': seconds, 'canonical_activity_key': f'synthetic:{owner}', 'source_payload': Jsonb({})})

    def assert_pair(self, seconds, owner=1):
        rows = self.db.execute('''SELECT p.learner_id,p.actual_seconds,s.actual_seconds AS source_seconds,
            s.learner_id AS source_owner,p.id,s.canonical_progress_id
            FROM "Learner".learner_progress_entries p
            JOIN "Learner".learner_activity_sources s ON s.canonical_progress_id=p.id''').fetchall()
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual((row['learner_id'], row['source_owner']), (owner, owner))
        self.assertEqual((row['actual_seconds'], row['source_seconds']), (seconds, seconds))
        self.assertEqual(row['id'], row['canonical_progress_id'])

    def test_additional_sql_keeps_owner_seconds_month_and_other_learner(self):
        other = self.progress(owner=2, seconds=900)
        additional.create_one(self.db.cursor(), {'eid': 40001, 'aid': 70001},
            {'evidence_name': 'Synthetic evidence', 'component_name': 'Synthetic activity',
             'evidence_raw': {'LearnerId': 70001}, 'ksb_codes': []},
            {'owner': self.owner, 'minutes': 30, 'day': date(2026, 1, 15)}, self.run)
        self.assert_pair(1800)
        self.assertEqual(self.db.execute('''SELECT actual_seconds FROM "Learner".learner_progress_entries
            WHERE id=%s''', [other]).fetchone()['actual_seconds'], 900)
        row = self.db.execute('''SELECT reporting_month,source_payload FROM "Learner".learner_activity_sources''').fetchone()
        self.assertEqual(row['reporting_month'], '2026-01')
        self.assertEqual(row['source_payload']['LearnerId'], 70001)

    def test_closure_dictionary_writes_preserve_segment_hours_and_owner(self):
        segment = {'start': '2026-01-15T10:00:00+00:00', 'end': '2026-01-15T11:00:00+00:00',
                   'month': '2026-01', 'seconds': 3600}
        closure.write_item(self.db.cursor(), {}, {'aid': 70001, 'eid': 40001,
            'day': date(2026, 1, 15), 'operation': 'new_progress', 'segments': [segment],
            'evidence': {'evidence_name': 'Synthetic evidence'}}, self.owner, self.run, 1)
        self.assert_pair(3600)
        self.assertEqual(self.db.execute('''SELECT learner_id,actual_seconds
            FROM "Learner".learner_activity_reporting_segments''').fetchall(),
            [{'learner_id': 1, 'actual_seconds': 3600}])

    def test_literal_activity_inserts_prepare_against_current_schema(self):
        # EXPLAIN checks real column/type and placeholder contracts without
        # executing any historical maintenance command or changing records.
        checked = 0
        for path in Path(__file__).parent.glob('*.py'):
            if path.name.startswith('test_'):
                continue
            for node in ast.walk(ast.parse(path.read_text(encoding='utf-8-sig'))):
                if not isinstance(node, ast.Constant) or not isinstance(node.value, str):
                    continue
                query = node.value
                if not re.match(r'\s*INSERT INTO "Learner"\.(learner_activity_sources|learner_progress_entries)\s*\(', query):
                    continue
                if '{}' in query:  # Composed identifier inserts are exercised above.
                    continue
                with self.subTest(script=path.name, line=node.lineno):
                    self.db.execute('EXPLAIN ' + query, [None] * query.count('%s')).fetchall()
                checked += 1
        self.assertGreaterEqual(checked, 7)
        self.assertEqual(self.db.execute('SELECT count(*) AS n FROM "Learner".learner_progress_entries').fetchone()['n'], 0)

    def test_historical_reconciliation_period_reads_use_canonical_learner_dates(self):
        names = (
            'apply_additional_hours_approved_candidates.py',
            'apply_femi_commercial_intelligence_write.py',
            'apply_remaining_80_additional.py',
            'reconcile_11_closure_exception.py',
            'reconcile_additional_hours_social_media.py',
            'reconcile_current_20_evidence.py',
            'reconcile_femi_commercial_intelligence_dryrun.py',
            'reconcile_old_lms_missing_ssot.py',
            'reconcile_sharon_ai_group.py',
            'reconcile_social_media_groups.py',
            'redistribute_54_activity_timestamps.py',
        )
        checked = 0
        for name in names:
            path = Path(__file__).with_name(name)
            queries = [
                node.value
                for node in ast.walk(ast.parse(path.read_text(encoding='utf-8-sig')))
                if isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and re.match(r'\s*SELECT\b', node.value, re.IGNORECASE)
                and 'learner_start_date AS start_date' in node.value
                and 'learner_end_date AS end_date' in node.value
            ]
            with self.subTest(script=name):
                self.assertEqual(len(queries), 1)
                query = queries[0]
                params = [[70001]] if 'ANY(%s)' in query else [70001]
                row = self.db.execute(query, params).fetchone()
                self.assertEqual(row['start_date'], date(2026, 1, 1))
                self.assertEqual(row['end_date'], date(2026, 12, 31))
            checked += 1
        self.assertEqual(checked, 11)

    def test_catalogue_link_uses_current_progress_without_awarding_hours(self):
        pid = self.progress()
        progress = self.db.execute('SELECT * FROM "Learner".learner_progress_entries WHERE id=%s', [pid]).fetchone()
        state = {'owner': self.owner, 'progress': [progress], 'export': {}, 'course': {'source_course_ref': '50'}}
        plan = {'archive': [], 'restores': [], 'links': [{'progress_id': pid, 'old_ref': 'material:9',
                'new_ref': 'material:10', 'catalogue_id': None}]}
        catalogue.apply_plan(self.db.cursor(), state, plan, 'synthetic-link')
        source = self.db.execute('''SELECT learner_id,canonical_progress_id,actual_seconds,accepted
            FROM "Learner".learner_activity_sources''').fetchone()
        self.assertEqual(source, {'learner_id': 1, 'canonical_progress_id': pid,
                                  'actual_seconds': None, 'accepted': False})
        self.assertEqual(self.db.execute('SELECT actual_seconds FROM "Learner".learner_progress_entries').fetchone()['actual_seconds'], 1800)

    def test_catalogue_restore_keeps_completion_unverified_hours_null(self):
        end = datetime(2026, 1, 15, 11, tzinfo=timezone.utc)
        state = {'owner': self.owner, 'progress': [], 'export': {}, 'identity': {'id': 9001},
                 'snapshot': {'synced_at': end}, 'course': {'source_course_ref': '50',
                    'source_course_title': 'Synthetic course', 'curriculum_module_ref': 'synthetic'}}
        item = {'ref': 'material:10', 'start': end, 'end': end, 'progress_id': None,
                'component': {'title': 'Synthetic activity'}, 'definition': {'id': None}}
        catalogue.apply_plan(self.db.cursor(), state, {'archive': [], 'links': [], 'restores': [item]}, 'synthetic-restore')
        self.assert_pair(None)
        self.assertFalse(self.db.execute('SELECT accepted FROM "Learner".learner_progress_entries').fetchone()['accepted'])

    def test_bulk_completion_scope_needs_only_current_owner_and_programme(self):
        item = {'course_ref': '50', 'activity_ref': 'material:10', 'entry_order': 1, 'kind': 'reading',
                'module_ref': 'synthetic', 'module_title': 'Synthetic course', 'definition_id': None,
                'started_at': None, 'submitted_at': None, 'evidence': {'fact': {'title': 'Synthetic activity'}}}
        learning.apply_completions(self.db.cursor(), self.owner, {'add': [item], 'update': []}, self.run)
        self.assert_pair(None)

    def seed_duplicate_review(self):
        self.db.execute('CREATE SCHEMA fetching_evidence')
        self.db.execute('''CREATE TABLE fetching_evidence.evidence_items(evidence_id bigint,
            component_id bigint,component_name text,evidence_name text,spent_time numeric,hours_type text,file_blob text)''')
        self.db.execute('''INSERT INTO fetching_evidence.evidence_items
            VALUES(40001,10,'Synthetic activity','Synthetic evidence',30,'additional',NULL)''')
        self.db.execute('''CREATE TABLE "Learner".learner_journal_rows(id bigint,learner_id bigint,
            actual_hours numeric,accepted boolean,deleted_at timestamptz,source_ref text,activity_date date,category text)''')
        pid = self.progress()
        sid = self.insert('learner_activity_sources', {'learner_id': 1, 'canonical_progress_id': pid,
            'source_system': 'aptem', 'source_activity_id': 'evidence:40001', 'actual_seconds': 1800,
            'canonical_activity_key': 'synthetic:1', 'activity_type': 'reading', 'title': 'Synthetic activity',
            'accepted': True, 'activity_status': 'Accepted', 'sync_run_id': self.run})
        # A matching evidence reference for another learner must not count as a duplicate.
        self.db.execute('''INSERT INTO "Learner".learner_journal_rows
            VALUES(1,2,0.5,true,NULL,'evidence:40001','2026-01-15','additional')''')
        return pid, sid

    def test_duplicate_candidates_match_journal_by_current_owner(self):
        _, sid = self.seed_duplicate_review()
        with patch.object(duplicates, 'ROSTER', [70001]), patch.object(duplicates, 'SOURCE_RUN_ID', self.run):
            self.assertEqual(duplicates.candidate_rows(self.db.cursor()), [])
            self.db.execute('UPDATE "Learner".learner_journal_rows SET learner_id=1')
            rows = duplicates.candidate_rows(self.db.cursor())
            self.assertEqual([(r['source_id'], r['learner_id'], r['aptem_id']) for r in rows], [(sid, 1, 70001)])

    def test_exact_review_does_not_match_another_learners_journal(self):
        self.seed_duplicate_review()
        with patch.object(exact, 'ROSTER', [70001]), patch.object(exact, 'group_for', return_value='synthetic'):
            self.assertEqual(exact.plan(self.db.cursor())['candidate_count'], 0)
            self.db.execute('UPDATE "Learner".learner_journal_rows SET learner_id=1')
            report = exact.plan(self.db.cursor())
            self.assertEqual((report['candidate_count'], report['candidate_seconds']), (1, 1800))

    def test_selected_source_reads_external_label_from_current_learner(self):
        pid, sid = self.seed_duplicate_review()
        expected = {sid: {'aptem_id': 70001, 'evidence_id': 40001, 'parent': pid, 'seconds': 1800}}
        with patch.object(selected, 'EXPECTED', expected):
            report = selected.plan(self.db.cursor())
        self.assertEqual(report['duplicate_seconds'], 1800)
        self.assertEqual(report['sources'][0]['aptem_id'], 70001)
