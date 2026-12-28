import unittest
from report_my_progress_remaining_hours import reflection_aliases


class ReflectionAliasTests(unittest.TestCase):
    def test_exact_original_reference_maps_once_without_duplicating_prefix(self):
        identity = ('record', 'reflection:synthetic', 'extra_activity')
        row = {'id': 3, 'kind': 'extra_activity', 'source_system': 'extra_activities',
               'source_activity_id': 'extra:synthetic',
               'source_payload': {'original_source_ref': 'reflection:synthetic'}}
        capture = {'evidence': {'metrics': [{'contributions': [{'record': row}]}]}}
        result = reflection_aliases({'records': {identity: [{'id': 'reflection:synthetic'}]}}, capture, {})
        self.assertEqual(result, {('source', 'extra_activities', 'extra:synthetic', ''): identity})

    def test_missing_or_ambiguous_original_is_not_aliased(self):
        row = {'id': 3, 'source_system': 'extra_activities',
               'source_payload': {'original_source_ref': 'reflection:synthetic'}}
        capture = {'evidence': {'metrics': [{'contributions': [{'record': row}]}]}}
        for matches in ([], [{'id': 1}, {'id': 2}]):
            self.assertEqual(reflection_aliases({'records': {
                ('record', 'reflection:synthetic', 'extra_activity'): matches}}, capture, {}), {})


if __name__ == '__main__':
    unittest.main()
