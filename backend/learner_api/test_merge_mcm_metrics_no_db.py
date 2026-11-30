"""Keep both programme isolation and MCM hours after the branch merge."""
import ast
from pathlib import Path
import unittest


class McmProgrammeMetricsTests(unittest.TestCase):
    def test_review_hours_do_not_count_as_activities_or_free_course_hours(self):
        source = Path(__file__).with_name('canonical_learning.py')
        names = {'metrics_from_records', 'main_programme_records',
                 'is_free_course_record', 'counts_as_completed', 'point_ratio'}
        nodes = [node for node in ast.parse(source.read_text(encoding='utf-8')).body
                 if isinstance(node, ast.FunctionDef) and node.name in names]
        scope = {'recorded_seconds': lambda record: record['actual_seconds']}
        exec(compile(ast.Module(body=nodes, type_ignores=[]), str(source), 'exec'), scope)
        records = [
            {'kind': 'component', 'accepted': True, 'actual_seconds': 3600, 'ksbs': ['K1']},
            {'kind': 'component', 'accepted': False, 'actual_seconds': 3600, 'ksbs': ['K2']},
            {'kind': 'native_review', 'accepted': True, 'actual_seconds': 7200, 'ksbs': ['K3']},
            {'kind': 'migrated_review', 'accepted': True, 'actual_seconds': 1800, 'ksbs': ['K4']},
            {'kind': 'component', 'free_course_ref': 'FREE-1', 'accepted': True,
             'actual_seconds': 36000, 'ksbs': ['K5']},
        ]
        result = scope['metrics_from_records'](records, {'2026-11': 10})
        self.assertEqual(result['programme']['total'], 2)
        self.assertEqual(result['programme']['completed'], 1)
        self.assertEqual(result['otjh']['actual'], 3.5)
        self.assertEqual([row['code'] for row in result['ksb']['codes']], ['K1', 'K2'])


if __name__ == '__main__':
    unittest.main()
