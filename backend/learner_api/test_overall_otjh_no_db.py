"""Combined historical OTJ policy without real database or network access."""
import copy
import json
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.test import RequestFactory

from .free_course_credits import CreditConflict, reporting_allocations
from .overall_otjh import project_overall, read_overall, learner_overall_otjh
from .credit_identity import source_identity_keys


class OverallOtjhTests(unittest.TestCase):
    def setUp(self):
        self.programme = dict(id=10, learner_id=1, accepted=True, actual_seconds=3600,
                              reporting_month='2025-11', kind='component')
        self.mirror = {**self.programme, 'id': 11, 'actual_seconds': 1800,
                       'free_course_ref': 'course-a', 'free_component_ref': 'component-a'}
        self.credit = dict(id='credit-a', learner_id=1, actual_seconds=1800,
                           reporting_allocations=[dict(month='2025-10', seconds=600), dict(month='2025-11', seconds=1200)],
                           acceptance_status='accepted', lifecycle_status='active', award_mode='historical_import',
                           policy_scope='historical', progress_ids=[11])

    def test_counts_credit_once_without_adding_existing_free_course_mirror(self):
        before = copy.deepcopy([self.programme, self.mirror, self.credit])
        result = project_overall(1, [self.programme, self.mirror], [self.credit])
        self.assertEqual(result['status'], 'ready')
        self.assertEqual(result['actual_hours'], 1.5)
        self.assertEqual(result['programme_actual_hours'], 1)
        self.assertEqual(result['historical_free_course_hours'], .5)
        self.assertEqual([(r['month'], r['known_actual_seconds']) for r in result['months']], [('2025-10', '600'), ('2025-11', '4800')])
        self.assertEqual([self.programme, self.mirror, self.credit], before)

    def test_pending_rejected_and_archived_do_not_award(self):
        for change in ({'acceptance_status': 'pending'}, {'acceptance_status': 'rejected'}, {'lifecycle_status': 'archived'}):
            with self.subTest(change=change):
                result = project_overall(1, [self.programme], [{**self.credit, **change}])
                self.assertEqual(result['actual_hours'], 1)

    def test_programme_eligibility_is_not_inferred_from_free_course_acceptance(self):
        result = project_overall(1, [self.mirror], [self.credit])
        self.assertEqual(result['programme_actual_hours'], 0)
        self.assertEqual(result['actual_hours'], .5)

    def test_completed_or_authored_free_course_hours_are_not_an_award(self):
        result = project_overall(1, [{**self.mirror, 'completed': True, 'expected_otjh': 99}], [])
        self.assertEqual(result['actual_hours'], 0)

    def test_duplicate_credit_and_programme_overlap_fail_closed(self):
        for credits in ([self.credit, self.credit], [{**self.credit, 'progress_ids': [10]}]):
            with self.assertRaises(CreditConflict):
                project_overall(1, [self.programme], credits)

    def test_foreign_owner_is_rejected(self):
        with self.assertRaises(CreditConflict):
            project_overall(2, [], [self.credit])
        with self.assertRaises(CreditConflict):
            project_overall(2, [self.programme], [])

    def test_external_alias_cannot_duplicate_a_different_programme_row_id(self):
        programme = {**self.programme, 'source_system': 'journal', 'source_activity_id': 'original:42'}
        credit = {**self.credit, 'progress_ids': [], 'source_keys': list(source_identity_keys(1, programme))}
        with self.assertRaises(CreditConflict):
            project_overall(1, [programme], [credit])

    def test_original_source_reference_and_nested_aliases_are_checked(self):
        old = {'source_payload': {'original_source_ref': 'la:3:42'}}
        programme = {**self.programme, 'sources': [{'source_ref': 'la:3:42'}]}
        credit = {**self.credit, 'source_keys': list(source_identity_keys(1, old))}
        with self.assertRaises(CreditConflict):
            project_overall(1, [programme], [credit])

    def test_source_aliases_are_scoped_by_owner_and_do_not_duplicate_ledger_awards(self):
        source = dict(source_system='quiz', source_activity_id='attempt:42')
        self.assertFalse(source_identity_keys(1, source) & source_identity_keys(2, source))
        first = {**self.credit, 'source_keys': list(source_identity_keys(1, source))}
        second = {**first, 'id': 'another-credit'}
        with self.assertRaises(CreditConflict):
            project_overall(1, [], [first, second])
        self.assertEqual(project_overall(1, [], [first])['actual_hours'], .5)

    def test_unknown_duration_is_partial_not_verified_zero(self):
        result = project_overall(1, [self.programme], [{**self.credit, 'actual_seconds': None, 'reporting_allocations': None}])
        self.assertIsNone(result['actual_hours'])
        self.assertEqual(result['known_actual_hours'], 1)
        self.assertEqual(result['unresolved_credit_count'], 1)

    def test_missing_original_month_does_not_use_import_date(self):
        result = project_overall(1, [], [{**self.credit, 'reporting_allocations': None, 'occurred_at': '2026-12-12'}])
        self.assertEqual(result['status'], 'partial')
        self.assertEqual(result['months'], [])
        self.assertEqual(result['unattributed_free_course_seconds'], '1800')

    def test_held_or_unreviewed_scope_is_not_reported_complete(self):
        for flags in ({'held_credits': 2}, {'uncovered_courses': 1}):
            result = project_overall(1, [self.programme], [self.credit], **flags)
            self.assertEqual(result['status'], 'partial')
            self.assertIsNone(result['actual_hours'])
            self.assertEqual(result['known_actual_hours'], 1.5)

    def test_verified_zero_is_distinct_from_unknown(self):
        credit = {**self.credit, 'actual_seconds': 0, 'reporting_allocations': [dict(month='2025-11', seconds=0)]}
        self.assertEqual(project_overall(1, [], [credit])['actual_hours'], 0)

    def test_programme_unknown_duration_and_missing_month_are_partial(self):
        unknown = project_overall(1, [{**self.programme, 'actual_seconds': None}], [])
        self.assertEqual(unknown['status'], 'partial')
        self.assertIsNone(unknown['actual_hours'])
        missing_month = project_overall(1, [{**self.programme, 'reporting_month': None}], [])
        self.assertEqual(missing_month['status'], 'partial')
        self.assertEqual(missing_month['unattributed_programme_seconds'], '3600')
        self.assertEqual(missing_month['known_actual_hours'], 1)
        self.assertEqual(missing_month['months'], [])

    def test_zero_without_month_does_not_create_an_invalid_month_bucket(self):
        result = project_overall(1, [{**self.programme, 'actual_seconds': 0, 'reporting_month': ''}], [])
        self.assertEqual(result['status'], 'ready')
        self.assertEqual(result['actual_hours'], 0)
        self.assertEqual(result['months'], [])

    def test_invalid_programme_durations_fail_closed(self):
        for seconds in (-1, float('inf'), float('nan')):
            with self.subTest(seconds=seconds), self.assertRaises(CreditConflict):
                project_overall(1, [{**self.programme, 'actual_seconds': seconds}], [])

    def test_invalid_allocations_are_rejected(self):
        for parts in ([], [dict(month='2026-13', seconds=1800)], [dict(month='0000-01', seconds=1800)],
                      [dict(month='2026-01', seconds=True)], [dict(month='2026-01', seconds=1800.0)],
                      [dict(month='2026-01', seconds=1799)], [dict(month='2026-01', seconds=-1)],
                      [dict(month='2026-01', seconds=900)] * 2):
            with self.subTest(parts=parts), self.assertRaises(ValueError):
                reporting_allocations(parts, 1800)

    def test_missing_schema_returns_unavailable_before_querying_credits(self):
        cursor = Mock(); cursor.fetchone.return_value = (False,)
        connection = Mock(); connection.cursor.return_value.__enter__ = Mock(return_value=cursor)
        connection.cursor.return_value.__exit__ = Mock(return_value=False)
        with patch('learner_api.overall_otjh.connections', {'enrolment': connection}), patch('learner_api.overall_otjh.canonical.entries_for') as entries:
            self.assertEqual(read_overall({'id': 1})['status'], 'unavailable')
        self.assertEqual(cursor.execute.call_count, 1)
        entries.assert_not_called()


