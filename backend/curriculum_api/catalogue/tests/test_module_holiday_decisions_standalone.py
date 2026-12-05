"""Synthetic pure-rule/read-use-case checks; imports have no Django or I/O."""
import unittest
from unittest.mock import Mock

from curriculum_api.catalogue.domain.holiday_identity import AmbiguousHolidayIdentity
from curriculum_api.catalogue.domain.module_holiday_decisions import resolve_calendar, scoped_decision_update, decision_pairs
from curriculum_api.catalogue.application.module_calendar import calendar_candidates, module_calendars


POLICY = {'country': 'GB', 'observePublicHolidays': True, 'weekendDays': []}


def holiday(identity='H', **values):
    return {'id': 'public-' + identity, 'calendar_holiday_id': identity, 'source_kind': 'england_official',
            'country_code': 'GB', 'label': identity, 'startDate': '2030-01-01', 'endDate': '2030-01-01', **values}


def decision(identity='H', value='exclude'):
    return {'calendar_holiday_id': identity, 'decision': value}


class ModuleHolidayDecisionTests(unittest.TestCase):
    def test_new_boundaries_have_no_transitive_views_or_cycle(self):
        import ast
        import importlib.util
        from pathlib import Path
        root = Path(__file__).resolve().parents[3]
        graph = {}
        def edges(name):
            if name in graph:
                return graph[name]
            path = root.joinpath(*name.split('.')).with_suffix('.py')
            package = name.rsplit('.', 1)[0]
            if not path.exists():
                path = root.joinpath(*name.split('.'), '__init__.py')
                package = name
            graph[name] = set()
            if not path.exists():
                return graph[name]
            for node in ast.walk(ast.parse(path.read_text(encoding='utf-8-sig'))):
                targets = []
                if isinstance(node, ast.Import):
                    targets = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom):
                    base = importlib.util.resolve_name('.' * node.level + (node.module or ''), package) if node.level else node.module or ''
                    targets = [base] + [base + '.' + alias.name for alias in node.names]
                graph[name].update(target for target in targets if target.startswith('curriculum_api.'))
            return graph[name]
        for suffix in ('domain.module_holiday_decisions', 'application.module_calendar', 'infrastructure.module_calendar'):
            start = 'curriculum_api.catalogue.' + suffix
            queue, seen = [start], {start}
            while queue:
                current = queue.pop()
                for target in edges(current):
                    self.assertNotEqual(target, start, (start, current))
                    self.assertNotEqual(target, 'curriculum_api.views', (start, current))
                    if target not in seen:
                        seen.add(target)
                        queue.append(target)

    def test_no_decisions_inherits(self):
        self.assertTrue(resolve_calendar(POLICY, [holiday()])['effectiveHolidays'])

    def test_cohort_exclusion_inherited(self):
        self.assertEqual(resolve_calendar(POLICY, [holiday()], [decision()])['effectiveHolidays'], [])

    def test_module_include_restores_cohort_exclusion(self):
        self.assertTrue(resolve_calendar(POLICY, [holiday()], [decision()], [decision(value='include')])['effectiveHolidays'])

    def test_module_exclude_wins(self):
        self.assertEqual(resolve_calendar(POLICY, [holiday()], [decision(value='include')], [decision()])['effectiveHolidays'], [])

    def test_sibling_isolation_and_inputs_unchanged(self):
        rows, parent = [holiday()], [decision()]
        self.assertTrue(resolve_calendar(POLICY, rows, parent, [decision(value='include')])['effectiveHolidays'])
        self.assertEqual(resolve_calendar(POLICY, rows, parent)['effectiveHolidays'], [])
        self.assertNotIn('effective', rows[0])

    def test_public_disabled_gates_include_and_historical_authored_closures(self):
        policy = {**POLICY, 'observePublicHolidays': False}
        result = resolve_calendar(policy, [holiday(), holiday('L', source_kind='local')], [], [decision(value='include')])
        self.assertEqual(result['effectiveHolidays'], [])
        self.assertEqual(result['decisions'], [{'calendarHolidayId': 'H', 'decision': 'include'}])

    def test_archived_relationship_preserved_not_effective(self):
        result = resolve_calendar(POLICY, [holiday(is_archived=True)], [], [decision(value='include')])
        self.assertEqual(result['effectiveHolidays'], [])
        self.assertEqual(result['decisions'], [{'calendarHolidayId': 'H', 'decision': 'include'}])

    def test_out_of_scope_include_is_inert(self):
        result = resolve_calendar(POLICY, [holiday(source_kind='country_official', country_code='US')], [], [decision(value='include')])
        self.assertEqual(result['effectiveHolidays'], [])
        self.assertEqual(result['editableHolidayIds'], [])

    def test_customized_policy_retains_shared_cohort_decision(self):
        policy = {**POLICY, 'weekendDays': ['Friday']}
        self.assertEqual(resolve_calendar(policy, [holiday()], [decision()])['effectiveHolidays'], [])

    def test_empty_effective_result_is_explicit(self):
        result = resolve_calendar(POLICY, [holiday()], [], [decision()])
        self.assertIn('effectiveHolidays', result)
        self.assertEqual(result['effectiveHolidays'], [])

    def test_international_snapshot_without_identity_still_reads(self):
        policy = {**POLICY, 'country': 'US'}
        snapshot = {'id': 'json:1', 'source': 'calendarific', 'country': 'US', 'label': 'National', 'startDate': '2030-01-01'}
        candidates = calendar_candidates(policy, [], [snapshot])
        result = resolve_calendar(policy, candidates)
        self.assertEqual(len(result['effectiveHolidays']), 1)
        self.assertEqual(result['editableHolidayIds'], [])
        self.assertIn('canonical identity', result['holidays'][0]['decisionUnavailableReason'])

    def test_international_confirmed_identity_and_cohort_exclusion(self):
        policy = {**POLICY, 'country': 'US'}
        raw = holiday(source_kind='country_official', country_code='US')
        snapshot = {'id': raw['id'], 'source': 'calendarific', 'country': 'US', 'startDate': '2030-01-01'}
        result = resolve_calendar(policy, calendar_candidates(policy, [raw], [snapshot]), [decision()])
        self.assertEqual(result['editableHolidayIds'], ['H'])
        self.assertEqual(result['effectiveHolidays'], [])

    def test_ambiguous_identity_not_guessed(self):
        rows = [holiday(), holiday('OTHER', id='public-H', source_kind='country_official', country_code='US')]
        with self.assertRaises(AmbiguousHolidayIdentity):
            calendar_candidates({**POLICY, 'country': 'US'}, rows, [{'id': 'public-H'}])

    def test_semantic_revision_ignores_row_id_timestamp_and_order(self):
        self.assertEqual(decision_pairs([{**decision(), 'id': 7, 'updated_at': 'a'}, decision('B')]),
                         decision_pairs([decision('B'), {**decision(), 'id': 99, 'updated_at': 'b'}]))

    def test_omitted_preserves_all(self):
        self.assertIsNone(scoped_decision_update({}, [decision()], {}))

    def test_false_reset_is_not_a_destructive_operation(self):
        self.assertIsNone(scoped_decision_update({'resetHolidayDecisions': False}, [decision()], {}))

    def test_malformed_decision_is_validation_error(self):
        calendar = resolve_calendar(POLICY, [holiday()])
        with self.assertRaises(ValueError):
            scoped_decision_update({'holidayDecisionScope': ['H'],
                'holidayDecisions': [{'calendarHolidayId': 'H', 'decision': []}]}, [], calendar)

    def test_module_cache_separates_settings_period_preview_generation_and_empty(self):
        from curriculum_api.catalogue.application.inherited_calendar import module_schedule_holidays
        reader = Mock(side_effect=lambda row: [dict(row)])
        cache = {}
        base = {'module_catalogue_id': 'M1', 'cohort_id': 'C'}
        result = module_schedule_holidays(base, cache, module_cohort_selected_holidays=reader)
        self.assertEqual(module_schedule_holidays(base, cache, module_cohort_selected_holidays=reader), result)
        for change in ({'module_catalogue_id': 'M2'}, {'calendarPolicy': {'country': 'US'}},
                       {'holidayCalendar': {'decisions': [decision()]}}, {'start_date': '2031-01-01'},
                       {'previewContext': 'draft'}, {'calendarGeneration': 2}):
            self.assertNotEqual(module_schedule_holidays({**base, **change}, cache,
                module_cohort_selected_holidays=reader), result)
        self.assertEqual(reader.call_count, 7)
        self.assertEqual(module_schedule_holidays({**base, 'holidays': []}, cache,
            module_cohort_selected_holidays=reader), [])
        self.assertEqual(reader.call_count, 7)

    def test_empty_clears_only_explicit_scope(self):
        calendar = resolve_calendar(POLICY, [holiday(), holiday('A', is_archived=True), holiday('B')])
        result = scoped_decision_update({'holidayDecisionScope': ['H'], 'holidayDecisions': []},
                                        [decision(), decision('A'), decision('B')], calendar)
        self.assertEqual(result, {'remove': ['H'], 'upsert': []})

    def test_reset_preserves_hidden_and_archived(self):
        calendar = resolve_calendar(POLICY, [holiday(), holiday('A', is_archived=True)])
        result = scoped_decision_update({'holidayDecisionScope': ['H'], 'resetHolidayDecisions': True},
                                        [decision(), decision('A')], calendar)
        self.assertEqual(result['remove'], ['H'])

    def test_null_and_unauthorized_scope_rejected(self):
        calendar = resolve_calendar(POLICY, [holiday(), holiday('A', is_archived=True)])
        for payload in ({'holidayDecisions': None, 'holidayDecisionScope': ['H']},
                        {'holidayDecisions': [], 'holidayDecisionScope': ['A']},
                        {'holidayDecisions': []}, {'resetHolidayDecisions': None, 'holidayDecisionScope': []}):
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                scoped_decision_update(payload, [], calendar)

    def test_duplicate_decisions_idempotent_but_conflicts_rejected(self):
        calendar = resolve_calendar(POLICY, [holiday()])
        item = {'calendarHolidayId': 'H', 'decision': 'exclude'}
        payload = {'holidayDecisionScope': ['H', 'H'], 'holidayDecisions': [item, item]}
        self.assertEqual(scoped_decision_update(payload, [], calendar)['upsert'], [('H', 'exclude')])
        payload['holidayDecisions'].append({**item, 'decision': 'include'})
        with self.assertRaises(ValueError):
            scoped_decision_update(payload, [], calendar)

    def test_read_use_case_batches_relationships_and_keeps_siblings_separate(self):
        rows = [{'module_catalogue_id': 'M1', 'cohort_id': 'C'}, {'module_catalogue_id': 'M2', 'cohort_id': 'C'}]
        own = Mock(return_value={'M1': [decision(value='include')]})
        parent = Mock(return_value={'C': [decision()]})
        definitions = Mock(return_value=[holiday()])
        result = module_calendars(rows, prepare_settings=lambda items: [{**r, '_effective_calendar_policy': POLICY} for r in items],
            read_holidays=definitions, read_decisions=own, read_cohort_decisions=parent,
            read_parents=Mock(return_value={'C': {}}), read_international=Mock(side_effect=AssertionError('No provider')))
        own.assert_called_once_with(['M1', 'M2'])
        parent.assert_called_once_with(['C'])
        definitions.assert_called_once_with()
        self.assertTrue(result[0]['holidayCalendar']['effectiveHolidays'])
        self.assertEqual(result[1]['holidayCalendar']['effectiveHolidays'], [])


