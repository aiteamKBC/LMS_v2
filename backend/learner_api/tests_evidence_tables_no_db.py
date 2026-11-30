"""Evidence uploads must not run DDL against an already complete schema."""
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

from . import evidence_tables


class SchemaCursor:
    def __init__(self, *, missing_column=None):
        self.missing_column = missing_column
        self.calls = []
        self.result = None

    def execute(self, statement, params=None):
        self.calls.append(statement)
        if 'to_regclass' in statement:
            self.result = (True, True)
        elif 'information_schema.columns' in statement:
            self.result = [
                (table, column)
                for table, columns in evidence_tables._REQUIRED_COLUMNS.items()
                for column in columns if column != self.missing_column
            ]
        elif 'pg_indexes' in statement:
            self.result = [(name,) for name in evidence_tables._REQUIRED_INDEXES]

    def fetchone(self):
        return self.result

    def fetchall(self):
        return self.result


class EvidenceTableReadinessTests(SimpleTestCase):
    def setUp(self):
        self.previous_ready = evidence_tables._READY
        evidence_tables._READY = False

    def tearDown(self):
        evidence_tables._READY = self.previous_ready

    def run_with_cursor(self, cursor):
        connection = MagicMock()
        connection.cursor.return_value.__enter__.return_value = cursor
        with patch.object(evidence_tables, 'connections', {'enrolment': connection}):
            evidence_tables.ensure_evidence_tables()

    def test_complete_schema_uses_read_only_checks_and_skips_ddl(self):
        cursor = SchemaCursor()
        self.run_with_cursor(cursor)
        self.assertTrue(evidence_tables._READY)
        self.assertEqual(len(cursor.calls), 3)
        self.assertTrue(all(statement.lstrip().lower().startswith('select') for statement in cursor.calls))

    def test_missing_column_keeps_existing_bootstrap_path(self):
        cursor = SchemaCursor(missing_column='progress_entry_id')
        self.run_with_cursor(cursor)
        self.assertTrue(evidence_tables._READY)
        self.assertTrue(any(statement.lstrip().lower().startswith('alter table') for statement in cursor.calls))
