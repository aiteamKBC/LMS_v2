"""Synthetic retirement admission and preservation; no database connections."""
from copy import deepcopy
import unittest
from restore_my_progress_retired_evidence import admission, expected_rows, verify, finalized_zero_reference, native_month


def graphs():
    progress = dict(id=1, learner_id=9, source_system='old_lms', source_activity_id='reading:7',
                    source_attempt_key='', kind='reading', accepted=True, actual_seconds=900,
                    reporting_month='2026-11', deleted_at=None)
    source = dict(id=2, learner_id=9, canonical_progress_id=1, source_system='old_lms',
                  source_activity_id='reading:7', source_attempt_key='', reporting_month='2026-11', deleted_at=None)
    journal = dict(id=3, learner_id=9, source_id=2, progress_id=1, category='reading',
                   source_ref='legacy:7', group_id=4, activity_id=7, month='2026-11', deleted_at=None)
    target = dict(uuid='synthetic-owner', progress=progress, sources=[source], journal=[journal],
                  segments=[dict(id=4, progress_id=1, learner_id=9, actual_seconds=900)])
    reference = deepcopy(target)
    for row in (reference['progress'], *reference['sources'], *reference['journal']):
        row['deleted_at'] = '2026-12-01T12:00:00Z'
    return reference, target


