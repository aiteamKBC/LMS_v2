"""Library counts and previews must describe the working form without learner I/O."""
from copy import deepcopy
from datetime import datetime, timezone
from inspect import unwrap
import json
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.test import RequestFactory, SimpleTestCase

from .migrated_skills_radar import marker_section
from .migrated_templates import library_form_definition, serialize_template, snapshot_for
from .migrated_template_views import preview


class TemplatePresentationTests(SimpleTestCase):
    def setUp(self):
        self.definition = {'sections': [
            {'key': f'section-{i}', 'title': f'Section {i + 1}', 'order': i * 2, 'fields': [
                {'key': f'question-{i}', 'title': 'Describe progress', 'aptemType': 13, 'order': 0},
            ]} for i in range(10)
        ]}
        self.template = SimpleNamespace(
            pk=7, scope='GLOBAL', programme_key='', review_family='PR_SKILLS_RADAR',
            name='Synthetic review', is_active=True, updated_at=datetime(2026, 12, 8, tzinfo=timezone.utc),
            source_metadata={}, definition_json=self.definition,
        )
        self.factory = RequestFactory()
        # Reading the library must never inspect learners or regenerate assessments.
        for target in ('read_source', 'read_programme_source', 'expand_snapshot'):
            self.enterContext(patch(f'coach_api.migrated_skills_radar.{target}',
                                    side_effect=AssertionError('Library must not read learner data')))

    def test_card_editor_preview_and_working_review_have_the_same_steps(self):
        original = deepcopy(self.definition)
        card = serialize_template(self.template, definition=True)
        self.assertEqual(card['statistics'], {'sections': 11, 'questions': 10})
        self.assertEqual([s['title'] for s in card['generated_sections']], ['Skills Radar'])
        self.assertEqual(card['definition'], original)
        working = snapshot_for(self.template)
        library = library_form_definition(self.definition, 'PR_SKILLS_RADAR')
        self.assertEqual(library['sections'], working['sections'])
        self.assertEqual(self.definition, original)

    def test_existing_radar_keeps_its_order_and_is_not_duplicated(self):
        radar = {**marker_section(), 'order': 3}
        self.definition['sections'].insert(2, radar)
        card = serialize_template(self.template, definition=True)
        self.assertEqual(card['statistics']['sections'], 11)
        self.assertEqual(card['generated_sections'], [])
        self.assertEqual(library_form_definition(self.definition, 'PR_SKILLS_RADAR')['sections'][2], radar)

    def test_other_families_keep_their_own_steps(self):
        for family in ('MCM', 'PR', 'PSP'):
            with self.subTest(family=family):
                self.template.review_family = family
                card = serialize_template(self.template)
                self.assertEqual(card['statistics']['sections'], 10)
                self.assertEqual(card['generated_sections'], [])

    def test_saved_and_unsaved_previews_include_radar_without_persisting_it(self):
        manager = Mock()
        manager.filter.return_value.first.return_value = self.template
        with patch('coach_api.migrated_template_views.MigratedReviewTemplate.objects', manager):
            saved = unwrap(preview)(self.factory.get('/preview/', {'template_id': 7}))
        manager.filter.assert_called_once_with(pk=7)
        unsaved = unwrap(preview)(self.factory.post('/preview/', data=json.dumps({
            'definition': self.definition, 'review_family': 'PR_SKILLS_RADAR',
        }), content_type='application/json'))
        saved_sections = json.loads(saved.content)['sections']
        self.assertEqual(saved_sections, json.loads(unsaved.content)['sections'])
        self.assertEqual(len(saved_sections), 11)
        self.assertEqual(saved_sections[-1]['title'], 'Skills Radar')
        self.assertGreater(saved_sections[-1]['displayOrder'], saved_sections[-2]['displayOrder'])
        self.assertEqual(len(self.definition['sections']), 10)

    def test_preview_accepts_existing_radar_marker_with_family(self):
        self.definition['sections'].append({**marker_section(), 'order': 20})
        response = unwrap(preview)(self.factory.post('/preview/', data=json.dumps({
            'definition': self.definition, 'review_family': 'PR_SKILLS_RADAR',
        }), content_type='application/json'))
        self.assertEqual(len(json.loads(response.content)['sections']), 11)

    def test_legacy_preview_without_family_still_works(self):
        response = unwrap(preview)(self.factory.post('/preview/', data=json.dumps({
            'definition': self.definition,
        }), content_type='application/json'))
        self.assertEqual(len(json.loads(response.content)['sections']), 10)

    def test_preview_rejects_an_unknown_family(self):
        with self.assertRaisesMessage(ValueError, 'supported review family'):
            unwrap(preview)(self.factory.post('/preview/', data=json.dumps({
                'definition': self.definition, 'review_family': 'unknown',
            }), content_type='application/json'))
