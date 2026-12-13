"""Safety checks for the Last_audit assignment reconciliation command."""

from io import StringIO
from unittest.mock import MagicMock, patch

from django.core.management.base import CommandError
from django.test import SimpleTestCase

from audit_api.management.commands.reconcile_accepted_assignment_files import Command


class ReconcileAcceptedAssignmentFilesTests(SimpleTestCase):
    def setUp(self):
        self.database = MagicMock()
        self.database.vendor = 'postgresql'
        self.database.settings_dict = {'NAME': 'isolated_test_db'}
        self.cursor = self.database.cursor.return_value.__enter__.return_value
        self.command = Command(stdout=StringIO())

    @patch('audit_api.management.commands.reconcile_accepted_assignment_files.connections')
    def test_preview_reads_only_accepted_files(self, connections):
        connections.__getitem__.return_value = self.database
        self.cursor.fetchone.return_value = (3, 2, 1, 1, 1)

        self.command.handle(apply=False, expect_matching=None, expect_updates=None)

        self.assertEqual(self.cursor.execute.call_count, 1)
        sql = self.cursor.execute.call_args.args[0]
        self.assertIn("lower(btrim(e.evidence_kind)) = 'file'", sql)
        self.assertIn("lower(btrim(e.evidence_status)) = 'accepted'", sql)
        self.assertIn("nullif(btrim(e.file_blob), '') is not null", sql)
        self.assertIn('sum(e.spent_time) / 60', sql)

    @patch('audit_api.management.commands.reconcile_accepted_assignment_files.transaction.atomic')
    @patch('audit_api.management.commands.reconcile_accepted_assignment_files.connections')
    def test_apply_refuses_changed_preview(self, connections, atomic):
        connections.__getitem__.return_value = self.database
        self.cursor.fetchone.return_value = (3, 2, 1, 1, 1)

        with self.assertRaisesMessage(CommandError, 'source changed'):
            self.command.handle(apply=True, expect_matching=4, expect_updates=1)

        atomic.assert_called_once_with(using='enrolment')
        self.assertEqual(self.cursor.execute.call_count, 1)

    @patch('audit_api.management.commands.reconcile_accepted_assignment_files.load_manifest')
    @patch('audit_api.management.commands.reconcile_accepted_assignment_files.connections')
    def test_invalid_manifest_stops_before_database_access(self, connections, loader):
        connections.__getitem__.return_value = self.database
        loader.side_effect = CommandError('Invalid synthetic manifest')
        with self.assertRaises(CommandError):
            self.command.handle(apply=False, expect_matching=None, expect_updates=None)
        self.database.cursor.assert_not_called()

    @patch('audit_api.management.commands.reconcile_accepted_assignment_files.transaction.atomic')
    @patch('audit_api.management.commands.reconcile_accepted_assignment_files.load_manifest')
    @patch('audit_api.management.commands.reconcile_accepted_assignment_files.connections')
    def test_wrong_database_stops_preview_and_apply_before_locks_or_updates(self, connections, loader, atomic):
        connections.__getitem__.return_value = self.database
        loader.return_value = {'database': 'synthetic', 'branch_id': 'dev', 'records': []}
        self.cursor.fetchone.return_value = ('synthetic', 'production')
        for apply in (False, True):
            with self.subTest(apply=apply):
                self.cursor.execute.reset_mock()
                with self.assertRaisesMessage(CommandError, 'database/branch mismatch'):
                    self.command.handle(apply=apply, expect_matching=1, expect_updates=1)
                self.assertEqual(self.cursor.execute.call_count, 1)
                self.assertIn('current_database()', self.cursor.execute.call_args.args[0])

    @patch('audit_api.management.commands.reconcile_accepted_assignment_files.transaction.atomic')
    @patch('audit_api.management.commands.reconcile_accepted_assignment_files.load_manifest')
    @patch('audit_api.management.commands.reconcile_accepted_assignment_files.connections')
    def test_configured_apply_checks_identity_then_locks_and_verifies_replay(self, connections, loader, atomic):
        connections.__getitem__.return_value = self.database
        loader.return_value = {'database': 'synthetic', 'branch_id': 'dev', 'records': []}
        self.cursor.fetchone.side_effect = [('synthetic', 'dev'), (1, 1, 1, 0, 1), (1, 1, 0, 0, 0)]
        self.cursor.rowcount = 1
        self.command.handle(apply=True, expect_matching=1, expect_updates=1)
        calls = self.cursor.execute.call_args_list
        self.assertIn('current_database()', calls[0].args[0])
        self.assertTrue(calls[1].args[0].startswith('LOCK TABLE fetching_evidence'))
        self.assertTrue(calls[2].args[0].startswith('LOCK TABLE "Last_audit"'))
        self.assertEqual(len(calls), 6)
        for call in calls[3:]:
            self.assertIn('from effective_evidence e', call.args[0])
            self.assertEqual(call.args[1], ['[]'])
        atomic.assert_called_once_with(using='enrolment')
