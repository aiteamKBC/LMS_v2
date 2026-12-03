"""Frozen attendance remains visible in Weekly Learning without new OTJ credit."""
from copy import deepcopy
from unittest import TestCase

from coach_api.weekly_live_attendance import attribute_live_activity_records, add_live_activity_hours
from learner_api.attendance_otjh import projection
from learner_api.monthly_log_attendance import SOURCE
from learner_api.weekly_hours import module_activity_hours, selected_activity_hours, activity_hours_index


class WeeklyAttendanceHoursTests(TestCase):
    def setUp(self):
        self.credit = {'moduleId': 'MODULE', 'componentId': 'LIVE', 'occurrenceId': 'OCC',
                       'hours': 2.5, 'verifiedSeconds': 6960, 'otjhFrozen': True}
        self.capture = {'source_system': SOURCE, 'source_ref': 'attendance:OCC',
                        'actual_hours': 2.5, 'accepted': True, 'reporting_month': '2026-10'}
        self.modules = [{'id': 'MODULE'}]
        self.components = [{'id': 'LIVE'}]

    def records(self, **changes):
        return projection([], {'lectures': [], 'protected': {'2026-10': {}},
                               'frozen_rows': [{**self.capture, **changes}]})

    def hours(self, records, credits):
        attributed = attribute_live_activity_records(records, credits)
        buckets = module_activity_hours(attributed, self.modules)
        return add_live_activity_hours(buckets, attributed, credits)['MODULE']

    def test_signed_attendance_supplies_activity_and_week_hours_once(self):
        records = self.records()
        original = deepcopy(records)
        credit = deepcopy(self.credit)
        attributed = attribute_live_activity_records(records, [credit])
        hours = self.hours(attributed, [credit])
        self.assertEqual(activity_hours_index(hours, self.components), {'LIVE': 2.5})
        self.assertEqual(selected_activity_hours(hours, self.components), 2.5)
        self.assertEqual(sum(r['actual_seconds'] for r in attributed), 9000)
        self.assertEqual(attributed[0]['attendance_row'], self.capture)
        self.assertEqual(records, original)
        self.assertEqual(credit, self.credit)
        self.assertEqual(attribute_live_activity_records(attributed, [credit]), attributed)

    def test_historical_amount_is_not_recalculated_to_current_credit(self):
        hours = self.hours(self.records(actual_hours=2), [self.credit])
        self.assertEqual(hours['components']['LIVE'], 2)

    def test_missing_signed_allocation_does_not_create_hours(self):
        self.assertEqual(self.hours([], [self.credit])['components'].get('LIVE', 0), 0)

    def test_unaccepted_or_unrelated_snapshot_is_not_attributed(self):
        for changes in ({'accepted': False}, {'source_ref': 'attendance:OTHER'},
                        {'source_ref': 'canonical:OCC'}, {'source_system': 'another_source'}):
            with self.subTest(changes=changes):
                records = self.records(**changes)
                self.assertEqual(attribute_live_activity_records(records, [self.credit]), records)

    def test_ambiguous_occurrence_is_not_assigned_to_either_activity(self):
        for changes in ({'componentId': 'SECOND'}, {'moduleId': 'OTHER_MODULE'}):
            with self.subTest(changes=changes):
                records = self.records()
                credits = [self.credit, {**self.credit, **changes}]
                self.assertEqual(attribute_live_activity_records(records, credits), records)

    def test_existing_other_module_identity_is_preserved(self):
        records = [{**self.records()[0], 'module_ref': 'OTHER_MODULE'}]
        self.assertEqual(attribute_live_activity_records(records, [self.credit]), records)

    def test_duplicate_credit_does_not_duplicate_hours(self):
        self.assertEqual(self.hours(self.records(), [self.credit, self.credit])['components']['LIVE'], 2.5)

    def test_existing_open_month_projection_keeps_one_credit(self):
        credit = {**self.credit, 'otjhFrozen': False}
        record = {'id': 1, 'module_ref': 'MODULE', 'component_ref': 'OLD_CARD',
                  'attendance_occurrence_id': 'OCC', 'actual_basis': 'live_attendance_credit',
                  'actual_seconds': 9000, 'accepted': True, 'reporting_month': '2026-11'}
        self.assertEqual(self.hours([record], [credit])['components']['LIVE'], 2.5)
