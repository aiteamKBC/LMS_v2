"""A window elects one scanner. The existing delivery ledger still decides each send."""
from datetime import datetime, timezone, timedelta
import os
from unittest import TestCase
from unittest.mock import patch

from . import graph_wakeup, monthly_effectiveness_scheduler as scheduler


class MonthlyTests(TestCase):
    def setUp(self):
        self.now = datetime(2026,12,25,9,tzinfo=timezone.utc)
        self.enterContext(patch.dict(os.environ, LMS_IDLE_COALESCE='true', FRONTEND_URL='https://example.invalid'))
        self.enabled = self.enterContext(patch.object(graph_wakeup, 'enabled', return_value=True))
        self.client = self.enterContext(patch.object(graph_wakeup, '_publisher')).return_value

    def test_sixteen_replicas_and_failed_owner_next_minute(self):
        held = set()
        def reserve(key, value, *, nx, ex):
            self.assertTrue(nx)
            self.assertEqual(ex, 120)
            if key not in held:
                held.add(key)
                return True
            return False
        self.client.set.side_effect = reserve
        self.assertEqual(sum(scheduler._owns_scan(self.now) for _ in range(16)),1)
        self.assertTrue(scheduler._owns_scan(self.now+timedelta(minutes=1)))
        with patch.dict(os.environ, FRONTEND_URL='https://other.invalid'):
            self.assertTrue(scheduler._owns_scan(self.now))

    def test_legacy_and_disconnected_paths_keep_delivery_claims(self):
        with patch.dict(os.environ, LMS_IDLE_COALESCE='false'):
            self.assertTrue(scheduler._owns_scan(self.now))
        self.enabled.return_value = False
        self.assertTrue(scheduler._owns_scan(self.now))
        self.client.set.assert_not_called()
        self.enabled.return_value = True
        self.client.set.side_effect = TimeoutError()
        with self.assertLogs(scheduler.log, 'WARNING'):
            self.assertTrue(scheduler._owns_scan(self.now))
