import unittest
from restore_my_progress_free_quiz import admission, attempt_values


class FreeQuizAdmissionTests(unittest.TestCase):
    def pair(self):
        return ({'kind': 'quiz', 'passed': True, 'submitted_at': '2026-01-01T00:00:00Z',
                 'quiz_ref': 'Q', 'grade': 0.9},
                {'id': 'FREECOMP-MM-COMP-ONE', 'original_component': 'COMP-ONE',
                 'type': 'quiz', 'expected_otjh': 0, 'quiz_id': 'Q'})

    def test_completed_matching_zero_hour_quiz_is_admitted(self):
        self.assertIsNone(admission(*self.pair()))

    def test_pending_or_retired_attempt_is_rejected(self):
        for field, value in (('passed', False), ('submitted_at', None), ('deleted_at', '2026-01-01')):
            source, target = self.pair()
            source[field] = value
            self.assertEqual(admission(source, target), 'not_original_completed_quiz')

    def test_nonzero_hours_and_other_quiz_are_rejected(self):
        source, target = self.pair()
        target['expected_otjh'] = 1
        self.assertEqual(admission(source, target), 'unverified_or_hours_bearing_target')
        source, target = self.pair()
        target['quiz_id'] = 'OTHER'
        self.assertEqual(admission(source, target), 'quiz_identity')

    def test_title_like_identity_cannot_replace_explicit_copy_lineage(self):
        source, target = self.pair()
        target['original_component'] = 'COMP-OTHER'
        self.assertEqual(admission(source, target), 'unverified_component_lineage')

    def test_batch_answers_do_not_leak_between_attempts(self):
        source, component = self.pair()
        source.update(id=10, started_at=None)
        component['course_id'] = 'COURSE'
        graph = {'learner_quiz_answers': [
            {'id': 1, 'progress_id': 10, 'question_ref': 'Q1', 'chosen_answer_ref': None},
            {'id': 2, 'progress_id': 20, 'question_ref': 'Q2', 'chosen_answer_ref': 'OTHER'}],
            'learner_quiz_chosen_answers': [
                {'quiz_answer_id': 1, 'answer_ref': 'A1'},
                {'quiz_answer_id': 2, 'answer_ref': 'A2'}]}
        result = attempt_values({'uuid': 'synthetic', 'record': source}, component, graph, 7, 'test')
        self.assertEqual(result['answers'], {'Q1': ['A1']})
        self.assertEqual(len(result['definition']['original_answer_graph']['learner_quiz_answers']), 1)
        self.assertIsNone(result['started_at'])
        self.assertEqual(result['submitted_at'], source['submitted_at'])
        self.assertEqual(result['score_percent'], '90.0')


if __name__ == '__main__':
    unittest.main()
