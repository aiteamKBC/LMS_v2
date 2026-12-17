"""Canonical Overall reporting without a database, migrations or network."""
import copy
import json
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.test import RequestFactory
from .overall_otjh import project_overall, read_overall, learner_overall_otjh
from .canonical_learning import overall_facts_for
from .credit_identity import source_identity_keys


class OverallOtjhTests(unittest.TestCase):
    def setUp(self):
        self.programme = dict(id=10, learner_id=1, accepted=True, actual_seconds=3600,
                              reporting_month='2025-11', kind='component')
        self.free = {**self.programme, 'id': 11, 'actual_seconds': 1800,
                     'free_course_ref': 'course-a', 'free_component_ref': 'component-a'}

    def issue(self, record, code):
        result = project_overall(1, [record])
        self.assertEqual(result['status'], 'partial')
        self.assertIsNone(result['actual_hours'])
        self.assertIn({'code': code, 'count': 1}, result['issues'])
        return result

    def test_existing_ledger_is_the_only_award_authority(self):
        records = [self.programme, self.free]
        before = copy.deepcopy(records)
        result = project_overall(1, records)
        self.assertEqual(result['actual_hours'], 1.5)
        self.assertEqual(result['programme_actual_hours'], 1)
        self.assertEqual(result['historical_free_course_hours'], .5)
        self.assertEqual(result['months'][0]['known_actual_seconds'], '5400')
        self.assertIsNone(result['unreviewed_course_count'])
        self.assertEqual(records, before)

    def test_completion_authored_hours_and_unaccepted_sources_do_not_award(self):
        result = project_overall(1, [{**self.free, 'accepted': False, 'completed': True,
                                    'expected_otjh': 99, 'actual_seconds': 999999}])
        self.assertEqual(result['actual_hours'], 0)

    def test_archived_progress_does_not_award(self):
        result = project_overall(1, [{**self.free, 'deleted_at': '2026-01-01'}])
        self.assertEqual(result['actual_hours'], 0)

    def test_history_is_not_dependent_on_current_assignment_or_catalogue(self):
        result = read_overall({'id': 1}, records=[self.free])
        self.assertEqual(result['actual_hours'], .5)

    def test_repeated_identical_progress_is_counted_once(self):
        self.assertEqual(project_overall(1, [self.free, copy.deepcopy(self.free)])['actual_hours'], .5)

    def test_conflicting_copies_of_same_id_are_withheld(self):
        result = project_overall(1, [self.free, {**self.free, 'actual_seconds': 1}, self.programme])
        self.assertEqual(result['known_actual_hours'], 1)
        self.assertEqual(result['issues'], [{'code': 'ambiguous_identity', 'count': 1}])
        self.assertIsNone(result['actual_hours'])

    def test_conflicting_acceptance_cannot_be_hidden_by_input_order(self):
        for records in ([{**self.free, 'accepted': False}, self.free],
                        [self.free, {**self.free, 'accepted': False}]):
            self.assertEqual(project_overall(1, records)['status'], 'partial')

    def test_source_overlap_withholds_both_awards_instead_of_picking_latest(self):
        alias = dict(source_system='journal', source_activity_id='original:42')
        result = project_overall(1, [{**self.programme, **alias}, {**self.free, **alias}])
        self.assertIsNone(result['actual_hours'])
        self.assertEqual(result['known_actual_seconds'], '0')
        self.assertEqual(result['unresolved_record_count'], 2)

    def test_canonical_key_collision_is_reported_not_summed(self):
        result = project_overall(1, [{**r, 'canonical_activity_key': 'one-activity'} for r in (self.free, self.programme)])
        self.assertEqual(result['known_actual_seconds'], '0')
        self.assertEqual(result['unresolved_record_count'], 2)

    def test_original_progress_alias_is_resolved_across_different_ids(self):
        result = project_overall(1, [self.programme, {**self.free, 'source_payload': {'original_source_ref': 'progress:10'}}])
        self.assertEqual(result['unresolved_record_count'], 2)

    def test_multiple_source_links_do_not_multiply_an_award(self):
        sources = [dict(learner_id=1, source_system='journal', source_activity_id='x')]*3
        result = project_overall(1, [{**self.free, 'sources': sources}])
        self.assertEqual(result['actual_hours'], .5)

    def test_nested_source_alias_and_history_collision(self):
        source = dict(learner_id=1, source_system='old_lms', source_activity_id='x')
        history = {**source, 'canonical_progress_id': 11}
        result = project_overall(1, [{**self.programme, 'sources': [source]},
                                     {**self.free, 'historical_components': [history]}])
        self.assertEqual(result['unresolved_record_count'], 2)

    def test_alias_collision_chain_withholds_every_member(self):
        a = dict(learner_id=1, source_system='s', source_activity_id='a')
        b = dict(learner_id=1, source_system='s', source_activity_id='b')
        rows = [{**self.programme, 'sources': [a]}, {**self.free, 'sources': [a,b]},
                {**self.free, 'id': 12, 'sources': [b]}]
        self.assertEqual(project_overall(1, rows)['unresolved_record_count'], 3)

    def test_foreign_owner_is_rejected(self):
        with self.assertRaises(ValueError):
            project_overall(2, [self.free])
        for field, fact in [('sources', dict(learner_id=2)),
                            ('historical_components', dict(learner_id=2, canonical_progress_id=11))]:
            with self.subTest(field=field), self.assertRaises(ValueError):
                project_overall(1, [{**self.free, field: [fact]}])

    def test_unknown_duration_is_partial_not_verified_zero(self):
        result = self.issue({**self.free, 'actual_seconds': None}, 'unknown_duration')
        self.assertEqual(result['known_actual_seconds'], '0')

    def test_invalid_durations_are_explicitly_reported(self):
        for value in (-1, True, 'bad', 1.5, float('inf'), float('nan')):
            with self.subTest(value=value):
                self.issue({**self.free, 'actual_seconds': value}, 'invalid_duration')

    def test_verified_zero_is_valid(self):
        self.assertEqual(project_overall(1, [{**self.free, 'actual_seconds': 0}])['actual_hours'], 0)

    def test_missing_month_does_not_use_import_or_submission_date(self):
        result = self.issue({**self.free, 'reporting_month': '', 'submitted_at': '2026-12-13T10:00:00Z'}, 'missing_reporting_month')
        self.assertEqual(result['unattributed_free_course_seconds'], '1800')
        self.assertEqual(result['known_actual_hours'], .5)
        self.assertEqual(result['months'], [])

    def test_original_month_is_not_reallocated_by_a_later_import(self):
        result = project_overall(1, [{**self.free, 'submitted_at': '2026-12-13T10:00:00Z', 'declared_completed_at': '2026-12-01T10:00:00Z'}])
        self.assertEqual(result['months'][0]['month'], '2025-11')

    def segments(self):
        return [dict(progress_id=11, learner_id=1, segment_order=1, actual_seconds=600, reporting_month='2025-10'),
                dict(progress_id=11, learner_id=1, segment_order=2, actual_seconds=1200, reporting_month='2025-11')]

    def test_original_segments_are_allocations_not_additional_hours(self):
        record = {**self.free, 'segments': self.segments()}
        before = copy.deepcopy(record)
        result = project_overall(1, [record])
        self.assertEqual(result['actual_hours'], .5)
        self.assertEqual([m['known_actual_seconds'] for m in result['months']], ['600', '1200'])
        self.assertEqual(record, before)

    def test_two_distinct_segments_in_same_month_are_valid(self):
        parts = self.segments(); parts[0]['reporting_month']='2025-11'
        result = project_overall(1, [{**self.free, 'segments': parts}])
        self.assertEqual(len(result['months']), 1)
        self.assertEqual(result['months'][0]['known_actual_seconds'], '1800')

    def test_mismatched_segments_preserve_ledger_total_without_inventing_allocation(self):
        parts = self.segments(); parts[1]['actual_seconds']=1
        result = self.issue({**self.free, 'segments': parts}, 'allocation_total_mismatch')
        self.assertEqual(result['known_actual_seconds'], '1800')
        self.assertEqual(result['unattributed_free_course_seconds'], '1800')
        self.assertEqual(result['months'], [])

    def test_duplicate_segment_order_is_not_silently_deduplicated(self):
        parts = self.segments(); parts[1]['segment_order']=1
        self.issue({**self.free, 'segments': parts}, 'ambiguous_allocation')

    def test_invalid_segments_fail_closed(self):
        for changes in ({'actual_seconds': None}, {'actual_seconds': -1}, {'actual_seconds': True},
                        {'reporting_month': '2026-13'}, {'reporting_month': '0000-01'}):
            parts = self.segments(); parts[0].update(changes)
            with self.subTest(changes=changes):
                self.issue({**self.free, 'segments': parts}, 'invalid_allocation')

    def test_segment_owner_and_parent_are_checked(self):
        for changes in ({'learner_id': 2}, {'progress_id': 10}):
            parts = self.segments(); parts[0].update(changes)
            with self.assertRaises(ValueError):
                project_overall(1, [{**self.free, 'segments': parts}])

    def test_bad_lineage_is_reported_without_exposing_payload(self):
        result = self.issue({**self.free, 'source_payload': '{bad-private-value'}, 'invalid_source_identity')
        self.assertNotIn('bad-private-value', json.dumps(result))

    def test_unrepresented_facts_are_not_reported_as_zero_entitlement(self):
        for coverage, code in [({'unrepresented_sources': 2}, 'accepted_source_without_ledger'),
                               ({'unrepresented_completions': 2}, 'free_course_completion_without_ledger')]:
            result = project_overall(1, [self.programme], **coverage)
            self.assertIsNone(result['actual_hours'])
            self.assertEqual(result['known_actual_hours'], 1)
            self.assertIn({'code': code, 'count': 2}, result['issues'])

    def test_source_alias_namespace_is_still_owner_scoped(self):
        source = dict(source_system='quiz', source_activity_id='attempt:42')
        self.assertFalse(source_identity_keys(1, source) & source_identity_keys(2, source))

    def test_invalid_native_course_identity_is_reported(self):
        self.issue({**self.free, 'free_component_ref': None}, 'ambiguous_course_identity')

    def test_reader_uses_existing_canonical_facts_without_credit_schema_probe(self):
        with patch('learner_api.overall_otjh.canonical.overall_facts_for', return_value=([self.free], {'unrepresented_sources': 1})) as facts:
            result = read_overall({'id': 1}, database='enrolment')
        facts.assert_called_once_with({'id': 1}, database='enrolment')
        self.assertEqual(result['known_actual_hours'], .5)
        self.assertIsNone(result['actual_hours'])

    def test_one_owner_scoped_read_loads_allocations_and_coverage(self):
        cursor = Mock(); cursor.fetchone.return_value=(json.dumps([self.free]), 2, 3)
        connection = Mock(); connection.cursor.return_value.__enter__=Mock(return_value=cursor)
        connection.cursor.return_value.__exit__=Mock(return_value=False)
        with patch('django.db.connections', {'enrolment': connection}):
            records, coverage = overall_facts_for({'id': 1})
        self.assertEqual(records, [self.free])
        self.assertEqual(coverage, {'unrepresented_sources': 2, 'unrepresented_completions': 3})
        cursor.execute.assert_called_once()
        sql, params = cursor.execute.call_args.args
        self.assertEqual(params, [1,1,1])
        self.assertNotIn('free_course_credits', sql)
        self.assertNotIn('free_course_credit_policy_versions', sql)
        self.assertNotIn('SELECT *', sql)
        self.assertNotIn('FOR UPDATE', sql)
        self.assertIn('learner_activity_reporting_segments', sql)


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

    def test_signed_out_caller_cannot_probe_owner(self):
        response, owner, read = self.request(None)
        self.assertEqual(response.status_code, 401)
        owner.assert_not_called(); read.assert_not_called()

    def test_write_methods_are_refused_before_authentication_or_reads(self):
        request = RequestFactory().post('/learner_api/overall-otjh/apprenticeship/101/')
        with patch('learner_api.overall_otjh.read_overall') as read:
            response = learner_overall_otjh(request, kind='apprenticeship', pk=101)
        self.assertEqual(response.status_code, 405)
        read.assert_not_called()

    def test_unallowed_role_cannot_read(self):
        response, owner, read = self.request(SimpleNamespace(role='employer', subject_id=101))
        self.assertEqual(response.status_code, 403)
        owner.assert_not_called(); read.assert_not_called()

    def test_unknown_kind_is_not_silently_routed(self):
        response, owner, read = self.request(SimpleNamespace(role='learner', subject_id=101), kind='unknown')
        self.assertEqual(response.status_code, 404)
        owner.assert_not_called(); read.assert_not_called()
