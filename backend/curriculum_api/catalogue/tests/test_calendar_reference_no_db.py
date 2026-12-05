"""Approved 3A policy matrix and real composition boundaries; synthetic inputs."""
from copy import deepcopy
import inspect
from itertools import product
import unittest
from unittest.mock import Mock, patch

from curriculum_api.catalogue.domain import calendar_policy as policy
from curriculum_api.catalogue.application import calendar_reference as app

ROWS = [
    dict(country_code='GB', country_name='Synthetic Kingdom', is_supported=True, default_weekend_days=['Sunday']),
    dict(country_code='SA', country_name='Synthetic Arabia', is_supported=True, default_weekend_days=['Friday', 'Saturday']),
    dict(country_code='XX', country_name='Unsupported', is_supported=False, default_weekend_days=[]),
]
REFERENCE = policy.country_reference(ROWS)
INHERIT = dict(calendar_country_code=None, observe_public_holidays=None, weekend_days_mode='inherit', weekend_days=[])


class CalendarReferenceRules(unittest.TestCase):
    def test_reference_owns_support_name_and_weekends_and_keeps_coverage_separate(self):
        result = app.reference_payload(REFERENCE)
        self.assertEqual([row['code'] for row in result], ['GB', 'SA'])
        self.assertEqual(result[0]['label'], 'Synthetic Kingdom')
        self.assertEqual(result[0]['weekendDays'], ['Sunday'])
        self.assertIn('England', result[0]['coverageLabel'])

    def test_empty_or_invalid_reference_is_unavailable(self):
        for rows in ([], None, [dict(ROWS[0], country_code='gb')], [dict(ROWS[0], default_weekend_days=['Invalid'])], [ROWS[0], ROWS[0]]):
            with self.subTest(rows=rows), self.assertRaises(policy.CalendarReferenceUnavailable):
                policy.country_reference(rows)

    def test_explicit_unknown_or_unsupported_country_never_becomes_gb(self):
        for code in ('XY', 'XX', ''):
            with self.subTest(code=code), self.assertRaises(ValueError):
                policy.policy_column_update({'country': code}, {}, REFERENCE)
            with self.assertRaises(ValueError):
                policy.effective_configuration(dict(INHERIT, calendar_country_code=code), None, REFERENCE)

    def test_country_and_public_setting_matrix(self):
        for own_country, parent_country, own_public, parent_public in product((None, 'GB', 'SA'), (None, 'GB', 'SA'), (None, False, True), (None, False, True)):
            with self.subTest(values=(own_country, parent_country, own_public, parent_public)):
                own = dict(INHERIT, calendar_country_code=own_country, observe_public_holidays=own_public)
                parent = dict(INHERIT, calendar_country_code=parent_country, observe_public_holidays=parent_public)
                before = deepcopy((own, parent))
                value = policy.effective_configuration(own, parent, REFERENCE)
                self.assertEqual(value['country'], own_country if own_country is not None else parent_country or 'GB')
                self.assertEqual(value['observePublicHolidays'], own_public if own_public is not None else parent_public if parent_public is not None else True)
                self.assertEqual((own, parent), before)

    def test_weekend_matrix_country_changes_and_explicit_empty_override(self):
        for own_country, parent_country, own_mode, parent_mode, own_days, parent_days in product(
                (None, 'GB', 'SA'), (None, 'GB', 'SA'), ('inherit', 'override'), ('inherit', 'override'),
                ([], ['Monday']), ([], ['Tuesday'])):
            with self.subTest(values=(own_country, parent_country, own_mode, parent_mode, own_days, parent_days)):
                own = dict(INHERIT, calendar_country_code=own_country, weekend_days_mode=own_mode, weekend_days=own_days)
                parent = dict(INHERIT, calendar_country_code=parent_country, weekend_days_mode=parent_mode, weekend_days=parent_days)
                code = own_country if own_country is not None else parent_country or 'GB'
                changed = own_country is not None and own_country != (parent_country or 'GB')
                expected = own_days if own_mode == 'override' else parent_days if not changed and parent_mode == 'override' else list(REFERENCE[code]['default_weekend_days'])
                self.assertEqual(policy.effective_configuration(own, parent, REFERENCE)['weekendDays'], expected)

    def test_invalid_modes_and_arrays_are_not_valid_defaults(self):
        for change in (dict(weekend_days_mode='other'), dict(weekend_days_mode='override', weekend_days=None), dict(weekend_days_mode='override', weekend_days=['Invalid'])):
            with self.subTest(change=change), self.assertRaises(ValueError):
                policy.effective_configuration(dict(INHERIT, **change), None, REFERENCE)

    def test_reads_preserve_nulls_and_explicit_values(self):
        row = deepcopy(INHERIT)
        self.assertEqual(app.resolve_configuration(row, None, REFERENCE)['stored'], INHERIT)
        self.assertEqual(row, INHERIT)
        self.assertIsNone(app.compatibility_policy(row, None, REFERENCE))
        row.update(observe_public_holidays=False, weekend_days_mode='override', weekend_days=[])
        self.assertEqual(app.compatibility_policy(row, None, REFERENCE), dict(country='GB', observePublicHolidays=False, weekendDays=[], excludedHolidayIds=[], manualHolidays=[]))

    def test_mapping_omission_false_empty_and_explicit_reset(self):
        self.assertEqual(policy.policy_column_update({}, INHERIT, REFERENCE), {})
        self.assertEqual(policy.policy_column_update({'observePublicHolidays': False}, INHERIT, REFERENCE), {'observe_public_holidays': False})
        self.assertEqual(policy.policy_column_update({'weekendDays': []}, INHERIT, REFERENCE), {'weekend_days_mode': 'override', 'weekend_days': []})
        self.assertEqual(policy.policy_column_update(None, INHERIT, REFERENCE), INHERIT)
        self.assertEqual(policy.policy_column_update({'country': None}, INHERIT, REFERENCE), {'calendar_country_code': None})

    def test_compatibility_round_trip_does_not_materialize_inherited_values(self):
        stored = dict(INHERIT, observe_public_holidays=False)
        effective = policy.effective_configuration(stored, dict(INHERIT, calendar_country_code='SA'), REFERENCE)
        update = policy.policy_column_update(effective, stored, REFERENCE, effective=effective)
        self.assertEqual(update, {'observe_public_holidays': False})
        changed = dict(effective, country='GB', weekendDays=[])
        self.assertEqual(policy.policy_column_update(changed, stored, REFERENCE, effective=effective),
            {'calendar_country_code':'GB', 'observe_public_holidays':False, 'weekend_days_mode':'override', 'weekend_days':[]})

    def test_unsafe_closure_and_exclusion_persistence_is_blocked_not_discarded(self):
        for value in ({'manualHolidays': [{'label': 'Private'}]}, {'excludedHolidayIds': ['Private']}, {'manualHolidays': 'bad'}):
            before = deepcopy(value)
            with self.assertRaises(ValueError):
                policy.policy_column_update(value, INHERIT, REFERENCE)
            self.assertEqual(value, before)

    def test_manual_draft_is_retained_but_excluded_from_delivery(self):
        value = policy.normalise_compatibility_policy(dict(country='SA', observePublicHolidays=False,
            manualHolidays=[dict(label='Private', startDate='2030-01-01')]), REFERENCE)
        before = deepcopy(value)
        self.assertEqual(policy.apply_holiday_choices(value, []), [])
        self.assertEqual(value, before)
        self.assertEqual(value['manualHolidays'][0]['label'], 'Private')

    def test_bulk_projection_loads_reference_and_parents_once_and_does_not_mutate(self):
        rows = [dict(INHERIT, module_catalogue_id=str(i), cohort_id='C') for i in range(50)]
        before = deepcopy(rows)
        reference, parents = Mock(return_value=REFERENCE), Mock(return_value={'C': dict(INHERIT, calendar_country_code='SA')})
        result = app.prepare_calendar_rows(rows, read_reference=reference, read_parents=parents)
        reference.assert_called_once_with()
        parents.assert_called_once_with(['C'])
        self.assertTrue(all(row['_effective_calendar_policy']['country'] == 'SA' for row in result))
        self.assertTrue(all(row['calendar_policy'] is None for row in result))
        self.assertEqual(rows, before)

    def test_invalid_stored_country_is_visible_and_preserved(self):
        row = dict(INHERIT, calendar_country_code='XY')
        result = app.prepare_calendar_rows([row], read_reference=lambda: REFERENCE, read_parents=Mock())[0]
        self.assertEqual(result['calendar_country_code'], 'XY')
        self.assertEqual(result['calendar_policy']['country'], 'XY')
        self.assertIn('supported', result['_calendar_error'])
        from curriculum_api.calendar_policy import read_policy
        with self.assertRaises(ValueError):
            read_policy(result)

    def test_reference_failure_is_warning_not_a_valid_empty_calendar(self):
        read = Mock(side_effect=policy.CalendarReferenceUnavailable('Reference unavailable'))
        result = app.prepare_calendar_rows([INHERIT], read_reference=read, read_parents=Mock())[0]
        self.assertEqual(result['_calendar_error'], 'Reference unavailable')
        self.assertNotIn('_effective_calendar_policy', result)
        self.assertIsNone(result['calendar_country_code'])

    def test_unwired_normalized_projection_fails_instead_of_hiding_configuration(self):
        with self.assertRaises(ValueError):
            app.require_calendar_projection([INHERIT])
        self.assertEqual(app.require_calendar_projection([{'title': 'Compatibility'}]), [{'title': 'Compatibility'}])

    def test_real_policy_writer_omission_has_no_reference_or_schema_reads(self):
        from curriculum_api.catalogue.infrastructure import delivery_calendar_runtime as runtime
        with patch.object(runtime, 'calendar_countries') as reference, patch.object(runtime, 'has_column') as columns:
            self.assertEqual(runtime.policy_write({}, dict(INHERIT), 'modules'), {})
            reference.assert_not_called()
            columns.assert_not_called()

    def test_real_policy_writer_blocks_stored_private_closure_even_on_reset(self):
        from curriculum_api.catalogue.infrastructure import delivery_calendar_runtime as runtime
        with patch.object(runtime, 'calendar_countries') as reference:
            with self.assertRaisesRegex(ValueError, 'private'):
                runtime.policy_write({'calendarPolicy': None}, {'session_holidays': [{'label': 'Private'}]}, 'modules')
            reference.assert_not_called()

    def test_inherited_module_does_not_reapply_cohort_exclusions(self):
        from curriculum_api.catalogue.infrastructure import delivery_calendar_runtime as runtime
        selected = [{'id': 'already-selected', 'source': 'gov.uk'}]
        effective = policy.effective_configuration({}, None, REFERENCE)
        with patch.object(runtime, 'module_policy', return_value=effective), patch.object(runtime, 'get_holiday_rows_safe') as read:
            self.assertEqual(runtime.module_holidays(dict(INHERIT, cohort_id='C'), selected), selected)
            read.assert_not_called()

    def test_normalized_projection_is_injected_at_all_authorized_read_compositions(self):
        from curriculum_api.catalogue.infrastructure import catalogue_resolution
        from curriculum_api.catalogue.api import structure_composition
        for module in (catalogue_resolution, structure_composition):
            self.assertIn('prepare_calendar_rows=prepare_calendar_rows', inspect.getsource(module))
