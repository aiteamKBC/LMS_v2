"""Synthetic subject-reference regressions; no database or external service reads."""
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase

from . import my_learning


class StopAfterSubjectResolution(Exception):
    pass


class MyLearningSubjectReferenceTests(SimpleTestCase):
    def test_whitespace_in_authored_title_does_not_create_unlinked_duplicate(self):
        authored_title = 'Ray  - Project Management Professional (Apprenticeship) - PCP'
        display_title = 'Ray - Project Management Professional (Apprenticeship) - PCP'
        native = {
            'modules': [authored_title],
            'components': [{'moduleId': 'M1', 'module': authored_title,
                            'componentId': 'C1', 'component': 'Synthetic lesson'}],
            'quizAttempts': [],
        }
        metadata = {'imported_courses': {}, 'replacement_courses': {},
                    'replacement_settings': {}, 'progress_transfers': [], 'activity_dates': {}}

        cards, _ = my_learning.assemble_cards(
            native, [{'id': 'M1', 'title': display_title}], [], [], set(), set(), {},
            metadata, [], {}, [], search='synthetic',
        )

        self.assertEqual([card['id'] for card in cards], ['current:M1'])

    def test_old_unlinked_link_resolves_to_unique_assigned_module_before_loading(self):
        source = SimpleNamespace(
            training_plan=None,
            learning_plan=[{'moduleId': 'M1', 'moduleTitle': 'Ray  - PCP', 'weeks': []}],
        )
        with patch.object(my_learning, 'load_context', side_effect=StopAfterSubjectResolution) as load:
            with self.assertRaises(StopAfterSubjectResolution):
                my_learning.read_module(source, 'commercial', {'id': 7}, 'unlinked:Ray  - PCP')

        load.assert_called_once_with(source, {'id': 7}, 'current:M1')

    def test_ambiguous_or_explicit_idless_title_keeps_original_reference(self):
        for plan in (
            [{'moduleId': 'M1', 'moduleTitle': 'Ray - PCP'},
             {'moduleId': 'M2', 'moduleTitle': 'Ray  - PCP'}],
            [{'moduleId': 'M1', 'moduleTitle': 'Ray - PCP'},
             {'moduleId': None, 'moduleTitle': 'Ray  - PCP'}],
        ):
            with self.subTest(plan=plan):
                source = SimpleNamespace(training_plan=None, learning_plan=plan)
                with patch.object(my_learning, 'load_context', side_effect=StopAfterSubjectResolution) as load:
                    with self.assertRaises(StopAfterSubjectResolution):
                        my_learning.read_module(source, 'commercial', {'id': 7}, 'unlinked:Ray  - PCP')
                load.assert_called_once_with(source, {'id': 7}, 'unlinked:Ray  - PCP')

    def test_empty_unlinked_title_does_not_resolve_to_untitled_assignment(self):
        source = SimpleNamespace(training_plan=None,
                                 learning_plan=[{'moduleId': 'M1', 'moduleTitle': ''}])
        with patch.object(my_learning, 'load_context', side_effect=StopAfterSubjectResolution) as load:
            with self.assertRaises(StopAfterSubjectResolution):
                my_learning.read_module(source, 'commercial', {'id': 7}, 'unlinked:')
        load.assert_called_once_with(source, {'id': 7}, 'unlinked:')