class OverallOtjhAccessTests(unittest.TestCase):
    def request(self, account, pk=101, kind='apprenticeship'):
        request = RequestFactory().get('/learner_api/overall-otjh/'+kind+'/'+str(pk)+'/')
        model = Mock(); model.DoesNotExist = type('Missing', (Exception,), {})
        model.all_learners.only.return_value.get.return_value = SimpleNamespace(pk=pk)
        with patch('login.permissions._auth_gate_enabled', return_value=True), patch('login.permissions.authenticate_request', return_value=account), \
             patch('learner_api.learner_detail.SOURCE_MODELS', {'apprenticeship': model, 'commercial': model}), \
             patch('learner_api.overall_otjh.canonical.require_profile', return_value={'id': 1, 'enrolment_id': pk}) as owner, \
             patch('learner_api.overall_otjh.read_overall', return_value={'status': 'ready', 'actual_hours': 0, 'months': []}) as read:
            response = learner_overall_otjh(request, kind=kind, pk=pk)
        return response, owner, read

    def test_owner_and_staff_access_both_learner_types(self):
        for kind in ('apprenticeship', 'commercial'):
            for role in ('learner', 'staff', 'admin'):
                with self.subTest(kind=kind, role=role):
                    response, owner, read = self.request(SimpleNamespace(role=role, subject_id=101), kind=kind)
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(response['Cache-Control'], 'private, no-store')
                    owner.assert_called_once_with(101)
                    read.assert_called_once_with({'id': 1, 'enrolment_id': 101})

    def test_foreign_learner_cannot_probe_owner(self):
        response, owner, read = self.request(SimpleNamespace(role='learner', subject_id=102))
        self.assertEqual(response.status_code, 404)
        owner.assert_not_called(); read.assert_not_called()

    def test_unallowed_role_cannot_read(self):
        response, owner, read = self.request(SimpleNamespace(role='employer', subject_id=101))
        self.assertEqual(response.status_code, 403)
        owner.assert_not_called(); read.assert_not_called()

    def test_unknown_kind_is_not_silently_routed(self):
        response, owner, read = self.request(SimpleNamespace(role='learner', subject_id=101), kind='unknown')
        self.assertEqual(response.status_code, 404)
        owner.assert_not_called(); read.assert_not_called()
