"""coach_api/services/dashboard/otjh.py: the short per-learner OTJH cache on Dashboard reads."""
from datetime import date
from types import SimpleNamespace
from unittest import mock

from django.core.cache import cache
from django.test import SimpleTestCase, override_settings

from coach_api.services.dashboard import otjh

LOCMEM = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache", "LOCATION": "otjh-cache-tests"}}


def _facts(enrolment_id):
    return {"profile_id": enrolment_id * 10, "start_date": date(2026, 1, 5), "end_date": None,
            "actual": 12.5, "planned": 300.0}


def _bulk(ids):
    # Same contract as canonical_learning.otjh_summary_bulk: every asked id is
    # a key; None means "no valid facts" for that learner.
    return {enrolment_id: (None if enrolment_id == 3 else _facts(enrolment_id)) for enrolment_id in ids}


@override_settings(CACHES=LOCMEM, COACH_DASHBOARD_OTJH_CACHE_SECONDS=60)
class CachedOtjhSummaryTests(SimpleTestCase):
    def setUp(self):
        cache.clear()

    def test_second_read_uses_the_cache_and_returns_the_same_facts(self):
        with mock.patch.object(otjh, "otjh_summary_bulk", side_effect=_bulk) as bulk:
            first = otjh.cached_otjh_summary_bulk([1, 2, 3, None])
            second = otjh.cached_otjh_summary_bulk([1, 2, 3, None])
        self.assertEqual(bulk.call_count, 1)
        self.assertEqual(first, _bulk([1, 2, 3]))
        self.assertEqual(second, first)

    def test_only_missing_learners_are_read(self):
        with mock.patch.object(otjh, "otjh_summary_bulk", side_effect=_bulk) as bulk:
            otjh.cached_otjh_summary_bulk([1, 2])
            result = otjh.cached_otjh_summary_bulk([2, 4, "1"])
        self.assertEqual(bulk.call_args_list[-1].args[0], [4])
        self.assertEqual(result, _bulk([2, 4, 1]))

    def test_missing_facts_are_cached_as_none(self):
        with mock.patch.object(otjh, "otjh_summary_bulk", side_effect=_bulk) as bulk:
            self.assertIsNone(otjh.cached_otjh_summary_bulk([3])[3])
            self.assertIsNone(otjh.cached_otjh_summary_bulk([3])[3])
        self.assertEqual(bulk.call_count, 1)

    @override_settings(COACH_DASHBOARD_OTJH_CACHE_SECONDS=0)
    def test_zero_turns_the_cache_off(self):
        with mock.patch.object(otjh, "otjh_summary_bulk", side_effect=_bulk) as bulk:
            otjh.cached_otjh_summary_bulk([1])
            otjh.cached_otjh_summary_bulk([1])
        self.assertEqual(bulk.call_count, 2)

    def test_cache_errors_fall_back_to_a_fresh_read(self):
        broken = mock.Mock(get_many=mock.Mock(side_effect=ConnectionError("valkey down")),
                           set_many=mock.Mock(side_effect=ConnectionError("valkey down")))
        with mock.patch.object(otjh, "cache", broken), \
                mock.patch.object(otjh, "otjh_summary_bulk", side_effect=_bulk) as bulk:
            self.assertEqual(otjh.cached_otjh_summary_bulk([1, 2]), _bulk([1, 2]))
        bulk.assert_called_once_with([1, 2])

    def test_snapshot_builds_still_read_fresh(self):
        rows = [SimpleNamespace(id=10, enrolment_id=1, _caseload_source=None)]
        payload = {"learners": [{"id": 10}]}
        domain = SimpleNamespace(format_date=lambda value: str(value),
                                 apply_otjh_to_date_metrics=lambda learner, today: learner.update(otjhTargetAsOfToday=1))
        with mock.patch.object(otjh, "otjh_summary_bulk", side_effect=_bulk) as bulk, \
                mock.patch.object(otjh, "learner_programme_window", return_value=(None, None)), \
                mock.patch.dict("sys.modules", {"coach_api.views": domain}), \
                mock.patch("coach_api.views", domain, create=True):
            otjh.refresh_otjh_rows(payload, rows, today=date(2026, 12, 5))
            otjh.refresh_otjh_rows(payload, rows, today=date(2026, 12, 5))
            self.assertEqual(bulk.call_count, 2)  # use_cache=False (default): build paths
            otjh.refresh_otjh_rows(payload, rows, today=date(2026, 12, 5), use_cache=True)
            otjh.refresh_otjh_rows(payload, rows, today=date(2026, 12, 5), use_cache=True)
            self.assertEqual(bulk.call_count, 3)  # read path: second call is cached
        self.assertEqual(payload["learners"][0]["otjhCompleted"], 12.5)
