"""Imported planned-hour policy and shared readers, with no database access."""
from copy import deepcopy
from datetime import date
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

from .legacy_planned_hours import planned_hours
from . import dashboard_training as training, my_learning
from .employer_performance import module_learning_metrics


class LegacyPlannedHoursTests(SimpleTestCase):
    def test_cutoff_uses_the_learner_start_including_february_in_the_new_rule(self):
        for programme, multiplier in (
            ('Marketing Executive Level 4', 8), ('Marketing Manager Level 6', 8),
            ('PCP', 9), ('Project Controls Professional Level 6', 9),
        ):
            for start, expected in (
                (date(2025, 10, 1), 60), (date(2026, 1, 31), 60),
                (date(2026, 2, 1), 10 * multiplier),
                (date(2026, 2, 28), 10 * multiplier),
                (date(2026, 3, 1), 10 * multiplier),
                (date(2027, 1, 1), 10 * multiplier),
            ):
                with self.subTest(programme=programme, start=start):
                    module = {'total_otjh': 10, 'start_date': '2025-01-01'}
                    owner = {'start_date': start, 'programme': programme}
                    self.assertEqual(planned_hours('legacy:8', module, owner), expected)
                    self.assertEqual(module['total_otjh'], 10)
                    self.assertEqual(planned_hours('current:M1', module, owner), 10)

    def test_before_cutoff_applies_to_any_programme_and_decimal_hours(self):
        owner = {'start_date': '2026-01-31', 'programme': 'Leadership'}
        self.assertEqual(planned_hours('legacy:8', {'total_otjh': 1.25}, owner), 7.5)

    def test_unknown_metadata_does_not_invent_a_coefficient_or_hours(self):
        for owner in ({}, {'start_date': 'invalid', 'programme': 'Marketing'},
                      {'start_date': '2026-02-01', 'programme': 'Leadership'}):
            with self.subTest(owner=owner):
                self.assertEqual(planned_hours('legacy:8', {'total_otjh': 10}, owner), 10)
        owner = {'start_date': '2026-02-01', 'programme': 'MARKETING'}
        self.assertEqual(planned_hours('legacy:8', {'total_otjh': 0}, owner), 0)
        self.assertIsNone(planned_hours('legacy:8', {}, owner))

    def test_catalogue_overview_and_employer_share_target_without_multiplying_actual_hours(self):
        for kind in ('commercial', 'apprenticeship'):
            for start, programme, target in (
                ('2026-01-31', 'Marketing', 60), ('2026-02-01', 'Marketing', 80),
                ('2026-02-01', 'PCP', 90),
            ):
                with self.subTest(kind=kind, start=start, programme=programme):
                    owner = {'start_date': start, 'programme': programme}
                    modules = {'M1': {'id': 'M1', 'total_otjh': 10}}
                    subject = {'id': 'legacy:8', 'title': 'Imported', 'moduleId': 'M1', 'activities': []}
                    displayed = training.display_modules([subject], modules, {}, {}, owner=owner)
                    self.assertEqual(displayed[0]['detail']['total_otjh'], target)
                    card = {'id': 'legacy:8', 'source': 'legacy', 'moduleId': 'M1',
                            'actualHours': 12, 'planModule': None}
                    metadata = {'modules': modules, 'current_subjects': [], 'record_ids': []}
                    context = ([], [], [], {'components': []}, [], [], set(), set(), {}, metadata, [])
                    with patch.object(my_learning, 'load_context', return_value=context), \
                         patch.object(my_learning, 'assemble_cards', side_effect=lambda *a, **kw: ([deepcopy(card)], {})), \
                         patch('learner_api.my_learning_ksbs.read_card_ksb_mappings', return_value={}):
                        source = SimpleNamespace()
                        for _ in range(2):
                            catalogue = my_learning.read_catalogue(source, kind, owner, card_metrics_only=True)
                            self.assertEqual(catalogue['modules'][0]['plannedHours'], target)
                            result = module_learning_metrics(source, kind, owner, displayed)
                            self.assertEqual(result['legacy:8']['hoursProgress'], {'actual': 12, 'planned': target})
                    self.assertEqual(modules['M1']['total_otjh'], 10)
                    self.assertEqual(card['actualHours'], 12)
                    self.assertNotIn('plannedHours', card)

    def test_selected_training_detail_uses_raw_metadata_once(self):
        owner = {'start_date': '2026-02-01', 'programme': 'PCP'}
        module = {'id': 'M1', 'total_otjh': 10}
        subject = {'id': 'legacy:8', 'title': 'Imported', 'moduleId': 'M1', 'activities': []}
        selected = training.display_modules([subject], {'M1': module}, {}, {}, owner=owner)[0]
        with patch.object(training, 'connections', {'enrolment': MagicMock()}), \
             patch.object(training.schedule, 'plan_sessions', return_value=[]), \
             patch.object(training.schedule, '_canonical_module_progress', return_value={}), \
             patch.object(training.schedule, '_canonical_actual_rows', return_value=[]):
            result = training.selected_detail(SimpleNamespace(email=''), owner, None, [], selected,
                {'M1': module}, {}, facts=([subject], {}), metadata=module)
        self.assertEqual(result['detail']['total_otjh'], 90)
        self.assertEqual(module['total_otjh'], 10)
        self.assertIsNone(result['actual'])
