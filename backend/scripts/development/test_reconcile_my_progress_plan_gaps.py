import copy
import unittest
from reconcile_my_progress_plan_gaps import admission, definition_problem, verify_plan


class PlanScopeTests(unittest.TestCase):
    def definition(self):
        return {'component': {'id': 'C', 'module_catalogue_id': 'M', 'week_id': 'W',
                'type': 'reading', 'settings_json': {}, 'title': 'Synthetic', 'expected_otjh': 1},
                'week': {'id': 'W', 'status': 'active'},
                'module': {'module_catalogue_id': 'M', 'status': 'active'}}

    def test_deleted_parent_rejected_even_when_component_active(self):
        a, b = self.definition(), self.definition()
        b['week']['deleted_at'] = '2026-01-01'
        self.assertEqual(definition_problem(a, b), 'missing_or_retired_parent')

    def test_assignment_and_recording_are_excluded(self):
        for kind in ('assignment', 'live_session', 'recording_placeholder'):
            a, b = self.definition(), self.definition()
            a['component']['type'] = b['component']['type'] = kind
            self.assertEqual(definition_problem(a, b), 'separate_workflow')

    def test_changed_definition_is_not_imported(self):
        a, b = self.definition(), self.definition()
        b['component']['expected_otjh'] = 2
        self.assertEqual(definition_problem(a, b), 'definition_changed')

    def test_existing_recording_opt_in_never_allows_live_or_assignment_links(self):
        a, b = self.definition(), self.definition()
        a['component']['type'] = b['component']['type'] = 'recording_placeholder'
        self.assertIsNone(definition_problem(a, b, include_recording_placeholders=True))
        for kind in ('assignment', 'live_session'):
            a['component']['type'] = b['component']['type'] = kind
            self.assertEqual(definition_problem(a, b, include_recording_placeholders=True), 'separate_workflow')

    def fixture(self):
        candidate = {'learner_id': 1, 'uuid': 'synthetic', 'component_id': 'C',
                     'module_row': 2, 'module_id': 'M', 'week_id': 'W'}
        plan = {'modules': [{'row': {'id': 2, 'learner_id': 1, 'curriculum_module_id': 'M', 'retired_at': None}}],
                'weeks': [{'row': {'id': 3, 'plan_module_id': 2, 'curriculum_week_id': 'W'}}], 'components': []}
        return candidate, plan

    def test_content_preserving_links_allow_display_content_differences(self):
        a, b = self.definition(), self.definition()
        b['component'].update(title='Current display title', settings_json={'resourceUrl': '/current'})
        before = copy.deepcopy((a, b))
        self.assertEqual(definition_problem(a, b), 'definition_changed')
        self.assertIsNone(definition_problem(a, b, preserve_development_content=True))
        self.assertEqual((a, b), before)

    def test_content_preserving_links_still_require_identity_type_placement_and_hours(self):
        for key, value in (('id', 'OTHER'), ('module_catalogue_id', 'OTHER'),
                           ('week_id', 'OTHER'), ('type', 'video'), ('expected_otjh', 2)):
            with self.subTest(field=key):
                a, b = self.definition(), self.definition()
                b['component'][key] = value
                self.assertEqual(definition_problem(a, b, preserve_development_content=True),
                                 'definition_changed')

    def admit(self, rows, current):
        defs = {'C': self.definition()}
        return admission(rows, defs, defs, current, {1: 'synthetic'}, {('synthetic', 'M')})

    def test_retired_assignment_never_revived(self):
        row, current = self.fixture()
        current['modules'][0]['row']['retired_at'] = '2026-01-01'
        chosen, held = self.admit([row], current)
        self.assertEqual(chosen, [])
        self.assertEqual(held['missing_or_retired_owned_module'], 1)

    def test_existing_component_not_duplicated(self):
        row, current = self.fixture()
        current['components'] = [{'row': {'id': 4, 'plan_week_id': 3, 'curriculum_component_id': 'C'}}]
        chosen, held = self.admit([row], current)
        self.assertEqual(chosen, [])
        self.assertEqual(held['already_linked_in_existing_or_retired_plan'], 1)

    def test_duplicate_input_raises(self):
        row, current = self.fixture()
        with self.assertRaises(ValueError):
            self.admit([row, row], current)

    def test_new_links_do_not_allow_rewriting_existing_plan(self):
        _, before = self.fixture()
        after = copy.deepcopy(before)
        after['modules'][0]['row']['learner_id'] = 99
        with self.assertRaises(RuntimeError):
            verify_plan(before, after, [], [])


if __name__ == '__main__':
    unittest.main()
