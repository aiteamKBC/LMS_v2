"""Synthetic regression contracts for current hours, not historical evidence."""
from copy import deepcopy
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

from . import canonical_learning as canonical, module_hours, live_session_progress as live
from .catalogue_fact_encoding import PROGRESS_FIELDS, restore_fact
from .training_plan_dashboard import _canonical_module_progress


class AttendanceProjectionCorrectionTests(SimpleTestCase):
    def primary(self, **values):
        return dict(dict(id=1, module_ref=None, module_title='Original historical title',
                    component_ref=None, accepted=True, actual_seconds=9000,
                    actual_basis='live_attendance_credit', attendance_occurrence_id='O',
                    attendance_module_id='M', ksbs=['K1']), **values)

    def credit(self):
        return dict(componentId='LIVE', moduleId='M', occurrenceId='O', hours=2.5,
                    verifiedSeconds=8000)

    def test_primary_uses_verified_module_identity_without_moving_ksb_evidence(self):
        records = [self.primary()]
        original = deepcopy(records)
        modules = [dict(id='M', title='Current title'), dict(id='H', title='Original historical title')]
        result = _canonical_module_progress(records, modules)
        self.assertEqual(result['M']['hours']['actual'], 2.5)
        self.assertEqual(result['H']['hours']['actual'], 0)
        self.assertEqual(result['M']['ksb']['total'], 0)
        self.assertEqual(result['H']['ksb']['achievedCodes'], ['K1'])
        self.assertEqual(records, original)

    def test_current_module_and_staff_summary_share_the_occurrence_allocation(self):
        primary = self.primary()
        duplicate = dict(id=2, module_ref='M', component_ref='LIVE', accepted=True,
                         actual_seconds=0, attendance_occurrence_id='O')
        records = [primary, duplicate]
        module = dict(id='M', title='Current title')
        metric = _canonical_module_progress(records, [module])
        card = live.supplement_module_hours(metric, records, [self.credit()])
        staff = module_hours.module_hour_summary(records, module, [dict(id='LIVE')])
        self.assertEqual(card['M']['hours']['actual'], 2.5)
        self.assertEqual(staff['actual'], 2.5)

    def test_blank_saved_module_does_not_add_a_second_occurrence(self):
        record = self.primary()
        metric = {'M': {'hours': {'actual': 2.5}}}
        self.assertEqual(live.supplement_module_hours(metric, [record], [self.credit()]), metric)

    def test_shared_delivery_does_not_recredit_the_same_occurrence_on_another_module(self):
        records = [self.primary()]
        metric = _canonical_module_progress(records, [dict(id='M'), dict(id='SHARED')])
        other = dict(self.credit(), moduleId='SHARED', componentId='OTHER')
        result = live.supplement_module_hours(metric, records, [other, self.credit()])
        self.assertEqual(result['M']['hours']['actual'], 2.5)
        self.assertEqual(result['SHARED']['hours']['actual'], 0)

    def test_zero_duplicate_without_a_positive_allocation_does_not_suppress_credit(self):
        record = dict(id=2, module_ref='M', component_ref='LIVE', accepted=True,
                      actual_seconds=0, attendance_occurrence_id='O')
        result = live.supplement_module_hours({'M': {'hours': {'actual': 0}}}, [record], [self.credit()])
        self.assertEqual(result['M']['hours']['actual'], 2.5)

    def test_unverified_module_alias_does_not_move_ordinary_progress(self):
        record = dict(id=1, module_ref='H', attendance_module_id='M',
                      actual_seconds=3600, accepted=True)
        result = _canonical_module_progress([record], [dict(id='M'), dict(id='H')])
        self.assertEqual(result['M']['hours']['actual'], 0)
        self.assertEqual(result['H']['hours']['actual'], 1)

    def test_catalogue_presence_uses_policy_credit_instead_of_scheduled_duration(self):
        cursor = MagicMock()
        cursor.fetchall.return_value = [('LIVE', 'M', 'Synthetic session', 'O',
                                        datetime(2026, 1, 1, tzinfo=timezone.utc), 8000, True)]
        connection = MagicMock()
        connection.cursor.return_value.__enter__.return_value = cursor
        source = SimpleNamespace(id=11, _case_file_profile=SimpleNamespace(pk=1, enrolment_id=11),
                                 _canonical_profile={'id': 1})
        with patch.object(live, 'connections', {'enrolment': connection}), \
             patch.object(live, 'read_manual_live_credits', return_value=({}, [])):
            credits = live.read_catalogue_live_credits(source, [dict(type='live_session', componentId='LIVE', moduleId='M')])
        self.assertEqual(credits[0]['hours'] * 3600, 9000)

    def test_compact_facts_preserve_free_course_partition_and_exact_seconds(self):
        records = [dict(id=1, actual_seconds=600, accepted=True),
                   dict(id=2, actual_seconds=7200, accepted=True, free_course_ref='FREE'),
                   dict(id=3, actual_seconds=3600, accepted=True, free_component_ref='ACTIVITY')]
        decoded = [restore_fact([row.get(field) for field in PROGRESS_FIELDS], PROGRESS_FIELDS) for row in records]
        programme = canonical.main_programme_records(decoded)
        self.assertEqual(sum(canonical.recorded_seconds(row) for row in programme), 600)
        self.assertEqual(sum(canonical.recorded_seconds(row) for row in decoded if canonical.is_free_course_record(row)), 10800)
        self.assertEqual(len(PROGRESS_FIELDS), len(set(PROGRESS_FIELDS)))
