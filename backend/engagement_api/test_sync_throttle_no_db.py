"""engagement_api/sync_throttle.py: feedback syncs at most once a minute per scope on reads."""
from unittest import mock

from django.core.cache import cache
from django.test import SimpleTestCase, override_settings

from engagement_api import sync_throttle

LOCMEM = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache", "LOCATION": "feedback-sync-tests"}}


@override_settings(CACHES=LOCMEM, FEEDBACK_SYNC_SECONDS=60)
class RunSyncTests(SimpleTestCase):
    def setUp(self):
        cache.clear()

    def test_full_sync_runs_once_per_window(self):
        sync = mock.Mock()
        self.assertTrue(sync_throttle.run_sync("module", sync))
        self.assertFalse(sync_throttle.run_sync("module", sync))
        sync.assert_called_once_with()

    def test_each_learner_has_its_own_window(self):
        sync = mock.Mock()
        self.assertTrue(sync_throttle.run_sync("module", sync, "11"))
        self.assertFalse(sync_throttle.run_sync("module", sync, 11))
        self.assertTrue(sync_throttle.run_sync("module", sync, "12"))
        self.assertEqual(sync.call_args_list, [mock.call("11"), mock.call("12")])

    def test_learner_sync_skipped_after_a_recent_full_sync(self):
        sync = mock.Mock()
        sync_throttle.run_sync("module", sync)
        self.assertFalse(sync_throttle.run_sync("module", sync, "11"))
        sync.assert_called_once_with()

    def test_names_are_separate(self):
        module, review = mock.Mock(), mock.Mock()
        sync_throttle.run_sync("module", module, "11")
        self.assertTrue(sync_throttle.run_sync("review", review, "11"))
        review.assert_called_once_with("11")

    @override_settings(FEEDBACK_SYNC_SECONDS=0)
    def test_zero_runs_every_time(self):
        sync = mock.Mock()
        sync_throttle.run_sync("module", sync)
        sync_throttle.run_sync("module", sync)
        self.assertEqual(sync.call_count, 2)

    def test_cache_errors_never_block_the_sync(self):
        broken = mock.Mock(get=mock.Mock(side_effect=ConnectionError("down")),
                           add=mock.Mock(side_effect=ConnectionError("down")))
        sync = mock.Mock()
        with mock.patch.object(sync_throttle, "cache", broken):
            self.assertTrue(sync_throttle.run_sync("module", sync, "11"))
        sync.assert_called_once_with("11")

    def test_a_failed_sync_is_not_retried_inside_the_window(self):
        sync = mock.Mock(side_effect=RuntimeError("db"))
        with self.assertRaises(RuntimeError):
            sync_throttle.run_sync("module", sync)
        self.assertFalse(sync_throttle.run_sync("module", sync))


class TestRunDefaultsTests(SimpleTestCase):
    def test_off_in_the_test_run(self):
        # settings.py turns the throttle off under "manage.py test", so the
        # existing feedback tests still see a sync on every read
        from django.conf import settings
        self.assertEqual(settings.FEEDBACK_SYNC_SECONDS, 0)
        self.assertEqual(settings.COACH_DASHBOARD_OTJH_CACHE_SECONDS, 0)
