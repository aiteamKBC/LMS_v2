import json
from unittest.mock import Mock, patch
from django.test import RequestFactory, SimpleTestCase
from .evidence import _training_plan_details
from .reflection_submissions import _learner_profile_ids_for_source


class EvidenceMetadataTests(SimpleTestCase):
    def test_database_json_text_keeps_the_entered_placement_and_ksbs(self):
        details = {'componentTitle': 'Campaign evaluation', 'weekTitle': 'Week 2', 'ksbCodes': ['K1'], 'otjhHours': 1.5}
        self.assertEqual(_training_plan_details(json.dumps(details)), details)
        self.assertEqual(_training_plan_details(details), details)

    def test_missing_or_invalid_metadata_is_not_exposed_as_a_string(self):
        for value in (None, '', 'invalid', '[]', 'null'):
            self.assertIsNone(_training_plan_details(value))


class ProgressIdentityTests(SimpleTestCase):
    def test_explicit_profile_link_never_uses_an_unrelated_source_primary_key(self):
        cursor = Mock()
        cursor.fetchall.return_value = [('647',)]
        self.assertEqual(_learner_profile_ids_for_source(cursor, 501, 'commercial'), [647])
        cursor.execute.assert_called_once()
        self.assertEqual(cursor.execute.call_args.args[1], [501, 'commercial'])

    def test_unmatched_or_ambiguous_profiles_do_not_invent_a_profile_id(self):
        for candidates in ([], [('2',), ('3',)]):
            cursor = Mock()
            cursor.fetchall.return_value = candidates
            self.assertEqual(_learner_profile_ids_for_source(cursor, 500, 'apprenticeship'), [])
            self.assertEqual(cursor.execute.call_count, 1)
            self.assertNotIn('email', cursor.execute.call_args.args[0].lower())


class ComponentEditReadScopeTests(SimpleTestCase):
    def test_editing_one_component_does_not_read_the_entire_curriculum(self):
        from curriculum_api.views import curriculum_component_detail
        request = RequestFactory().patch('/component/COMP-1/', data=json.dumps({'reflectionRequired': False, 'expectedRevision': 'fixture-v1'}), content_type='application/json')
        with patch('curriculum_api.catalogue.api.revision_adapters.lock_module_structure_row'), \
                patch('curriculum_api.catalogue.api.revision_adapters.module_structure_revision', return_value='fixture-v1'), \
                patch('curriculum_api.catalogue.api.content_command_composition.transaction.atomic'), \
                patch('curriculum_api.catalogue.api.content_command_composition.authoring_fetch_all', return_value=[{'id': 'COMP-1', 'module_catalogue_id': 'MOD-1'}]), \
                patch('curriculum_api.catalogue.api.content_command_composition.component_builder_rows', return_value=[{'id': 'COMP-1'}]) as read, \
                patch('curriculum_api.catalogue.api.content_command_composition.save_component_builder_payload', return_value={'id': 'COMP-1'}):
            response = curriculum_component_detail(request, 'COMP-1')
        self.assertEqual(response.status_code, 200)
        read.assert_called_once_with(['MOD-1'])
