"""No-I/O regressions for the production-reference repair's retirement guard."""
import unittest
from unittest.mock import patch

import reconcile_my_progress_hours as task


class ProgressHoursRepairTests(unittest.TestCase):
    def test_source_completion_cannot_resurrect_retired_development_progress(self):
        source = {'deleted_at': None, 'accepted': True, 'actual_seconds': 3600}
        target = {'deleted_at': '2026-12-01T00:00:00+00:00', 'accepted': False}
        self.assertEqual(task.eligible_pairs([(source, target)]), [])
        self.assertIsNotNone(target['deleted_at'])

    def test_existing_active_record_can_follow_production_retirement(self):
        pair = ({'deleted_at': '2026-12-01T00:00:00+00:00'}, {'deleted_at': None})
        self.assertEqual(task.eligible_pairs([pair]), [pair])

    def test_help_never_connects_or_writes(self):
        with patch.object(task.repair, 'connect', side_effect=AssertionError('No database')), \
                patch('sys.argv', ['repair', '--help']), self.assertRaises(SystemExit) as stopped:
            task.main()
        self.assertEqual(stopped.exception.code, 0)


if __name__ == '__main__':
    unittest.main()