class RetiredEvidenceTests(unittest.TestCase):
    def test_missing_month_requires_original_dates_and_no_existing_history(self):
        a,b=graphs()
        for row in (a,b):
            row['journal']=[];row['segments']=[]
            for p in [row['progress'],*row['sources']]:p['deleted_at']=None
        for p in [b['progress'],*b['sources']]:p['reporting_month']=''
        b['progress'].update(actual_seconds=None,accepted=False)
        options=dict(hours_reference=True,restore_missing_month=True)
        self.assertIsNone(admission(a,b,**options))
        after=expected_rows({1:a},{1:b},**options)[1]
        self.assertEqual(after['progress']['reporting_month'],'2026-11')
        b['progress']['reporting_month']='2026-10'
        self.assertIsNotNone(admission(a,b,**options))

    def test_multi_source_hours_requires_exact_graph_and_allocations(self):
        a,b=graphs()
        for graph in (a,b):
            for row in [graph['progress'],*graph['sources'],*graph['journal']]:row['deleted_at']=None
            graph['sources'].append({**graph['sources'][0],'id':7,'source_activity_id':'reading:9'})
        options=dict(hours_reference=True,multi_source_hours=True)
        self.assertIsNone(admission(a,b,**options))
        self.assertIsNotNone(admission(a,b,hours_reference=True))
        b['segments'][0]['actual_seconds']=901
        self.assertEqual(admission(a,b,**options),'allocated_history_requires_separate_review')

    def test_kbc_retirement_requires_explicit_mode_and_nonempty_exact_key(self):
        a, b = graphs()
        for graph in (a, b):
            graph['progress'].update(kind='attendance', source_system='kbc_attendance', kbc_attendance_key='event:7')
            graph['sources'][0]['source_system'] = 'kbc_attendance'
            graph['journal'] = []
        modes = dict(linked_retirements=True, legacy_attendance_retirements=True)
        self.assertIsNone(admission(a, b, **modes))
        self.assertIsNotNone(admission(a, b, linked_retirements=True))
        result = expected_rows({1: a}, {1: b})[1]
        self.assertEqual(result['progress']['actual_seconds'], b['progress']['actual_seconds'])
        self.assertEqual(result['segments'], b['segments'])
        for key in (None, '', 'different'):
            changed = deepcopy(b)
            changed['progress']['kbc_attendance_key'] = key
            self.assertIsNotNone(admission(a, changed, **modes))
        a['progress']['kbc_attendance_key'] = b['progress']['kbc_attendance_key'] = None
        self.assertIsNotNone(admission(a, b, **modes))

    def test_native_lock_month_uses_business_completion_date_without_mutating_record(self):
        row = {'kind': 'quiz', 'source_system': '', 'reporting_month': None,
               'submitted_at': '2026-09-30T23:30:00Z'}
        before = deepcopy(row)
        self.assertEqual(native_month(row), '2026-10')
        self.assertEqual(row, before)
        self.assertIsNone(native_month({**row, 'submitted_at': 'invalid'}))

    def test_native_retirement_requires_exact_attempt_identity_and_no_links(self):
        a, b = graphs()
        for graph in (a, b):
            graph['sources'] = []; graph['journal'] = []; graph['segments'] = []
            graph['progress'].update(source_system='', kind='video', component_ref='synthetic-video',
                                     submitted_at='2026-11-02T12:00:00Z', started_at='2026-11-02T11:00:00Z')
        self.assertIsNone(admission(a, b, native_retirements=True))
        result = expected_rows({1: a}, {1: b})[1]
        self.assertEqual(result['progress']['actual_seconds'], b['progress']['actual_seconds'])
        for field in ('submitted_at', 'started_at', 'component_ref'):
            changed = deepcopy(b)
            changed['progress'][field] = 'different'
            self.assertIsNotNone(admission(a, changed, native_retirements=True))
        self.assertIsNotNone(admission(a, b))

    def test_finalized_exception_is_bounded_to_four_same_owner_accepted_aptem_zero_references(self):
        source, target = {}, {}
        for i in range(4):
            a, b = graphs()
            for graph in (a, b):
                graph['progress'].update(id=i, source_system='aptem', kind='additional_job_activity')
            a['progress']['actual_seconds'] = 0
            source[i], target[i] = a, b
        self.assertTrue(finalized_zero_reference(source, target))
        for change in ('owner', 'kind', 'source_hours', 'unaccepted'):
            a, b = deepcopy(source), deepcopy(target)
            if change == 'owner': b[0]['uuid'] = 'another-owner'
            if change == 'kind': b[0]['progress']['kind'] = 'assignment'
            if change == 'source_hours': a[0]['progress']['actual_seconds'] = 1
            if change == 'unaccepted': a[0]['progress']['accepted'] = False
            self.assertFalse(finalized_zero_reference(a, b))
        self.assertFalse(finalized_zero_reference({0: source[0]}, {0: target[0]}))

    def test_legacy_attendance_retirement_requires_exact_source_and_explicit_mode(self):
        a, b = graphs()
        for graph in (a, b):
            graph['progress'].update(kind='attendance', source_system='journal', kbc_attendance_key='synthetic-key')
            graph['sources'][0]['source_system'] = 'journal'
            graph['journal'][0]['category'] = 'attendance'
        self.assertIsNotNone(admission(a, b, linked_retirements=True))
        self.assertIsNone(admission(a, b, linked_retirements=True, legacy_attendance_retirements=True))
        b['progress']['kbc_attendance_key'] = 'different-key'
        self.assertIsNotNone(admission(a, b, linked_retirements=True, legacy_attendance_retirements=True))

    def test_attendance_retirement_cannot_modify_hours_or_other_kinds(self):
        a, b = graphs()
        self.assertIsNotNone(admission(a, b, linked_retirements=True, legacy_attendance_retirements=True))
        self.assertIsNotNone(admission(a, b, hours_reference=True, legacy_attendance_retirements=True))

    def test_linked_retirement_preserves_active_sibling_and_all_allocations(self):
        a, b = graphs()
        sibling = {**b['sources'][0], 'id': 5, 'source_activity_id': 'reading:8'}
        for graph in (a, b):
            graph['sources'].append(deepcopy(sibling))
            graph['journal'].append({**b['journal'][0], 'id': 6, 'source_id': 5})
        self.assertIsNone(admission(a, b, linked_retirements=True))
        result = expected_rows({1: a}, {1: b})[1]
        self.assertIsNone(result['sources'][1]['deleted_at'])
        self.assertIsNone(result['journal'][1]['deleted_at'])
        self.assertEqual(result['segments'], b['segments'])
        self.assertEqual(result['progress']['actual_seconds'], b['progress']['actual_seconds'])
        self.assertEqual(admission(a, b), 'graph_cardinality')

    def test_linked_retirement_never_revives_retired_sibling_or_changes_pointer(self):
        for change in ('retired_sibling', 'wrong_pointer', 'source_active'):
            a, b = graphs()
            if change == 'retired_sibling':
                a['sources'][0]['deleted_at'] = None
                b['sources'][0]['deleted_at'] = '2026-10-01T00:00:00Z'
            elif change == 'wrong_pointer':
                a['journal'][0]['source_id'] = b['journal'][0]['source_id'] = 99
            else:
                a['progress']['deleted_at'] = None
            self.assertIsNotNone(admission(a, b, linked_retirements=True))

    def test_linked_retirement_keeps_already_matching_retirement(self):
        a, b = graphs()
        b['journal'][0]['deleted_at'] = a['journal'][0]['deleted_at']
        self.assertIsNone(admission(a, b, linked_retirements=True))
        self.assertEqual(expected_rows({1: a}, {1: b})[1]['journal'], b['journal'])

    def test_linked_retirement_cannot_enable_multi_source_hour_changes(self):
        a, b = graphs()
        self.assertEqual(admission(a, b, linked_retirements=True, hours_reference=True), 'incompatible_modes')

    def test_retirement_retains_saved_hours_allocations_and_inputs(self):
        a, b = graphs()
        original = deepcopy((a, b))
        a['progress']['actual_seconds'] = 600
        a['progress']['reporting_month'] = '2026-10'
        self.assertIsNone(admission(a, b))
        result = expected_rows({1: a}, {1: b})
        self.assertEqual(result[1]['progress']['actual_seconds'], 900)
        self.assertEqual(result[1]['segments'], b['segments'])
        self.assertEqual(b, original[1])
        verify(result, result)

    def test_wrong_owner_and_source_lineage_are_rejected(self):
        for group, field, value in (('progress', 'source_activity_id', 'reading:8'),
                                    ('sources', 'learner_id', 10), ('journal', 'source_id', 77)):
            a, b = graphs()
            row = b[group] if group == 'progress' else b[group][0]
            row[field] = value
            self.assertIsNotNone(admission(a, b))

    def test_free_assignment_and_attendance_remain_excluded(self):
        for field, value in (('free_course_ref', 'FREE'), ('free_component_ref', 'FREE1'),
                             ('kind', 'assignment'), ('kind', 'attendance')):
            a, b = graphs()
            a['progress'][field] = b['progress'][field] = value
            self.assertIsNotNone(admission(a, b))

    def test_live_source_or_retired_target_is_not_admitted(self):
        for side, group, value in (('source', 'sources', None), ('source', 'journal', None),
                                    ('target', 'progress', '2026-11-01T00:00:00Z')):
            a, b = graphs()
            row = a if side == 'source' else b
            row = row[group] if group == 'progress' else row[group][0]
            row['deleted_at'] = value
            self.assertIsNotNone(admission(a, b))

    def test_unrelated_duration_or_segment_write_fails_verification(self):
        a, b = graphs()
        expected = expected_rows({1: a}, {1: b})
        for changed in ('progress', 'segments'):
            actual = deepcopy(expected)
            row = actual[1][changed] if changed == 'progress' else actual[1][changed][0]
            row['actual_seconds'] = 600
            with self.assertRaises(ValueError):
                verify(actual, expected)
        for field in ('component_title', 'feed_title'):
            actual = deepcopy(expected)
            actual[1]['progress'][field] = 'Unexpected regenerated title'
            with self.assertRaises(ValueError):
                verify(actual, expected)

    def test_audit_timestamp_changes_are_allowed_without_weakening_other_fields(self):
        a, b = graphs()
        expected = expected_rows({1: a}, {1: b})
        actual = deepcopy(expected)
        actual[1]['progress']['ssot_updated_at'] = '2026-12-27T12:00:00Z'
        verify(actual, expected)

    def test_hours_reference_preserves_source_payload_and_changes_exact_current_time(self):
        a, b = graphs()
        a['segments'] = b['segments'] = []
        for row in (a['progress'], *a['sources'], *a['journal']):
            row['deleted_at'] = None
        a['progress']['actual_seconds'] = 600
        a['progress']['reporting_month'] = '2026-10'
        b['progress']['source_payload'] = {'original_history': 'retained'}
        self.assertIsNone(admission(a, b, hours_reference=True))
        result = expected_rows({1: a}, {1: b}, hours_reference=True)[1]
        self.assertEqual(result['progress']['actual_seconds'], 600)
        self.assertEqual(result['progress']['source_payload'], b['progress']['source_payload'])
        self.assertIsNone(result['progress']['deleted_at'])
        self.assertEqual(result['progress']['reporting_month'], b['progress']['reporting_month'])

    def test_hours_reference_cannot_restore_retired_or_rewrite_allocated_history(self):
        a, b = graphs()
        self.assertEqual(admission(a, b, hours_reference=True), 'retired_evidence_preserved')
        for row in (a['progress'], *a['sources'], *a['journal']):
            row['deleted_at'] = None
        a['segments'][0]['actual_seconds'] = 600
        self.assertEqual(admission(a, b, hours_reference=True), 'allocated_history_requires_separate_review')

    def test_identical_original_segments_remain_immutable_during_reference_correction(self):
        a, b = graphs()
        for row in (a['progress'], *a['sources'], *a['journal']):
            row['deleted_at'] = None
        a['progress']['actual_seconds'] = 600
        self.assertIsNone(admission(a, b, hours_reference=True))
        expected = expected_rows({1: a}, {1: b}, hours_reference=True)
        self.assertEqual(expected[1]['segments'], b['segments'])
        self.assertEqual(expected[1]['progress']['actual_seconds'], 600)
        a['progress']['kind'] = b['progress']['kind'] = 'weekly_page_reading'
        self.assertEqual(admission(a, b, hours_reference=True), 'weekly_allocated_hours_require_separate_review')

    def test_undated_source_is_retained_without_inventing_a_month(self):
        a, b = graphs()
        for row in (a['progress'], *a['sources'], *a['journal']):
            row['deleted_at'] = None
        a['sources'][0]['reporting_month'] = b['sources'][0]['reporting_month'] = None
        self.assertIsNone(admission(a, b, hours_reference=True))
        expected = expected_rows({1: a}, {1: b}, hours_reference=True)
        self.assertIsNone(expected[1]['sources'][0]['reporting_month'])


if __name__ == '__main__':
    unittest.main()
