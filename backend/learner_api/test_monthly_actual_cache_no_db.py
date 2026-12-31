from contextlib import nullcontext
from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

from . import monthly_actual_cache as cache
from .monthly_actual_policy import eligible


def summary(october, november):
    return {
        'months': [
            {'month': '2026-10', 'actual_hours': october, 'row_count': 4,
             'planned_hours': 8, 'estimated_hours': 0, 'snapshot_digest': 'oct',
             'submitted_hours': 0, 'not_accepted_hours': 0,
             'total_actual_hours': october, 'verification_hours': 0},
            {'month': '2026-11', 'actual_hours': november, 'row_count': 3,
             'planned_hours': 0, 'estimated_hours': 0, 'snapshot_digest': 'nov',
             'submitted_hours': 0, 'not_accepted_hours': 0,
             'total_actual_hours': november, 'verification_hours': 0},
        ],
        'training_plan_totals': {'accepted_hours': october + november, 'planned_hours': 580},
    }


class MonthlyActualPayloadTests(SimpleTestCase):
    def test_current_payload_round_trips_reader_and_expires_without_rewriting_hours(self):
        from . import monthly_actuals, journal_sources
        computed = datetime(2026, 12, 31, 9, tzinfo=timezone.utc)
        expires = datetime(2026, 12, 31, 10, tzinfo=timezone.utc)
        live = {**summary(5,2.5), 'cache_complete':True,
                'cache_valid_until':expires.isoformat(), 'unallocated_activities':[]}
        payloads=cache.build_payloads(live,live,computed_at=computed)
        rows=[{'report_month':month,'target_hours':8,'actual_seconds_total':p['seconds'],
               'actual_updated_at':computed,'actual_summary':p['summary']} for month,p in payloads.items()]
        self.assertEqual({r['actual_summary']['version'] for r in rows},{monthly_actuals.VERSION})
        self.assertEqual(sum('unallocated' in r['actual_summary'] for r in rows),1)
        with patch.object(monthly_actuals,'storage_available',return_value=True), \
             patch.object(monthly_actuals,'selected_targets',return_value=rows), \
             journal_sources.standard_monthly_reads():
            snapshot=monthly_actuals.snapshot({'id':1},now=computed)
            self.assertEqual(snapshot['training_plan_totals'],live['training_plan_totals'])
            self.assertEqual(snapshot['months']['2026-10']['actual_hours'],5)
            self.assertIsNone(monthly_actuals.snapshot({'id':1},now=expires))
            rows[0]['actual_summary']['version']=1
            self.assertIsNone(monthly_actuals.snapshot({'id':1},now=computed))

    def test_unknown_completeness_is_never_promoted_to_a_valid_snapshot(self):
        payloads=cache.build_payloads(summary(5,2.5),summary(5,2.5),
                                    computed_at=datetime.now(timezone.utc))
        self.assertTrue(all(not p['summary']['complete'] for p in payloads.values()))

    def test_uses_canonical_month_states_without_recalculating_hours(self):
        computed = datetime(2026, 11, 22, 12, tzinfo=timezone.utc)
        result = cache.build_payloads(summary(15.50388888888889, 7.5),
                                      summary(15.50388888888889, 7.5), computed_at=computed)
        self.assertEqual(result['2026-10']['seconds'], 55814)
        self.assertEqual(result['2026-11']['seconds'], 27000)
        self.assertEqual(result['2026-10']['summary']['views']['standard']['snapshot_digest'], 'oct')
        self.assertEqual(result['2026-11']['summary']['totals']['journal']['accepted_hours'],
                         23.003888888888888)

    def test_refuses_to_cache_disagreeing_accepted_hours_policies(self):
        with self.assertRaisesRegex(ValueError, 'disagree'):
            cache.build_payloads(summary(8, 5), summary(8, 7.5),
                                 computed_at=datetime.now(timezone.utc))


class MonthlyActualEligibilityTests(SimpleTestCase):
    def test_protects_every_signature_and_both_audit_signoff_stores(self):
        policy = eligible()
        self.assertIn('"Learner".learner_monthly_signatures', policy)
        self.assertIn('"Learner".monthly_audit_signoffs', policy)
        self.assertIn('"Audit".monthly_audit_signoffs', policy)
        self.assertNotIn('review_confirmed', policy)
        self.assertNotIn("source_ref LIKE", policy)

    def test_rejects_untrusted_sql_aliases(self):
        with self.assertRaisesRegex(ValueError, 'Unknown target alias'):
            eligible('target; DELETE')


class MonthlyActualWriterTests(SimpleTestCase):
    def test_refresh_updates_only_existing_selected_target_rows(self):
        cursor = MagicMock()
        cursor.__enter__.return_value = cursor
        cursor.fetchone.side_effect = [(True,), ('read committed',)]
        cursor.fetchall.return_value = [(41, '2026-10'), (42, '2026-11')]
        cursor.rowcount = 1
        connection = SimpleNamespace(cursor=lambda: cursor)
        with patch.object(cache, 'connections', {'enrolment': connection}), \
             patch.object(cache.transaction, 'atomic', return_value=nullcontext()), \
             patch.object(cache, '_owner_for_profile', return_value=(678, {'id': 1109, 'programme_id': 'P'})), \
             patch.object(cache, '_canonical_summaries', return_value=(summary(15.50388888888889, 7.5),
                                                                        summary(15.50388888888889, 7.5))):
            result = cache.refresh_learner(1109)
        self.assertEqual(result['updated'], 2)
        updates = [call for call in cursor.execute.call_args_list
                   if 'SET actual_seconds_total=' in call.args[0]]
        self.assertEqual([call.args[1][0] for call in updates], [55814, 27000])
        self.assertEqual([call.args[1][-2:] for call in updates], [[41, 1109], [42, 1109]])

    def test_completed_hours_uses_canonical_metrics_and_two_decimal_snapshot(self):
        cursor = MagicMock()
        cursor.__enter__.return_value = cursor
        cursor.fetchone.side_effect = [(True,), (Decimal('18.20'),)]
        connection = SimpleNamespace(cursor=lambda: cursor)
        with patch.object(cache, 'connections', {'enrolment': connection}), \
             patch.object(cache.transaction, 'atomic', return_value=nullcontext()), \
             patch.object(cache, '_owner_for_profile', return_value=(678, {'id': 1109})), \
             patch.object(cache.canonical, 'metrics', return_value={
                 'otjh': {'completed_actual': 23.2017}}):
            result = cache.sync_completed_hours(1109)
        self.assertEqual(result['after'], Decimal('23.20'))
        update = next(call for call in cursor.execute.call_args_list
                      if 'SET completed_hours=' in call.args[0])
        self.assertEqual(update.args[1], [Decimal('23.20'), 1109])