class InternationalSnapshotReaderParity(unittest.TestCase):
    """Actual historical/current reader definitions, with synthetic read ports."""

    def scopes(self):
        from curriculum_api.catalogue.tests.parity.test_calendar_composition_standalone import country_scope
        return country_scope(True), country_scope(False)

    def test_injected_rows_match_original_country_year_and_duplicate_rules(self):
        import copy
        for start, end in [('2026-12-01', '2027-02-01'), ('2026-12-01', None), ('2026-12-01', '2025-01-01')]:
            old, new = self.scopes()
            env, ports, now = old
            rows = [dict(country=c, year=y, fetched_at=now, holidays=[{'id': value}])
                    for c, y, value in [('US', 2026, 'old'), ('GB', 2026, 'foreign'),
                                         ('US', 2026, 'new'), ('US', 2027, 'next')]]
            before = copy.deepcopy(rows)
            ports['fetch_all'].return_value = rows
            expected = env['holidays_for_period']('US', start, end)
            current, current_ports, _ = new
            reader = Mock(return_value=rows)
            self.assertEqual(current['holidays_for_period']('US', start, end, read_calendars=reader), expected)
            reader.assert_called_once_with()
            current_ports['fetch_all'].assert_not_called()
            current_ports['table_exists'].assert_not_called()
            self.assertEqual(rows, before)

    def test_injected_empty_missing_and_expired_rows_keep_original_errors(self):
        from datetime import timedelta
        for state in ('empty', 'missing_year', 'expired', 'missing_stamp'):
            old, new = self.scopes()
            original, ports, now = old
            rows = [] if state == 'empty' else [dict(country='US', year=2027 if state == 'missing_year' else 2026,
                fetched_at=None if state == 'missing_stamp' else now - timedelta(days=30 if state == 'expired' else 0), holidays=[])]
            ports['fetch_all'].return_value = rows
            with self.assertRaises(original['CalendarUnavailable']) as expected:
                original['holidays_for_period']('US', '2026-01-01')
            current, current_ports, _ = new
            reader = Mock(return_value=rows)
            with self.assertRaises(current['CalendarUnavailable']) as actual:
                current['holidays_for_period']('US', '2026-01-01', read_calendars=reader)
            self.assertEqual(str(actual.exception), str(expected.exception))
            reader.assert_called_once_with()
            current_ports['fetch_all'].assert_not_called()

    def test_missing_dates_never_load_injected_rows(self):
        _, (current, ports, _) = self.scopes()
        reader = Mock(side_effect=AssertionError('Unexpected snapshot read'))
        with self.assertRaisesRegex(current['CalendarUnavailable'], 'Set delivery dates'):
            current['holidays_for_period']('US', None, read_calendars=reader)
        reader.assert_not_called()
        ports['fetch_all'].assert_not_called()

    def test_injected_read_failure_propagates_without_fallback(self):
        _, (current, ports, _) = self.scopes()
        reader = Mock(side_effect=RuntimeError('Synthetic storage unavailable'))
        with self.assertRaisesRegex(RuntimeError, 'Synthetic storage unavailable'):
            current['holidays_for_period']('US', '2026-01-01', read_calendars=reader)
        reader.assert_called_once_with()
        ports['fetch_all'].assert_not_called()


if __name__ == '__main__':
    unittest.main()
