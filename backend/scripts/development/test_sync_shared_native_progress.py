import unittest
from datetime import datetime, timezone

from sync_shared_native_progress import instant, represented, insert_quiz_graph, QUIZ_TABLES, later


class NativeIdentityTests(unittest.TestCase):
    def setUp(self):
        self.candidate = {'record': {'id': 12, 'kind': 'component', 'component_ref': 'c',
                                    'quiz_ref': None, 'submitted_at': '2026-07-01T10:00:00+00:00'}}
        self.row = {'learner_id': 7, 'kind': 'component', 'component_ref': 'c', 'quiz_ref': None,
                    'instant': instant('2026-07-01T10:00:00+00:00'), 'restored': False}

    def check(self, records=(), sessions=(), provenance=(), free=()):
        return represented(self.candidate, 7, records, set(sessions), set(provenance), set(free))

    def test_timezone_offsets_represent_the_same_instant(self):
        self.assertEqual(instant('2026-07-01T11:00:00.123456+01:00'),
                         instant('2026-07-01T10:00:00.123456+00:00'))

    def test_other_learners_attempt_does_not_block(self):
        self.assertFalse(self.check([dict(self.row, learner_id=8)]))
        self.assertTrue(self.check([self.row]))

    def test_existing_source_provenance_prevents_duplicate(self):
        self.assertTrue(self.check(provenance=[(7, 'progress:12')]))
        self.assertFalse(self.check(provenance=[(8, 'progress:12')]))

    def test_global_session_identity_prevents_duplicate(self):
        self.candidate['record']['time_tracking_session_ref'] = 'session'
        self.assertTrue(self.check(sessions=['session']))

    def test_restored_different_attempt_can_be_retained(self):
        self.assertFalse(self.check([dict(self.row, restored=True, instant=0)]))
        self.assertTrue(self.check([dict(self.row, restored=True)]))

    def test_native_existing_component_is_not_replayed(self):
        self.assertTrue(self.check([dict(self.row, instant=0)]))

    def test_free_course_uses_its_own_workflow(self):
        self.assertTrue(self.check(free=['c']))


class QuizGraphTests(unittest.TestCase):
    def test_child_answers_follow_new_progress_and_answer_ids(self):
        class Database:
            def __init__(self):
                self.calls = []

            def execute(self, query, parameters):
                rows = parameters[0].obj
                self.calls.append(rows)
                return [{'row': dict(r, id=900 + i) if 'progress_id' in r else dict(r)}
                        for i, r in enumerate(rows)]

        graph = {QUIZ_TABLES[0]: [{'id': 12, 'progress_id': 7, 'position': 1, 'question_ref': 3}],
                 QUIZ_TABLES[1]: [{'quiz_answer_id': 12, 'position': 1, 'answer_ref': 4}],
                 QUIZ_TABLES[2]: [{'quiz_answer_id': 12, 'position': 1, 'answer_ref': 5}],
                 QUIZ_TABLES[3]: []}
        db = Database()
        result = insert_quiz_graph(db, graph, {7: 80})
        self.assertEqual(result[QUIZ_TABLES[0]][0]['progress_id'], 80)
        self.assertEqual(result[QUIZ_TABLES[1]][0]['quiz_answer_id'], 900)
        self.assertEqual(result[QUIZ_TABLES[2]][0]['quiz_answer_id'], 900)
        self.assertEqual(graph[QUIZ_TABLES[0]][0]['progress_id'], 7)

    def test_unmapped_parent_fails_before_writing(self):
        graph = {table: [] for table in QUIZ_TABLES}
        graph[QUIZ_TABLES[0]] = [{'id': 12, 'progress_id': 7, 'position': 1}]
        with self.assertRaises(KeyError):
            insert_quiz_graph(None, graph, {})


class TransferBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.transfer = {'owner': [{'item_hash': 'same', 'cutoff': datetime(2026, 1, 1, tzinfo=timezone.utc), 'frozen': ['1']}]}
        self.record = {'uuid': 'owner', 'record': {'id': 2, 'submitted_at': '2026-02-01T00:00:00+00:00'}}

    def test_later_input_requires_identical_transfer_history(self):
        self.assertTrue(later(self.transfer, self.transfer, self.record))
        self.assertFalse(later(self.transfer, {}, self.record))

    def test_frozen_or_pretransfer_input_is_never_admitted(self):
        self.record['record']['id'] = 1
        self.assertFalse(later(self.transfer, self.transfer, self.record))
        self.record['record'].update(id=2, submitted_at='2025-12-01T00:00:00+00:00')
        self.assertFalse(later(self.transfer, self.transfer, self.record))


if __name__ == '__main__':
    unittest.main()
