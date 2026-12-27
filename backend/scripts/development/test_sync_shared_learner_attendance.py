"""Pure mapping checks: no Django startup, database, or external services."""
import unittest

from sync_shared_learner_attendance import index_rows, occurrence_problem, qr_matches, coach_event_problem


class AttendanceMappingTests(unittest.TestCase):
    def test_owner_ids_are_mapped_before_matching(self):
        source = index_rows([{'row': {'learner_id': 7, 'session_id': 's'}}],
                            {'7': 'shared'}, 'learner_id', ('session_id',))
        target = index_rows([{'row': {'learner_id': 91, 'session_id': 's'}}],
                            {'91': 'shared'}, 'learner_id', ('session_id',))
        self.assertEqual(source.keys(), target.keys())

    def test_unscoped_owner_is_excluded(self):
        self.assertEqual(index_rows([{'row': {'learner_id': 7, 'session_id': 's'}}],
                                    {}, 'learner_id', ('session_id',)), {})

    def test_duplicate_business_identity_fails(self):
        row = {'row': {'learner_id': 7, 'session_id': 's'}}
        with self.assertRaises(RuntimeError):
            index_rows([row, row], {'7': 'shared'}, 'learner_id', ('session_id',))

    def test_same_session_id_does_not_merge_different_learners(self):
        values = [{'row': {'learner_id': i, 'session_id': 's'}} for i in (7, 8)]
        self.assertEqual(len(index_rows(values, {'7': 'a', '8': 'b'},
                                        'learner_id', ('session_id',))), 2)

    def test_missing_occurrence_is_held(self):
        self.assertEqual(occurrence_problem({'occurrence_id': 'o'}, {}, {}), 'missing_occurrence')

    def test_reused_occurrence_id_is_held(self):
        original = dict(live_session_id='s', graph_event_id='g', scheduled_start='start', scheduled_end='end')
        other = dict(original, graph_event_id='other-meeting')
        self.assertEqual(occurrence_problem({'occurrence_id': 'o'}, {'o': original}, {'o': other}),
                         'different_occurrence')

    def test_recovery_occurrence_is_also_verified(self):
        original = dict(live_session_id='s', graph_event_id='g', scheduled_start='start', scheduled_end='end')
        self.assertEqual(occurrence_problem({'occurrence_id': 'o', 'parallel_source_occurrence_id': 'missing'},
                                           {'o': original}, {'o': original}), 'missing_occurrence')

    def test_identical_meeting_reference_is_accepted(self):
        original = dict(live_session_id='s', graph_event_id='g', scheduled_start='start', scheduled_end='end')
        self.assertIsNone(occurrence_problem({'occurrence_id': 'o'}, {'o': original}, {'o': original}))

    def test_qr_owner_is_mapped_from_enrolment_to_profile(self):
        source = dict(enrolment_id=7, occurrence_id='o', module_id='m', confirmed_at='instant')
        target = dict(learner_id=91, occurrence_id='o', module_id='m', confirmed_at='instant')
        self.assertTrue(qr_matches(source, target, {'7': 'shared'}, {'91': 'shared'}))
        self.assertFalse(qr_matches(source, target, {'7': 'shared'}, {'91': 'other'}))

    def test_qr_different_session_is_held(self):
        source = dict(enrolment_id=7, occurrence_id='o')
        target = dict(learner_id=91, occurrence_id='different')
        self.assertFalse(qr_matches(source, target, {'7': 'shared'}, {'91': 'shared'}))

    def test_qr_reference_can_map_without_rewriting_historical_cohort(self):
        source = dict(enrolment_id=7, occurrence_id='o', assigned_cohort_id='old')
        target = dict(learner_id=91, occurrence_id='o', assigned_cohort_id='current')
        self.assertTrue(qr_matches(source, target, {'7': 'shared'}, {'91': 'shared'}))

    def test_coach_meeting_requires_same_owner_and_scheduled_occurrence(self):
        event = dict(uuid='owner', event_key='e', graph_event_id='g', event_type='mcr',
                     scheduled_date='2026-01-01', scheduled_time='10:00', duration_minutes=60,
                     review_instance_id='review', owner_email='coach@example.invalid',
                     owner_coach_id='coach', coach_email='coach@example.invalid')
        row = {'graph_event_id': 'g'}
        self.assertIsNone(coach_event_problem(row, event, event, 'owner'))
        self.assertIsNone(coach_event_problem(row, event, dict(event, review_instance_id='mapped-review'), 'owner'))
        self.assertEqual(coach_event_problem(row, event, dict(event, uuid='other'), 'owner'),
                         'coach_event_owner_mismatch')
        self.assertEqual(coach_event_problem(row, event, dict(event, scheduled_time='11:00'), 'owner'),
                         'coach_event_definition_differs')

    def test_missing_coach_booking_is_held(self):
        self.assertEqual(coach_event_problem({}, None, None, 'owner'), 'missing_coach_calendar_event')


if __name__ == '__main__':
    unittest.main()
