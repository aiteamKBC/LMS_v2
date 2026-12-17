"""My Learning quiz outcomes, scoped retakes and unchanged accepted hours; no I/O."""
from copy import deepcopy
import unittest

from learner_api.my_learning_completion import course_completion
from learner_api.test_canonical_learning_no_db import adapter
from learner_api.test_current_learning_no_db import adapter as current_adapter


class CourseCompletionTests(unittest.TestCase):
    def setUp(self):
        self.definition = dict(source_course_ref='50', source_activity_id='quiz:10',
            source_course_title='Synthetic course', source_activity_title='Synthetic quiz')
        self.record = dict(id=1, kind='quiz', passed=None, completed=True, accepted=True,
            actual_seconds=900, activity_status='failed', ksbs=[], segments=[],
            sources=[dict(source_system='old_lms', source_course_ref='50',
                source_activity_id='quiz:10', activity_status='failed', completed=True)])

    def project(self, records):
        return adapter(None)['recorded_course_items'](
            [dict(source_course_ref='50', source_course_title='Synthetic course')],
            [self.definition], records, include_catalogue=True, completion=course_completion)

    def test_failed_quiz_with_accepted_time_stays_incomplete_and_retains_hours(self):
        before = deepcopy(self.record)
        items, courses, _ = self.project([self.record])
        self.assertFalse(items[0]['completed'])
        self.assertEqual(items[0]['status'], 'failed')
        self.assertEqual(items[0]['actual'], .25)
        self.assertEqual(courses[0]['accepted_hours'], .25)
        self.assertEqual(self.record, before)

    def test_passed_attempt_wins_over_failed_attempt_without_duplicating_activity(self):
        passed = {**self.record, 'id': 2, 'activity_status': 'passed',
            'sources': [{**self.record['sources'][0], 'activity_status': 'passed'}]}
        items, courses, _ = self.project([self.record, passed])
        self.assertEqual(len(items), 1)
        self.assertTrue(items[0]['completed'])
        self.assertEqual(courses[0]['accepted_hours'], .5)

    def test_material_and_other_course_success_cannot_pass_failed_quiz(self):
        record = deepcopy(self.record)
        record['sources'].extend([
            dict(source_system='old_lms', source_course_ref='60', source_activity_id='quiz:10', activity_status='passed'),
            dict(source_system='old_lms', source_course_ref='50', source_activity_id='material:10', activity_status='passed'),
        ])
        self.assertFalse(course_completion(record, self.definition, True))
        self.assertTrue(course_completion(record, {**self.definition, 'source_activity_id': 'material:10'}, True))

    def test_qualified_quiz_source_preserves_its_failure(self):
        record = {**self.record, 'kind': 'component', 'activity_status': 'completed',
            'sources': [{**self.record['sources'][0], 'source_activity_id': 'course:50:quiz:10'}]}
        self.assertFalse(course_completion(record, self.definition, True))

    def test_successful_local_retake_survives_canonical_projection_without_ledger_changes(self):
        before = deepcopy(self.record)
        attempt = dict(group_id=50, activity_id=10, catalogue_kind='quiz', completed=True,
            best_percent=80, submitted_at='2026-04-01T10:00:00Z')
        projected = current_adapter()['merge_attempts']([self.record], [attempt])
        final = adapter(None)['progress_records_with_completion']([self.record], projected)
        items, courses, _ = self.project(final)
        self.assertTrue(items[0]['completed'])
        self.assertEqual(courses[0]['accepted_hours'], .25)
        for field in ('accepted', 'actual_seconds', 'activity_status', 'passed', 'sources'):
            self.assertEqual(final[0][field], before[field])
        self.assertEqual(self.record, before)

    def test_failed_or_foreign_retake_does_not_pass_owned_quiz(self):
        for course, completed in ((50, False), (60, True)):
            with self.subTest(course=course, completed=completed):
                attempt = dict(group_id=course, activity_id=10, catalogue_kind='quiz',
                    completed=completed, best_percent=30, submitted_at='2026-04-01T10:00:00Z')
                projected = current_adapter()['merge_attempts']([self.record], [attempt])
                self.assertFalse(self.project(projected)[0][0]['completed'])

    def test_transfer_freeze_and_hours_only_records_cannot_gain_completion(self):
        passed = {**self.record, 'passed': True, '_completed_quiz_routes': [['50', 'quiz:10']]}
        self.assertFalse(course_completion(passed, self.definition, False))
        self.assertFalse(course_completion({**passed, 'hours_only': True}, self.definition, True))


if __name__ == '__main__':
    unittest.main()
