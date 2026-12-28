"""Synthetic native reference admission, no database or external services."""
from copy import deepcopy
import unittest
from restore_my_progress_native_reference import validate


def graph():
    return {'uuid': 'owner', 'sources': [], 'journal': [], 'segments': [], 'progress': {
        'id': 1, 'kind': 'component', 'component_type': 'reading', 'source_system': '',
        'deleted_at': None, 'actual_seconds': None, 'accepted': True,
        'submitted_at': '2026-12-01T12:00:00Z', 'component_ref': 'component-a',
        'verified_seconds': 3600, 'module_ref': 'module-a'}}


class NativeReferenceTests(unittest.TestCase):
    def test_missing_attempt_and_exact_placement_are_admitted(self):
        source = graph(); target = deepcopy(source)
        target['progress']['component_ref'] = 'component-b'
        validate(source); validate(source, target)

    def test_timing_owner_and_attempt_changes_are_rejected(self):
        for key, value in [('verified_seconds', 600), ('submitted_at', 'different'), ('id', 2)]:
            source = graph(); target = deepcopy(source); target['progress'][key] = value
            with self.assertRaises(ValueError): validate(source, target)
        source = graph(); target = deepcopy(source); target['uuid'] = 'other'
        with self.assertRaises(ValueError): validate(source, target)

    def test_free_assignments_retired_and_linked_records_are_rejected(self):
        for key, value in [('component_type', 'assignment'), ('free_course_ref', 'free'),
                           ('deleted_at', 'date'), ('actual_seconds', 0), ('source_system', 'journal')]:
            source = graph(); source['progress'][key] = value
            with self.assertRaises(ValueError): validate(source)
        for group in ('sources', 'journal', 'segments'):
            source = graph(); source[group] = [{'id': 1}]
            with self.assertRaises(ValueError): validate(source)


if __name__ == '__main__':
    unittest.main()
