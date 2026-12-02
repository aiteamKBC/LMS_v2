"""Pure domain tests: python -m unittest quiz_api.tests_grading (from backend)."""
from copy import deepcopy
import json
import unittest

from .grading import _grade_question


def question(kind, labels, correct=(0,), points=4):
    return {'id': 1, 'type': kind, 'points': points, 'answers': [
        {'id': i + 10, 'text': label, 'isCorrect': i in correct, 'sortOrder': i}
        for i, label in enumerate(labels)]}


class GradingTests(unittest.TestCase):
    def test_all_eight_question_types_and_partial_credit(self):
        cases = [
            (question('single_choice', ['Yes', 'No']), 10, 4, True),
            (question('true_false', ['True', 'False']), '11', 0, False),
            (question('multiple_choice', ['A', 'B', 'C'], (0, 2)), [10, 12], 4, True),
            (question('fill_gap', ['hello world']), ' HELLO  world ', 4, True),
            (question('keywords', ['one', 'two']), ['ONE', 'one'], 2, False),
            (question('matching', ['A -> B', 'C -> D']), {'10': 'B'}, 2, False),
            (question('ordering', ['first', 'second']), [10, 11], 4, True),
            (question('image_matching', [json.dumps({'kind': 'image_matching_pair',
                'imageUrl': '/synthetic.png', 'label': 'Shape', 'match': 'Circle'})]),
                {'10': 'Circle'}, 4, True),
        ]
        for definition, response, earned, correct in cases:
            with self.subTest(kind=definition['type']):
                before = deepcopy((definition, response))
                result = _grade_question(definition, response)
                self.assertEqual((result['earned'], result['possible'], result['correct']),
                                 (earned, 4, correct))
                self.assertEqual((definition, response), before)

    def test_duplicate_labels_and_unknown_ids_keep_existing_semantics(self):
        definition = question('multiple_choice', ['Same', ' same ', 'Other'])
        self.assertTrue(_grade_question(definition, [11])['correct'])
        self.assertFalse(_grade_question(definition, [10, 999])['correct'])
        self.assertFalse(_grade_question(question('ordering', ['A', 'B']), [10, 10])['correct'])

    def test_result_text_does_not_change_after_author_edits(self):
        definition = question('single_choice', ['Original', 'Other'])
        result = _grade_question(definition, 10)
        definition['answers'][0]['text'] = 'Edited'
        definition['answers'][0]['isCorrect'] = False
        self.assertEqual(result['chosenAnswer'], 'Original')
        self.assertEqual(result['correctAnswer'], 'Original')
        self.assertEqual(result['earned'], 4)


if __name__ == '__main__':
    unittest.main()
