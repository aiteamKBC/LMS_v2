"""A learner's group preset comes from their own cohort's group.

"Group 1" recurs in every cohort of a programme. A learner placed by name only
(no profile ids yet -- the state right after being added to a group) used to
inherit whichever namesake carried the most modules, so a learner in one
cohort's Group 1 was offered a sibling cohort's modules. No database: the SQL
is checked for the cohort ordering and its parameters, and the callers for
passing the learner's cohort through.
"""
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase

from . import learning_plan

NO_IDS = {'programme_id': '', 'cohort_id': '', 'group_id': ''}


class GroupPresetCohortTests(SimpleTestCase):
    def test_name_lookup_ranks_the_learners_cohort_first(self):
        with patch.object(learning_plan, '_rows', return_value=[{'module_ids': ['RISK']}]) as rows, \
                patch.object(learning_plan, '_manual_roster_module_ids', return_value=set()):
            self.assertEqual(
                learning_plan._group_module_ids('PCP L6', 'Group 1', cohort='May 2025', cohort_id='COH-1'),
                ['RISK'],
            )
        sql, params = rows.call_args.args
        self.assertEqual(sql.count('%s'), len(params))
        self.assertEqual(params, ['Group 1', 'PCP L6', 'PCP L6', 'COH-1', 'COH-1',
                                  'May 2025', 'May 2025', 'May 2025'])
        # The cohort decides before the module count does.
        self.assertLess(sql.index('cohort_name'), sql.index('jsonb_array_length'))

    def test_without_a_cohort_every_namesake_ties_as_before(self):
        with patch.object(learning_plan, '_rows', return_value=[]) as rows:
            learning_plan._group_module_ids('PCP L6', 'Group 1')
        sql, params = rows.call_args.args
        self.assertEqual(sql.count('%s'), len(params))
        self.assertEqual(params[3:], ['', '', '', '', ''])

    def test_an_unlinked_learner_is_looked_up_inside_their_cohort(self):
        learner = SimpleNamespace(programme='PCP L6', cohort='May 2025', group='Group 1')
        with patch.object(learning_plan, 'placement_ids', return_value=dict(NO_IDS)), \
                patch.object(learning_plan, '_group_module_ids', return_value=['RISK']) as preset:
            self.assertEqual(learning_plan.learner_group_module_ids(learner), ['RISK'])
        preset.assert_called_once_with('PCP L6', 'Group 1', group_id='', cohort='May 2025')

    def test_a_linked_group_id_still_decides_alone(self):
        learner = SimpleNamespace(programme='PCP L6', cohort='May 2025', group='Group 1')
        ids = dict(NO_IDS, cohort_id='COH-1', group_id='GRP-1')
        with patch.object(learning_plan, 'placement_ids', return_value=ids), \
                patch.object(learning_plan, '_group_module_ids', return_value=['RISK']) as preset:
            learning_plan.learner_group_module_ids(learner)
        preset.assert_called_once_with('PCP L6', 'Group 1', group_id='GRP-1')

    def test_the_request_cache_keeps_namesakes_in_other_cohorts_apart(self):
        may = SimpleNamespace(programme='PCP L6', cohort='May 2025', group='Group 1')
        jan = SimpleNamespace(programme='PCP L6', cohort='Jan 2025', group='Group 1')
        cache = {}
        presets = {'May 2025': ['RISK'], 'Jan 2025': ['EVM', 'PORTFOLIO']}
        with patch.object(learning_plan, 'projection_call', return_value=dict(NO_IDS)), \
                patch.object(learning_plan, '_group_module_ids',
                             side_effect=lambda p, g, cohort='': presets[cohort]):
            self.assertEqual(learning_plan._preset_ids_for(may, cache), ['RISK'])
            self.assertEqual(learning_plan._preset_ids_for(jan, cache), ['EVM', 'PORTFOLIO'])
        self.assertEqual(set(cache), {('PCP L6', 'Group 1', 'May 2025'), ('PCP L6', 'Group 1', 'Jan 2025')})

    def test_bulk_lookup_keys_by_cohort_and_still_answers_plain_pairs(self):
        rows = [
            {'programme': 'PCP L6', 'grp': 'Group 1', 'cohort_name': 'May 2025', 'module_ids': ['RISK']},
            {'programme': 'PCP L6', 'grp': 'Group 1', 'cohort_name': '', 'module_ids': ['EVM']},
        ]
        with patch.object(learning_plan, '_rows', return_value=rows) as query, \
                patch.object(learning_plan, '_manual_roster_module_ids', return_value=set()):
            found = learning_plan.group_module_ids_bulk([
                learning_plan.preset_key('PCP L6', 'Group 1', 'May 2025'),
                ('PCP L6', 'Group 1'),
            ])
        self.assertEqual(found, {
            ('PCP L6', 'Group 1', 'May 2025'): ['RISK'],
            ('PCP L6', 'Group 1'): ['EVM'],
        })
        sql, params = query.call_args.args
        self.assertEqual(len(params), 4)
        self.assertEqual(sql.count('%s'), 4)
