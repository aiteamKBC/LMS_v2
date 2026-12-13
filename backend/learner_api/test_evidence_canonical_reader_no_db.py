"""Canonical Evidence reader integration on disposable, synthetic SQLite data.

Only PostgreSQL placeholders and the text cast are translated. No application
database, migration, worker, storage request or ledger write is involved.
"""
import sqlite3
from unittest import TestCase
from unittest.mock import patch

from learner_api import canonical_learning, historical_evidence as history
from old_otjh.service import ServiceError


class Cursor:
    def __init__(self, db):
        self.raw = db.cursor()

    def execute(self, sql, params=()):
        return self.raw.execute(sql.replace('%s', '?').replace('::text', ''), params)

    @property
    def description(self):
        return self.raw.description

    def fetchall(self):
        return self.raw.fetchall()


class CanonicalEvidenceReaderTests(TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.executescript('''
            ATTACH DATABASE ':memory:' AS Learner;
            ATTACH DATABASE ':memory:' AS curriculum;
            CREATE TABLE curriculum.programmes(programme_id INTEGER, name TEXT);
            CREATE TABLE curriculum.coaches(id INTEGER, name TEXT, email TEXT);
            CREATE TABLE Learner.learners(id INTEGER, enrolment_id INTEGER, aptem_id INTEGER,
                programme_id INTEGER, coach_id INTEGER, full_name TEXT, email TEXT,
                start_date TEXT, end_date TEXT, learner_type TEXT);
            CREATE TABLE Learner.learner_journal_rows(id INTEGER, learner_id INTEGER,
                title TEXT, category TEXT, activity_date TEXT, month TEXT, deleted_at TEXT);
            CREATE TABLE Learner.manual_activity_documents(id INTEGER, manual_activity_id INTEGER,
                learner_id INTEGER, display_name TEXT, content_type TEXT, size_bytes INTEGER,
                container TEXT, blob_name TEXT, uploaded_at TEXT, deleted_at TEXT);
            CREATE TABLE Learner.learner_activity_documents(learner_id INTEGER,
                source_document_id TEXT, deleted_at TEXT);
            INSERT INTO curriculum.programmes VALUES(7,'Synthetic Programme');
            INSERT INTO curriculum.coaches VALUES(5,'Synthetic Coach','coach@example.invalid');
            INSERT INTO Learner.learners VALUES
                (142,11,42,7,5,'Example One','one@example.invalid',NULL,NULL,'apprenticeship'),
                (143,12,43,7,NULL,'Example Two','two@example.invalid',NULL,NULL,'commercial');
            INSERT INTO Learner.learner_journal_rows VALUES
                (19,142,'Owned row','assignment','2026-01-01','2026-01',NULL),
                (20,143,'Other row','assignment','2026-01-01','2026-01',NULL);
            INSERT INTO Learner.manual_activity_documents VALUES
                (1,19,142,'Owned','application/pdf',10,'synthetic','one.pdf','2026-01-01',NULL),
                (2,20,143,'Other','application/pdf',10,'synthetic','two.pdf','2026-01-01',NULL),
                (3,19,142,'Deleted','application/pdf',10,'synthetic','three.pdf','2026-01-01','deleted'),
                (4,19,142,'Tombstoned','application/pdf',10,'synthetic','four.pdf','2026-01-01',NULL);
            INSERT INTO Learner.learner_activity_documents VALUES(142,'manual-document:4','deleted');
        ''')
        self.cursor = Cursor(self.db)
        self.tables = {history.MANUAL_ROWS, history.MANUAL_DOCS}

    def test_owner_resolves_on_supplied_cursor_with_canonical_programme_and_coach(self):
        with patch.object(canonical_learning, 'query', side_effect=AssertionError('Wrong database')):
            owner = canonical_learning.profile_by_aptem(42, cursor=self.cursor)
        self.assertEqual((owner['id'], owner['enrolment_id']), (142, 11))
        self.assertEqual(owner['programme'], 'Synthetic Programme')
        self.assertEqual(owner['coach_email'], 'coach@example.invalid')

    def test_unassigned_commercial_owner_keeps_null_coach(self):
        owner = canonical_learning.profile_by_aptem(43, cursor=self.cursor)
        self.assertEqual(owner['learner_type'], 'commercial')
        self.assertIsNone(owner['coach_name'])
        self.assertIsNone(owner['coach_email'])

    def test_existing_no_cursor_caller_uses_same_canonical_projection(self):
        def query(sql, params):
            self.cursor.execute(sql, params)
            names = [c[0] for c in self.cursor.description]
            return [dict(zip(names, r)) for r in self.cursor.fetchall()]
        # Dev retains its per-database schema adapter. Only its catalog probe
        # is mocked; execute the adapter's actual canonical SQL on the fixture.
        with patch('learner_api.learner_coach_columns.learner_coach_keyed', return_value=True), \
                patch.object(canonical_learning, 'query', side_effect=query):
            self.assertEqual(canonical_learning.profile_by_aptem(42)['id'], 142)

    def test_missing_and_duplicate_owners_fail_closed(self):
        with self.assertRaises(ServiceError):
            canonical_learning.profile_by_aptem(999, cursor=self.cursor)
        self.db.execute('INSERT INTO Learner.learners SELECT * FROM Learner.learners WHERE id=142')
        with self.assertRaises(ServiceError):
            canonical_learning.profile_by_aptem(42, cursor=self.cursor)

    def test_docs_preserve_owner_boundaries_and_canonical_tombstones(self):
        rows = history.manual_documents(self.cursor, 42, self.tables)
        self.assertEqual([r['id'] for r in rows], [1])
        self.assertEqual(history.manual_documents(self.cursor, 42, self.tables, 20), [])
        self.assertEqual([r['id'] for r in history.manual_documents(self.cursor, 43, self.tables)], [2])

    def test_deleted_journal_hides_its_documents(self):
        self.db.execute("UPDATE Learner.learner_journal_rows SET deleted_at='deleted' WHERE id=19")
        self.assertEqual(history.manual_documents(self.cursor, 42, self.tables), [])

    def test_other_owner_tombstone_does_not_hide_owned_document(self):
        self.db.execute("INSERT INTO Learner.learner_activity_documents VALUES(143,'manual-document:1','deleted')")
        self.assertEqual([r['id'] for r in history.manual_documents(self.cursor, 42, self.tables)], [1])
