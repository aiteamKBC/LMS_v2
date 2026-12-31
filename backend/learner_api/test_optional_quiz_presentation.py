"""Explicit optional quizzes must not inherit required Studio Point membership."""
import copy
import json
from unittest import TestCase
from unittest.mock import patch

from . import weekly_presentation as presentation
from .required_activity_presentation import weekly_projection


class OptionalQuizPresentationTests(TestCase):
    def project(self, settings, kind='quiz', studio=True):
        row = {'id': 'Q', 'title': 'Knowledge check', 'type': kind,
               'module_catalogue_id': 'M', 'week_id': 'W', 'presentation': settings}
        with patch.object(presentation.canonical_learning, 'query', return_value=[row]) as query:
            result = presentation.weekly_presentation('M', 'W', ['Q'], studio=studio)
        self.assertEqual(query.call_args.args[1], ['M', 'W', ['Q']])
        return result['Q'].get('studio', {}).get('optionalQuiz') is True

    def test_authored_optional_metadata_decodes_objects_and_serialized_imports(self):
        source = {'optional': True, 'required': False, 'requirement': 'Optional',
                  'countsTowardsRequiredCompletion': False}
        for encoded in (source, json.dumps(source), json.dumps(json.dumps(source))):
            with self.subTest(encoded=encoded):
                self.assertTrue(self.project({'legacySettings': encoded}))

    def test_each_explicit_optional_marker_is_supported(self):
        for source in ({'required': False}, {'optional': True}, {'requirement': 'Optional'},
                       {'countsTowardsRequiredCompletion': False}):
            with self.subTest(source=source):
                self.assertTrue(self.project(source))

    def test_explicit_required_and_unclassified_quizzes_keep_existing_behavior(self):
        for source in ({}, {'required': True}, {'required': 'false'}, {'optional': 'true'},
                       {'legacySettings': 'invalid'}, {'legacySettings': {'required': False}, 'required': True}):
            with self.subTest(source=source):
                self.assertFalse(self.project(source))

    def test_optional_metadata_does_not_change_other_types_or_non_studio_payloads(self):
        self.assertFalse(self.project({'required': False}, kind='reading'))
        self.assertFalse(self.project({'required': False}, studio=False))

    def test_projection_excludes_optional_quizzes_from_numbered_and_authored_groups(self):
        for point in (None, 2):
            with self.subTest(point=point):
                rows = [
                    {'id': 'R', 'type': 'reading', 'expectedHours': .23, 'status': 'completed', 'pointNumber': point},
                    {'id': 'Q', 'type': 'quiz', 'expectedHours': 0, 'status': 'not-started',
                     'pointNumber': point, 'studio': {'optionalQuiz': True}},
                    {'id': 'UNKNOWN', 'type': 'quiz', 'expectedHours': 0, 'status': 'completed', 'pointNumber': point},
                ]
                payload = {'selectedWeek': {'activities': rows}, 'other': {'untouched': True}}
                before = copy.deepcopy(payload)
                result = weekly_projection(payload, groups=[['R', 'Q', 'UNKNOWN']])
                self.assertEqual(result['requiredActivityIds'], ['R', 'UNKNOWN'])
                self.assertEqual(result['requiredActivityProgress'], {'total': 2, 'completed': 2, 'progress': 100})
                self.assertEqual(payload, before)

    def test_explicit_optional_quiz_with_hours_does_not_seed_other_quizzes(self):
        rows = [{'id': 'Q', 'type': 'quiz', 'expectedHours': 1, 'pointNumber': 2, 'studio': {'optionalQuiz': True}},
                {'id': 'OTHER', 'type': 'quiz', 'expectedHours': 0, 'pointNumber': 2}]
        result = weekly_projection({'selectedWeek': {'activities': rows}}, groups=[['Q', 'OTHER']])
        self.assertEqual(result['requiredActivityIds'], [])
        self.assertEqual(result['requiredActivityProgress']['total'], 0)
