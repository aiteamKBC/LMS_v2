"""Synthetic signed capture separation and cache protection regressions."""
from copy import deepcopy
import json
from unittest.mock import patch
from django.test import SimpleTestCase
from . import late_approval_reports as reports, monthly_logs, monthly_actuals


class LateApprovalReportsTests(SimpleTestCase):
    def test_other_owner_never_reads_receipt_or_database(self):
        with patch.object(reports.verified.RECEIPT_PATH.__class__, 'exists', side_effect=AssertionError('Unexpected receipt read')):
            self.assertFalse(reports.active({'id': 123}, lambda *args: self.fail('Unexpected database read')))

    def test_original_pending_capture_is_separate_from_current_approved_rows(self):
        row = {'id': 'old', 'title': 'Synthetic activity', 'progress_id': 'original',
               'actual_hours': 9, 'planned_hours': 0, 'accepted': False}
        capture = {'id': 1, 'report_month': '2026-10', 'signer_role': 'learner',
            'signer_name': 'Synthetic signer', 'signed_at': '2026-10-31T12:00:00Z',
            'snapshot_digest': 'original-digest', 'signature_data': json.dumps({'url': '/original.png','rows':[row]})}
        current = {'month':'2026-10', 'rows':[{**row,'accepted':True}], 'actual_hours':9}
        original = deepcopy(current)
        with patch.object(reports, 'active', return_value=True), patch.object(reports.verified,'verify_signed_captures'):
            result=reports.separate_captures({'_profile':{'id':558}},current,
                query=lambda *args:[capture],month_state=monthly_logs.month_state)
        self.assertEqual(current, original)
        self.assertTrue(result['rows'][0]['accepted'])
        signed=result['signed_snapshots'][0]
        self.assertEqual(signed['rows'],[row])
        self.assertEqual(signed['actual_hours'],0)
        self.assertEqual(signed['snapshot_digest'],'original-digest')
        self.assertEqual(signed['student_signature']['url'],'/original.png')
        self.assertEqual(result['post_signature_approval_seconds'],32400)

    def test_live_fallback_precedes_even_a_valid_historical_cache_hit(self):
        with patch.object(reports,'active',return_value=True), \
             patch.object(monthly_actuals,'storage_available',side_effect=AssertionError('Protected cache must not be used')):
            self.assertIsNone(monthly_actuals.snapshot({'id':558}))

    def test_inactive_receipt_preserves_normal_cache_path(self):
        with patch.object(reports,'active',return_value=False), patch.object(monthly_actuals,'storage_available',return_value=False) as read:
            self.assertIsNone(monthly_actuals.snapshot({'id':123}))
            read.assert_called_once()
