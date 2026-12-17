"""No-DB checks for the completed_hours snapshot repair command."""
from decimal import Decimal
from io import StringIO
from unittest import mock

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase

from learner_api.management.commands import sync_completed_hours_snapshot as command


class ClassifyTests(SimpleTestCase):
    def test_official_hours_prefer_completed_actual_like_the_sync(self):
        self.assertEqual(command.official_hours({'completed_actual': 12.345, 'actual': 99}), Decimal('12.35'))
        self.assertEqual(command.official_hours({'completed_actual': None, 'actual': 4}), Decimal('4.00'))
        self.assertIsNone(command.official_hours(None))

    def test_each_state(self):
        self.assertEqual(command.classify(Decimal('10.00'), Decimal('10.00')), 'match')
        self.assertEqual(command.classify(Decimal('10'), Decimal('10.00')), 'match')
        self.assertEqual(command.classify(None, Decimal('3.00')), 'null')
        self.assertEqual(command.classify(Decimal('0'), Decimal('312.50')), 'differ')
        # No official figure: never guessed, never written.
        self.assertEqual(command.classify(Decimal('5'), None), 'unavailable')


class _Cursor:
    def __init__(self, branch, rows):
        self.branch, self.rows, self.result = branch, rows, None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        self.result = [(self.branch,)] if 'neon.branch_id' in sql else self.rows

    def fetchone(self):
        return self.result[0]

    def fetchall(self):
        return self.result


class CommandTests(SimpleTestCase):
    rows = [(1, 101, Decimal('5.00')), (2, 102, None), (3, 103, Decimal('0')), (4, 104, Decimal('7'))]
    facts = {101: {'completed_actual': 5}, 102: {'completed_actual': 3}, 103: {'completed_actual': 40}, 104: None}

    def _run(self, *args, branch='br-test'):
        connection = mock.MagicMock(vendor='postgresql')
        connection.cursor.side_effect = lambda: _Cursor(branch, self.rows)
        out = StringIO()
        with mock.patch.object(command, 'connections', {'enrolment': connection}), \
                mock.patch.object(command, 'otjh_summary_bulk', return_value=self.facts), \
                mock.patch.object(command, 'sync_completed_hours',
                                  return_value={'status': 'synchronized', 'before': 0, 'after': 1}) as sync:
            call_command('sync_completed_hours_snapshot', '--expected-branch-id', 'br-test', *args, stdout=out)
        return out.getvalue(), sync

    def test_report_only_by_default_writes_nothing(self):
        output, sync = self._run()
        self.assertIn('match 1; null 1; differ 1; official hours unavailable 1', output)
        self.assertIn('nothing written', output)
        sync.assert_not_called()

    def test_apply_repairs_only_the_drifted_rows(self):
        output, sync = self._run('--apply')
        self.assertEqual([c.args[0] for c in sync.call_args_list], [2, 3])
        self.assertIn('Repaired 2', output)

    def test_wrong_branch_reads_and_writes_nothing(self):
        with self.assertRaises(CommandError):
            self._run('--apply', branch='br-production')
