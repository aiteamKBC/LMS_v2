"""Summary coverage, activation and frozen-history regressions; no services."""
from contextlib import nullcontext
from copy import deepcopy
from unittest.mock import patch

from django.test import SimpleTestCase

from curriculum_api.meeting_summary_fields import ensure_summary, inherit_summary, require_summary
from curriculum_api import reviews
from coach_api.migrated_templates import validate_managed_definition


class SummaryCoverageTests(SimpleTestCase):
    def original(self, migrated=False):
        if migrated:
            return {'sections': [{'key': 'section-existing', 'title': 'Discussion', 'order': 0,
                'fields': [{'key': 'existing', 'title': 'Learner response', 'aptemType': 13,
                            'mandatory': True, 'order': 0}]}], 'signatures': {'advisor': True, 'participant': True, 'employer': False}}
        return {'sections': [{'id': 'section-existing', 'title': 'Discussion', 'enabled': True,
                'fields': [{'id': 'existing', 'title': 'Learner response', 'fieldType': 'text_multiline',
                            'required': True, 'configuration': {'respondentRoles': ['participant']}}]}],
                'signatures': {'advisor': True}, 'fieldCount': 1}

    def test_addition_is_optional_idempotent_and_preserves_original_fields_and_signature_rules(self):
        for migrated in (False, True):
            with self.subTest(migrated=migrated):
                original = self.original(migrated)
                unchanged = deepcopy(original)
                updated, action = ensure_summary(original, migrated=migrated)
                self.assertEqual(action, 'added')
                self.assertEqual(original, unchanged)
                self.assertEqual(updated['sections'][0], original['sections'][0])
                self.assertEqual(updated['signatures'], original['signatures'])
                field = require_summary(updated, migrated=migrated)
                self.assertFalse(field['mandatory' if migrated else 'required'])
                self.assertTrue(field['key' if migrated else 'id'])
                repeated, action = ensure_summary(updated, migrated=migrated)
                self.assertEqual(action, 'unchanged')
                self.assertEqual(repeated, updated)

    def test_existing_exact_summary_keeps_its_answer_identity_and_options(self):
        original = self.original()
        original['sections'][0]['fields'][0]['title'] = 'Meeting Summary'
        updated, action = ensure_summary(original)
        self.assertEqual(action, 'mapped-existing')
        self.assertEqual(require_summary(updated)['id'], 'existing')
        self.assertEqual(require_summary(updated)['configuration']['respondentRoles'], ['participant'])
        self.assertTrue(require_summary(updated)['required'])

    def test_previous_meeting_summary_is_not_repurposed(self):
        original = self.original()
        original['sections'][0]['fields'][0]['title'] = 'Previous Meeting Summary'
        updated, action = ensure_summary(original)
        self.assertEqual(action, 'added')
        self.assertNotEqual(require_summary(updated)['id'], 'existing')
        self.assertEqual(updated['sections'][0], original['sections'][0])

    def test_working_copies_inherit_the_master_field_id_without_replacing_other_metadata(self):
        for migrated in (False, True):
            original = self.original(migrated)
            master, _ = ensure_summary(original, migrated=migrated)
            snapshot = {**deepcopy(original), 'customMetadata': {'version': 'saved'}}
            updated, action = inherit_summary(snapshot, master, status='scheduled', migrated=migrated)
            self.assertEqual(action, 'added')
            self.assertEqual(require_summary(updated, migrated=migrated), require_summary(master, migrated=migrated))
            self.assertEqual(updated['customMetadata'], snapshot['customMetadata'])
            self.assertEqual(updated['sections'][0], snapshot['sections'][0])
            self.assertEqual(inherit_summary(updated, master, status='in-progress', migrated=migrated), (updated, 'unchanged'))

    def test_signed_and_submitted_snapshots_are_unchanged_and_reopened_copies_can_adopt(self):
        for migrated in (False, True):
            original = self.original(migrated)
            master, _ = ensure_summary(original, migrated=migrated)
            for status, signed in [('completed', False), ('awaiting-signature', False), ('scheduled', True), ('cancelled', False)]:
                self.assertEqual(inherit_summary(original, master, status=status, signed=signed, migrated=migrated),
                                 (original, 'protected'))
            reopened, action = inherit_summary(original, master, status='in-progress', migrated=migrated)
            self.assertEqual(action, 'added')
            self.assertTrue(require_summary(reopened, migrated=migrated))

    def test_ambiguous_or_hidden_mappings_are_rejected(self):
        mapped, _ = ensure_summary(self.original())
        duplicate = deepcopy(mapped)
        duplicate['sections'].append(deepcopy(mapped['sections'][-1]))
        hidden = deepcopy(mapped)
        hidden['sections'][-1]['enabled'] = False
        conditional = deepcopy(mapped)
        conditional['sections'][-1]['fields'] = [{'id': 'gate', 'fieldType': 'boolean_case_block',
                                                 'yesFields': mapped['sections'][-1]['fields']}]
        for definition in (duplicate, hidden, conditional):
            with self.assertRaises(ValueError):
                ensure_summary(definition)

    def test_migrated_activation_requires_summary_for_all_three_families_but_legacy_reads_still_work(self):
        original = self.original(True)
        original.pop('signatures')
        for family in ('MCM', 'PR', 'PR_SKILLS_RADAR'):
            validate_managed_definition(original, family=family)
            with self.assertRaisesMessage(ValueError, 'Meeting Summary'):
                validate_managed_definition(original, family=family, require_meeting_summary=True)
            mapped, _ = ensure_summary(original, migrated=True)
            validate_managed_definition(mapped, family=family, require_meeting_summary=True)
        validate_managed_definition(original, family='PSP', require_meeting_summary=True)

    def test_native_activation_rejects_missing_summary_before_any_insert(self):
        for code in ('mcm', 'progress_review'):
            with patch.object(reviews, 'validate_review_payload', return_value=({'enabled': True, 'review_type_id': 'type', '_sections': []}, {})), \
                    patch.object(reviews.review_types, 'get_review_type', return_value={'code': code}), \
                    patch.object(reviews.curriculum_views, 'insert_row') as insert:
                result, errors = reviews.create_review('programme', {})
                self.assertIsNone(result)
                self.assertIn('Meeting Summary', errors['sections'])
                insert.assert_not_called()

    def test_partial_native_update_reads_current_sections_without_replacing_them(self):
        mapped, _ = ensure_summary(self.original())
        with patch.object(reviews, 'get_review_template_row', return_value={'id': 'template', 'programme_id': 'programme',
                'enabled': True, 'review_type_id': 'type'}), \
                patch.object(reviews, 'validate_review_payload', return_value=({'name': 'Renamed', '_sections': None}, {})), \
                patch.object(reviews.review_types, 'get_review_type', return_value={'code': 'progress_review'}), \
                patch.object(reviews, 'assemble_review_sections', return_value=mapped['sections']), \
                patch.object(reviews.transaction, 'atomic', side_effect=nullcontext), \
                patch.object(reviews.curriculum_views, 'update_rows') as update, \
                patch.object(reviews.curriculum_views, 'invalidate_curriculum_cache'), \
                patch.object(reviews, 'save_review_sections') as save:
            self.assertEqual(reviews.update_review('template', {'name': 'Renamed'}), ('template', None))
            save.assert_not_called()
            self.assertEqual(update.call_count, 1)

    def test_disabling_or_editing_an_unrelated_native_template_does_not_require_summary(self):
        self.assertEqual(reviews._meeting_summary_activation_errors({'enabled': False}), {})
        with patch.object(reviews.review_types, 'get_review_type', return_value={'code': 'personal_support_plan'}):
            self.assertEqual(reviews._meeting_summary_activation_errors({'enabled': True, 'review_type_id': 'psp'}), {})
