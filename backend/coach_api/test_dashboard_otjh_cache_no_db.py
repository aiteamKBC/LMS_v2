"""Dashboard OTJH cache boundaries after replacing the enrolment-only TTL cache.

Real PostgreSQL write/reuse/rollback behavior is covered in test_chart_cache_postgres.
"""
from datetime import date
from types import SimpleNamespace
from unittest import mock

from django.core.cache import cache
from django.test import SimpleTestCase, override_settings

from coach_api.services.dashboard import otjh, chart_cache

LOCMEM = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache", "LOCATION": "otjh-cache-tests"}}


def _facts(enrolment_id):
    return {"profile_id": enrolment_id * 10, "actual": 12.5, "planned": 300.0}


def _bulk(ids):
    return {ident: None if ident == 3 else _facts(ident) for ident in ids}


@override_settings(CACHES=LOCMEM)
class CachedOtjhSummaryTests(SimpleTestCase):
    def setUp(self):
        cache.clear()

    def test_enrolment_only_callers_ignore_old_cache_and_see_new_facts(self):
        cache.set('coach-dashboard-otjh:v1:1', {'facts': {'profile_id': 999, 'actual': 0}}, 60)
        with mock.patch.object(otjh, 'otjh_summary_bulk', side_effect=[{1:_facts(1)}, {1:{**_facts(1),'actual':18}}]) as bulk:
            first=otjh.cached_otjh_summary_bulk([1,None])
            second=otjh.cached_otjh_summary_bulk([1])
        self.assertEqual(first[1]['actual'],12.5)
        self.assertEqual(second[1]['actual'],18)
        self.assertEqual(bulk.call_count,2)

    def test_empty_request_reads_neither_cache_nor_sources(self):
        with mock.patch.object(otjh,'otjh_summary_bulk') as bulk, mock.patch.object(chart_cache,'InputCache') as stored:
            self.assertEqual(otjh.cached_otjh_summary_bulk([None],profiles=[]),{})
        bulk.assert_not_called();stored.assert_not_called()

    def test_cache_schema_unavailable_reads_fresh_and_preserves_unknowns(self):
        rows=[SimpleNamespace(id=i*10,enrolment_id=i) for i in (1,3)]
        disabled=SimpleNamespace(enabled=False,saved={},get=lambda ident:None,put=mock.Mock())
        with mock.patch.object(chart_cache,'InputCache',return_value=disabled), mock.patch.object(otjh,'otjh_summary_bulk',side_effect=_bulk) as bulk:
            first=otjh.cached_otjh_summary_bulk([1,3],profiles=rows)
            second=otjh.cached_otjh_summary_bulk([1,3],profiles=rows)
        self.assertEqual(first,_bulk([1,3]));self.assertEqual(first,second)
        self.assertEqual(bulk.call_count,2)

    def test_only_requested_owned_profiles_are_given_to_cache(self):
        owned=SimpleNamespace(id=10,enrolment_id=1)
        unrelated=SimpleNamespace(id=20,enrolment_id=2)
        with mock.patch.object(chart_cache,'otjh_totals',return_value={1:_facts(1)}) as read:
            result=otjh.cached_otjh_summary_bulk([1,3],profiles=[owned,unrelated])
        self.assertEqual(read.call_args.args[0],[owned])
        self.assertEqual(result,{1:_facts(1),3:None})

    def test_source_errors_are_not_returned_as_zero_or_saved(self):
        disabled=SimpleNamespace(enabled=False,saved={},get=lambda ident:None,put=mock.Mock())
        with mock.patch.object(chart_cache,'InputCache',return_value=disabled), mock.patch.object(otjh,'otjh_summary_bulk',side_effect=RuntimeError('source unavailable')):
            with self.assertRaisesRegex(RuntimeError,'source unavailable'):
                otjh.cached_otjh_summary_bulk([1],profiles=[SimpleNamespace(id=10,enrolment_id=1)])
        disabled.put.assert_not_called()

    def test_snapshot_builds_read_fresh_and_overlay_uses_owned_cache(self):
        rows=[SimpleNamespace(id=10,enrolment_id=1,_caseload_source=None)]
        payload={'learners':[{'id':10}]}
        domain=SimpleNamespace(format_date=lambda value:str(value),
            apply_otjh_to_date_metrics=lambda learner,today:learner.update(otjhTargetAsOfToday=1))
        with mock.patch.object(otjh,'otjh_summary_bulk',side_effect=_bulk) as bulk, \
             mock.patch.object(chart_cache,'otjh_totals',return_value={1:_facts(1)}) as stored, \
             mock.patch.object(otjh,'learner_programme_window',return_value=(None,None)), \
             mock.patch.dict('sys.modules',{'coach_api.views':domain}), \
             mock.patch('coach_api.views',domain,create=True):
            otjh.refresh_otjh_rows(payload,rows,today=date(2026,12,11))
            otjh.refresh_otjh_rows(payload,rows,today=date(2026,12,11))
            self.assertEqual(bulk.call_count,2)
            otjh.refresh_otjh_rows(payload,rows,today=date(2026,12,11),use_cache=True)
            self.assertEqual(stored.call_args.args[0],rows)
            self.assertEqual(bulk.call_count,2)
        self.assertEqual(payload['learners'][0]['otjhCompleted'],12.5)
