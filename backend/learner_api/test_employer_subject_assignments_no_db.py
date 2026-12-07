"""Synthetic Aptem topic projections; no database or external services."""
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

from . import employer_performance as performance


def module(identity, title):
    return {'id': identity, 'title': title, 'moduleId': identity,
            'detail': {}, '_subject': {'activities': []}}


class EmployerSubjectAssignmentsTests(SimpleTestCase):
    def project(self, modules, planned=(), submitted=(), registry=False, kind='commercial'):
        cursor = MagicMock()
        cursor.__enter__.return_value = cursor
        cursor.fetchall.side_effect = [list(planned), list(submitted)]
        cursor.fetchone.return_value = ('visibility' if registry else None,)
        source = SimpleNamespace(pk=101, aptem_id='500')
        profile = SimpleNamespace(pk=17, enrolment_id=101)
        with patch.object(performance, 'connections', {'enrolment': SimpleNamespace(cursor=lambda: cursor)}), \
                patch('learner_api.canonical_learning.require_profile', return_value={
                    'id': 17, 'enrolment_id': 101, 'aptem_id': 500, 'learner_type': kind,
                }), \
                patch('learner_api.identity.learner_profile_for_source', return_value=profile):
            result = performance.module_assignments(source, kind, modules)
        return result, cursor

    def test_same_topic_is_shown_on_both_assigned_deliveries_for_both_learner_types(self):
        modules = [module('juliane', 'Juliane - Strategy and Planning - Oct 2025'),
                   module('charl', 'Charl - Strategy and Planning - Oct 2025'),
                   module('other', 'Customer Journey Optimisation')]
        before = deepcopy(modules)
        for kind in ('commercial', 'apprenticeship'):
            with self.subTest(kind=kind):
                result, cursor = self.project(modules, [(7, 'M.MI&P 1: Marketing Strategy and Planning - Assignment'),
                                                       (8, 'M.MI&P 2: Marketing Strategy and Planning - Assignment')],
                                              [(7,), (7,), (999,)], kind=kind)
                expected = {'key': 'strategy and planning', 'submitted': 1, 'total': 2}
                self.assertEqual(result['juliane'], {'submitted': 0, 'total': 0, 'subject': expected})
                self.assertEqual(result['charl']['subject'], expected)
                self.assertEqual(result['other'], {'submitted': 0, 'total': 0})
                calls = cursor.execute.call_args_list
                self.assertEqual(calls[0].args[1], [500])
                self.assertNotIn('Aptem_users', calls[0].args[0])
                self.assertNotIn('Created_users', calls[0].args[0])
                self.assertEqual(calls[-1].args[1], [kind, '101', '', ''])
                self.assertNotIn('UNION SELECT', calls[-1].args[0])
        self.assertEqual(modules, before)

    def test_restored_evidence_and_repeated_plan_rows_count_each_component_once(self):
        result, cursor = self.project([module('one', 'Strategy and Planning')],
            [(7, 'Strategy and Planning'), (7, 'Strategy and Planning'), (8, 'Strategy and Planning')],
            [(7,), (7,), (8,)], registry=True)
        self.assertEqual(result['one']['subject']['submitted'], 2)
        self.assertEqual(result['one']['subject']['total'], 2)
        self.assertIn('UNION SELECT component_id', cursor.execute.call_args.args[0])
        self.assertEqual(cursor.execute.call_args.args[1], ['commercial', '101', '', ''] * 2)

    def test_planned_but_unsubmitted_assignments_are_zero_not_unavailable(self):
        result, _ = self.project([module('one', 'Dr.Fredah - Strategy &amp; Planning - Jan 26')],
                                [(7, 'L2: Marketing Strategy and Planning - Assignment')])
        self.assertEqual(result['one']['subject'], {'key': 'strategy and planning', 'submitted': 0, 'total': 1})

    def test_unrelated_and_introductory_assignments_do_not_supply_a_denominator(self):
        result, cursor = self.project([module('one', 'Strategy and Planning')],
            [(7, 'Marketing Strategy and Planning Introduction'), (8, 'Planning - Assignment')])
        self.assertEqual(result['one'], {'submitted': 0, 'total': 0})
        self.assertEqual(cursor.execute.call_count, 1)

    def test_missing_plan_cannot_turn_visible_evidence_into_a_hundred_percent_rate(self):
        result, cursor = self.project([module('one', 'Strategy and Planning')])
        self.assertEqual(result['one'], {'submitted': 0, 'total': 0})
        self.assertEqual(cursor.execute.call_count, 1)

    def test_native_assignments_keep_their_existing_submission_rule_and_skip_topic_reads(self):
        row = module('one', 'Strategy and Planning')
        row['_subject']['activities'] = [{'id': 'native', 'category': 'assignment'}]
        result, cursor = self.project([row], [('native',)])
        self.assertEqual(result['one'], {'submitted': 1, 'total': 1})
        self.assertEqual(cursor.execute.call_count, 1)
        self.assertIn("status <> 'draft'", cursor.execute.call_args.args[0])

    def test_longest_topic_wins_and_ambiguous_topics_remain_unknown(self):
        self.assertEqual(performance._matching_subject(module('one', 'Coach - Digital Marketing Strategy'),
            ['marketing strategy', 'digital marketing strategy']), 'digital marketing strategy')
        self.assertIsNone(performance._matching_subject(module('one', 'Digital Marketing and Marketing Strategy'),
            ['digital marketing', 'marketing strategy']))

    def test_no_aptem_identity_or_no_modules_never_reads_storage(self):
        with patch.object(performance, 'connections', {}), \
             patch('learner_api.canonical_learning.require_profile', return_value={
                 'id': 17, 'enrolment_id': 101, 'aptem_id': None, 'learner_type': 'commercial',
             }):
            self.assertEqual(performance.subject_assignments(SimpleNamespace(pk=101), 'commercial',
                             [module('one', 'Strategy and Planning')]), {})
            self.assertEqual(performance.subject_assignments(SimpleNamespace(pk=101, aptem_id='500'),
                             'commercial', []), {})
