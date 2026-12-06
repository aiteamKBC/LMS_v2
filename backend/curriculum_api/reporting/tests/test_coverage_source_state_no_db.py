"""Coverage source and live placement behavior, using only in-memory facts."""
import unittest
from unittest.mock import Mock

from curriculum_api.catalogue.domain.values import truthy
from curriculum_api.ksb_coverage import build_coverage
from curriculum_api.reporting.application.coverage import _coverage_payload_uncached
from curriculum_api.reporting.domain.planned_content import active_planned_content


class CoverageSourceStateTests(unittest.TestCase):
    def setUp(self):
        self.modules = [
            {'module_catalogue_id': 'M', 'title': 'Current'},
            {'module_catalogue_id': 'OLD', 'title': 'Archived', 'status': 'inactive'},
        ]
        self.weeks = [
            {'id': 'W', 'module_catalogue_id': 'M'},
            {'id': 'OLD-W', 'module_catalogue_id': 'M', 'status': 'inactive'},
            {'id': 'ARCHIVE-W', 'module_catalogue_id': 'OLD'},
        ]
        self.components = [
            {'id': 'C', 'module_catalogue_id': 'M', 'week_id': 'W'},
            {'id': 'IN-OLD-WEEK', 'module_catalogue_id': 'M', 'week_id': 'OLD-W'},
            {'id': 'OLD-C', 'module_catalogue_id': 'M', 'week_id': 'W', 'status': 'inactive'},
            {'id': 'ARCHIVE-C', 'module_catalogue_id': 'OLD', 'week_id': 'ARCHIVE-W'},
            {'id': 'NO-WEEK', 'module_catalogue_id': 'M', 'week_id': None},
        ]
        self.mappings = [
            {'id': f"MAP-{component['id']}", 'component_id': component['id'],
             'module_catalogue_id': component['module_catalogue_id'], 'ksb_code': 'K1',
             'source_type': 'standard', 'source_id': 'STD', 'weight': 1}
            for component in self.components
        ]
        self.mappings.append({**self.mappings[0], 'id': 'OLD-MAP', 'status': 'inactive'})
        self.required = [{'code': 'K1', 'source_type': 'standard', 'source_id': 'STD'}]
        self.read = Mock(side_effect=lambda *_args, **_kwargs: (self.modules, self.weeks, self.components, self.mappings))

    def run_projection(self, query=None, scope='programme', source=('standard', 'STD', 'programme')):
        return _coverage_payload_uncached(
            query or {}, scope, 'P', annotate_coverage_sources=lambda payload: payload,
            authoring_scope_data=self.read, build_coverage=build_coverage,
            coverage_source_payload=lambda kind, identifier, origin, count: {'id': identifier, 'origin': origin, 'count': count},
            mappings_with_inferred_sources=lambda rows, _modules: rows,
            required_ksbs_for_resolved_source=lambda *_: self.required,
            resolve_coverage_source=lambda *_: source, resolve_group_row=lambda _: {'id': 'G'}, truthy=truthy,
        )

    def test_detailed_scope_excludes_inactive_ancestors_and_mapping(self):
        result, error = self.run_projection()
        self.assertIsNone(error)
        item = result['items'][0]
        self.assertEqual(item['raw_total_weight'], 2)
        self.assertEqual(item['occurrence_count'], 2)
        self.assertEqual({row['component_id'] for row in item['mappings']}, {'C', 'NO-WEEK'})
        self.read.assert_called_once_with('programme', 'P', mapped_components_only=True)

    def test_components_with_no_week_remain_valid_as_existing_placement_policy(self):
        _modules, _weeks, components, mappings = active_planned_content(self.modules, self.weeks, self.components, self.mappings)
        self.assertIn('NO-WEEK', {row['id'] for row in components})
        self.assertIn('NO-WEEK', {row['component_id'] for row in mappings})

    def test_missing_source_never_becomes_mapping_only_success(self):
        result, error = self.run_projection(source=('', '', 'all-profiles'))
        self.assertIsNone(result)
        self.assertEqual(error[1], 409)

    def test_source_without_definitions_is_unavailable(self):
        self.required = []
        result, error = self.run_projection()
        self.assertIsNone(result)
        self.assertEqual(error[1], 409)

    def test_empty_design_with_real_source_returns_known_unmapped_zero(self):
        self.modules, self.weeks, self.components, self.mappings = [], [], [], []
        result, error = self.run_projection()
        self.assertIsNone(error)
        self.assertEqual(result['items'][0]['raw_total_weight'], 0)
        self.assertEqual(result['items'][0]['occurrence_count'], 0)

    def test_explicit_actual_mappings_mode_does_not_require_source(self):
        self.required = []
        result, error = self.run_projection({'actual_mappings': '1'}, source=('', '', 'all-profiles'))
        self.assertIsNone(error)
        self.assertEqual(result['source']['origin'], 'mappings-only')
        self.assertEqual(result['items'][0]['raw_total_weight'], 2)

    def test_summary_keeps_grouped_live_placement_weights_and_excludes_archived_modules(self):
        self.mappings = [
            {'module_catalogue_id': 'M', 'ksb_code': 'K1', 'source_type': 'standard', 'source_id': 'STD', 'weight': 4, '_stats_count': 3},
            {'module_catalogue_id': 'OLD', 'ksb_code': 'K1', 'source_type': 'standard', 'source_id': 'STD', 'weight': 100, '_stats_count': 2},
        ]
        self.weeks, self.components = [], []
        result, error = self.run_projection({'view': 'summary'})
        self.assertIsNone(error)
        self.assertEqual(result['items'][0]['raw_total_weight'], 12)
        self.assertEqual(result['items'][0]['occurrence_count'], 3)
        self.read.assert_called_once_with('programme', 'P', stats_only=True)

    def test_module_archive_inspection_is_preserved(self):
        self.modules = [self.modules[1]]
        self.weeks = [self.weeks[2]]
        self.components = [self.components[3]]
        self.mappings = [self.mappings[3]]
        result, error = self.run_projection(scope='module')
        self.assertIsNone(error)
        self.assertEqual(result['items'][0]['raw_total_weight'], 1)

    def test_read_failure_propagates_instead_of_successful_empty_design(self):
        self.read.side_effect = RuntimeError('unavailable')
        with self.assertRaisesRegex(RuntimeError, 'unavailable'):
            self.run_projection()


if __name__ == '__main__':
    unittest.main()
