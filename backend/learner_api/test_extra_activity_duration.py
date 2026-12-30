"""Pure duration regressions: no Django, database or network required."""
from decimal import Decimal
import unittest

from .extra_activity_duration import approval_minutes, approved_seconds, source_minutes


class ExtraActivityDurationTests(unittest.TestCase):
    def historical(self, hours):
        minutes = Decimal(hours) * 60
        return {'requested_minutes': minutes, 'approved_minutes': minutes,
                'source_reflection_id': 'synthetic-source',
                'reflection_payload': {'id': 'synthetic-source', 'actual_time_hours': hours}}

    def test_numeric_storage_preserves_existing_whole_minute_approvals(self):
        row = {'requested_minutes': Decimal('480'), 'approved_minutes': Decimal('420')}
        self.assertEqual(approval_minutes(row, 420), 420)
        self.assertEqual(approved_seconds(row), 25200)

    def test_exact_fractional_import_is_not_truncated_to_minutes(self):
        row = self.historical('7.47')
        self.assertEqual(approval_minutes(row, row['requested_minutes']), Decimal('448.20'))
        self.assertEqual(approved_seconds(row), 26892)

    def test_long_import_keeps_original_precision(self):
        row = self.historical('54.589999999999996')
        self.assertEqual(source_minutes(row), Decimal('3275.399999999999760'))
        self.assertEqual(approved_seconds(row), 196524)

    def test_unverified_fraction_is_rejected(self):
        row = self.historical('7.47')
        for change in ({'source_reflection_id': None}, {'reflection_payload': {}},
                       {'reflection_payload': {'id': 'different', 'actual_time_hours': '7.47'}}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                approval_minutes({**row, **change}, row['requested_minutes'])

    def test_source_receipt_cannot_justify_a_different_fraction(self):
        row = self.historical('7.47')
        with self.assertRaises(ValueError):
            approval_minutes(row, Decimal('448.1'))
        with self.assertRaises(ValueError):
            approval_minutes({**row, 'requested_minutes': Decimal('449.2')}, Decimal('449.2'))

    def test_invalid_or_excessive_approvals_are_rejected(self):
        row = {'requested_minutes': Decimal('480')}
        for value in (True, False, 1.5, '420', 'NaN', 'Infinity', '-1', 0, 481, None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                approval_minutes(row, value)

    def test_historical_partial_whole_minute_approval_remains_supported(self):
        self.assertEqual(approval_minutes(self.historical('54.589999999999996'), 3000), 3000)
