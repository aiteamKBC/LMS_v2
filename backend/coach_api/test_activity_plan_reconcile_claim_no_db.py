"""Only one coach process per interval runs the heavy snapshot reconcile."""
from unittest.mock import patch

from django.core.cache import caches
from django.test import SimpleTestCase, override_settings

from . import activity_plan_snapshots as snapshots

LOCMEM = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
                      'LOCATION': 'reconcile-claim-test'}}


@override_settings(CACHES=LOCMEM)
class ReconcileClaimTests(SimpleTestCase):
    def setUp(self):
        caches['default'].clear()

    def test_first_claim_wins_and_others_wait_for_the_interval(self):
        self.assertTrue(snapshots.claim_reconcile(60))
        # Another process (or the same one again) inside the same interval
        self.assertFalse(snapshots.claim_reconcile(60))
        self.assertFalse(snapshots.claim_reconcile(60))

    def test_claim_is_free_again_after_the_interval(self):
        self.assertTrue(snapshots.claim_reconcile(60))
        caches['default'].delete(snapshots.RECONCILE_CLAIM_KEY)  # interval expired
        self.assertTrue(snapshots.claim_reconcile(60))

    def test_cache_failure_falls_back_to_reconciling(self):
        with patch('django.core.cache.cache.add', side_effect=RuntimeError('cache down')):
            self.assertTrue(snapshots.claim_reconcile(60))

    @override_settings(COACH_ACTIVITY_PLAN_RECONCILE_SECONDS=300)
    def test_interval_is_configurable(self):
        self.assertEqual(snapshots.reconcile_interval(), 300)

    @override_settings(COACH_ACTIVITY_PLAN_RECONCILE_SECONDS=1)
    def test_interval_has_a_floor(self):
        self.assertEqual(snapshots.reconcile_interval(), 5)

    def test_default_interval_is_unchanged(self):
        self.assertEqual(snapshots.reconcile_interval(), 60)
