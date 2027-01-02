"""Preserve dev's group-ID ownership when integrating main's namesake checks."""
from types import SimpleNamespace
from unittest.mock import patch
from django.test import SimpleTestCase
from . import learning_plan
from .learning_plans.infrastructure import assignment_reads as reads

NO_IDS = {'programme_id': '', 'cohort_id': '', 'group_id': ''}


class GroupPresetCohortTests(SimpleTestCase):
    def test_group_id_decides_before_names_in_other_cohorts(self):
        with patch.object(reads, '_rows', return_value=[{'module_ids': ['RISK']}]) as rows, \
             patch.object(reads, '_manual_roster_module_ids', return_value=set()):
            self.assertEqual(reads._group_module_ids('PCP L6', 'Group 1', group_id='GRP-1'), ['RISK'])
        sql, params = rows.call_args.args
        self.assertEqual(params, ['GRP-1'])
        self.assertEqual(sql.count('%s'), len(params))
        self.assertIn('WHERE group_id = %s', sql)
        self.assertNotIn('WHERE group_name', sql)

    def test_without_a_group_no_lookup_is_attempted(self):
        with patch.object(reads, '_rows') as rows:
            self.assertEqual(reads._group_module_ids('PCP L6', ''), [])
        rows.assert_not_called()

    def test_unlinked_learner_never_inherits_a_namesakes_modules(self):
        learner = SimpleNamespace(programme='PCP L6', cohort='May 2025', group='Group 1')
        with patch.object(learning_plan, 'placement_ids', return_value=dict(NO_IDS)), \
             patch.object(learning_plan, '_group_module_ids') as preset:
            self.assertEqual(learning_plan.learner_group_module_ids(learner), [])
        preset.assert_not_called()

    def test_linked_group_id_still_decides_alone(self):
        learner = SimpleNamespace(programme='PCP L6', cohort='May 2025', group='Group 1')
        ids = dict(NO_IDS, cohort_id='COH-1', group_id='GRP-1')
        with patch.object(learning_plan, 'placement_ids', return_value=ids), \
             patch.object(learning_plan, '_group_module_ids', return_value=['RISK']) as preset:
            self.assertEqual(learning_plan.learner_group_module_ids(learner), ['RISK'])
        preset.assert_called_once_with('', '', group_id='GRP-1')

    def test_request_cache_keeps_namesakes_apart_by_canonical_group(self):
        may = SimpleNamespace(group_id='MAY', group='Group 1')
        jan = SimpleNamespace(group_id='JAN', group='Group 1')
        cache = {}
        with patch.object(reads, 'projection_call', side_effect=lambda op, fn, learner: {'group_id': learner.group_id}), \
             patch.object(reads, '_group_module_ids', side_effect=lambda p, g, group_id: {'MAY': ['RISK'], 'JAN': ['EVM']}[group_id]) as preset:
            self.assertEqual(reads._preset_ids_for(may, cache), ['RISK'])
            self.assertEqual(reads._preset_ids_for(jan, cache), ['EVM'])
            self.assertEqual(reads._preset_ids_for(may, cache), ['RISK'])
        self.assertEqual(set(cache), {('group_id', 'MAY'), ('group_id', 'JAN')})
        self.assertEqual(preset.call_count, 2)

    def test_bulk_legacy_pairs_keep_empty_results_and_exclude_manual_rosters(self):
        records = [{'programme': 'PCP L6', 'grp': 'Group 1', 'module_ids': ['RISK', 'MANUAL']}]
        with patch.object(reads, '_rows', return_value=records) as query, \
             patch.object(reads, '_manual_roster_module_ids', return_value={'MANUAL'}):
            found = reads.group_module_ids_bulk([('PCP L6', 'Group 1'), ('PCP L6', 'Missing')])
        self.assertEqual(found, {('PCP L6', 'Group 1'): ['RISK'], ('PCP L6', 'Missing'): []})
        sql, params = query.call_args.args
        self.assertEqual(sql.count('%s'), len(params))
        self.assertEqual(params, [['PCP L6', 'PCP L6'], ['Group 1', 'Missing']])
