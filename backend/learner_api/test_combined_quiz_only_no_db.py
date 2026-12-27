"""Synthetic legacy materials, no database, activity writes or external requests."""
import json
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase
from . import canonical_learning, student_activity
from .combined_activity import reading_part


class QuizOnlyPairTests(SimpleTestCase):
    def setUp(self):
        self.material = dict(group_id=4, source_activity_id=12, activity_id='catalogue:4:material:12',
                             catalogue_kind='material', category='Reading+Quiz', completed=False)
        self.quiz = dict(group_id=4, source_activity_id=12, catalogue_kind='quiz',
                         source_material_activity_id=self.material['activity_id'])
        self.definition = dict(quiz={'id': '12', 'ready': True}, has_reading=False, media=[])
        self.catalogue = {'activities': [self.material, self.quiz]}
        for name, value in [('require_profile', {'aptem_id': 'owner'}), ('source_subjects', self.catalogue)]:
            mock = patch.object(canonical_learning, name, return_value=value)
            mock.start()
            self.addCleanup(mock.stop)

    def test_only_an_owned_ready_pair_reports_the_missing_reading_to_the_viewer(self):
        with patch.object(student_activity, '_definition_for', return_value=self.definition):
            response = student_activity._material_response(
                SimpleNamespace(GET={'activity_part': 'reading'}), 7, 'owner', {'_source': {'activity_id': 12}},
                kind='commercial', group_id=4)
        self.assertEqual(response.status_code, 404)
        self.assertEqual(json.loads(response.content)['code'], 'quiz_without_reading')
        self.assertIn('no-store', response['Cache-Control'])
        with self.assertRaises(canonical_learning.ServiceError) as denied:
            reading_part(7, 'different', 4, 12, self.definition)
        self.assertEqual(denied.exception.code, 'identity_conflict')

    def test_unknown_ambiguous_or_unavailable_media_do_not_qualify(self):
        for items, changes in [
            ([self.material], {}), ([self.material, self.quiz, self.quiz], {}),
            ([self.material, {**self.quiz, 'group_id': 9}], {}),
            ([self.material, self.quiz], {'quiz': {'id': '13', 'ready': True}}),
            ([self.material, self.quiz], {'quiz': {'id': '12', 'ready': False}}),
            ([self.material, self.quiz], {'unavailable_attachments': ['lesson.pdf']}),
            ([self.material, self.quiz], {'media': [{'kind': 'video'}]}),
        ]:
            self.catalogue['activities'] = items
            with self.assertRaises(canonical_learning.ServiceError) as denied:
                reading_part(7, 'owner', 4, 12, {**self.definition, **changes})
            self.assertEqual(denied.exception.code, 'not_found')

    def test_real_reading_remains_independent(self):
        definition, done = reading_part(7, 'owner', 4, 12, {**self.definition, 'has_reading': True})
        self.assertIsNone(definition['quiz'])
        self.assertEqual(definition['activity_part'], 'reading')
        self.assertFalse(done)
