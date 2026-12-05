"""Run directly with Python: the group states when a module's sessions run.

Current production domain functions with real dependencies; no database.

The rule under test: the group is where a cohort is told when it meets, so the
delivery days and clock it states govern every module delivered to it. A
module's own stored pattern answers only where its group states none.
"""
import unittest
import sys
from pathlib import Path

ROOT = Path(__file__).parents[2]
sys.path.insert(0, str(ROOT.parent))
def load():
    # Exercise the current pure owners with the same production dependencies.
    from functools import partial
    from curriculum_api.catalogue.domain import delivery_pattern
    from curriculum_api.catalogue.domain.delivery_values import module_session_clock
    from curriculum_api.session_overrides import override_clock
    from curriculum_api.weekly_schedule import module_weekly_schedule
    return {
        'module_weekly_schedule': module_weekly_schedule,
        'module_delivery_row': partial(delivery_pattern.module_delivery_row,
                                      module_weekly_schedule=module_weekly_schedule),
        'module_session_clock': module_session_clock,
        'module_live_session_clock': partial(delivery_pattern.module_live_session_clock,
            module_session_clock=module_session_clock, override_clock=override_clock,
            module_weekly_schedule=module_weekly_schedule),
    }


views = load()
# G2 as it is stored: Thursday, 09:00-11:00.
GROUP = {'session_week_day': 'Thursday', 'session_start_time': '09:00', 'session_end_time': '11:00'}


class GroupFirstTests(unittest.TestCase):
    def test_explicit_custom_days_and_per_day_clocks_outrank_group_defaults(self):
        module = {
            'schedule_mode': 'custom', 'session_week_day': 'Monday, Thursday',
            'weekly_schedule': [
                {'day': 'Monday', 'startTime': '14:00', 'endTime': '16:00'},
                {'day': 'Thursday', 'startTime': '18:00', 'endTime': '19:00'},
            ],
        }
        self.assertEqual(views['module_delivery_row'](module, GROUP), module)
        self.assertEqual(self.clock(module, session_date='2026-09-07'), ('14:00', '16:00'))
        self.assertEqual(self.clock(module), ('18:00', '19:00'))
        self.assertEqual(GROUP['session_week_day'], 'Thursday')

    def clock(self, module, group=GROUP, session_date='2026-09-03'):
        return views['module_session_clock'](module, group, session_date)[:2]

    def test_the_group_states_the_day_and_clock_a_module_runs_to(self):
        # The module was authored to its own slot; the group has since moved.
        module = {'session_week_day': 'Monday', 'session_start_time': '14:00', 'session_end_time': '16:00'}
        resolved = views['module_delivery_row'](module, GROUP)
        self.assertEqual(resolved['session_week_day'], 'Thursday')
        self.assertEqual((resolved['session_start_time'], resolved['session_end_time']), ('09:00', '11:00'))
        self.assertEqual(self.clock(module), ('09:00', '11:00'))

    def test_a_module_answers_where_its_group_states_nothing(self):
        module = {'session_week_day': 'Monday', 'session_start_time': '14:00', 'session_end_time': '16:00'}
        for group in ({}, None, {'session_week_day': '', 'session_start_time': '', 'session_end_time': ''}):
            resolved = views['module_delivery_row'](module, group)
            self.assertEqual(resolved['session_week_day'], 'Monday', group)
            self.assertEqual(self.clock(module, group), ('14:00', '16:00'), group)

    def test_a_group_that_states_a_clock_but_no_day_delivers_on_no_day(self):
        # A group that has been given a slot has stated its days, and stating
        # none of them is an answer. The module's own day is a copy left by
        # whatever created it, not a second opinion to fall back on.
        module = {'session_week_day': 'Monday, Friday', 'session_start_time': '14:00', 'session_end_time': '16:00'}
        resolved = views['module_delivery_row'](module, {'session_start_time': '09:00', 'session_end_time': '11:00'})
        self.assertEqual(resolved['session_week_day'], '')
        self.assertEqual((resolved['session_start_time'], resolved['session_end_time']), ('09:00', '11:00'))

    def test_a_weekday_table_cannot_add_days_back_to_a_dayless_group(self):
        # Same rule through the other door: the table is the module's own
        # refinement of a pattern the group no longer has.
        module = {'weekly_schedule': [{'day': 'Monday', 'startTime': '14:00', 'endTime': '16:00'}]}
        resolved = views['module_delivery_row'](module, {'session_start_time': '09:00', 'session_end_time': '11:00'})
        self.assertEqual(views['module_weekly_schedule'](resolved), [])
        self.assertEqual(resolved['session_week_day'], '')

    def test_a_stale_per_weekday_slot_no_longer_outranks_the_group(self):
        # The bug this rule exists for: the module kept a copy of the clock the
        # group has since moved away from, and the copy won.
        module = {'weekly_schedule': [{'day': 'Thursday', 'startTime': '07:00', 'endTime': '09:00'}]}
        self.assertEqual(self.clock(module), ('09:00', '11:00'))

    def test_the_group_naming_its_days_replaces_a_module_weekday_table(self):
        module = {'weekly_schedule': [{'day': 'Monday', 'startTime': '14:00', 'endTime': '16:00'}]}
        resolved = views['module_delivery_row'](module, GROUP)
        # Kept, the Monday slot would quietly add back a day the group does not
        # deliver on -- and the plan reads its days from this table first.
        self.assertEqual(views['module_weekly_schedule'](resolved), [])
        self.assertEqual(resolved['session_week_day'], 'Thursday')

    def test_a_weekday_table_still_answers_where_the_group_states_no_clock(self):
        module = {'weekly_schedule': [{'day': 'Thursday', 'startTime': '07:00', 'endTime': '09:00'}]}
        self.assertEqual(self.clock(module, {}), ('07:00', '09:00'))

    def test_one_date_moved_on_purpose_is_not_taken_back_by_the_group(self):
        # A per-date exception is a decision about that date -- a session people
        # were told about -- not a pattern the group can overrule.
        module = {'session_overrides': {'1': {'date': '2026-09-03', 'startTime': '13:00',
                                              'endTime': '15:00', 'durationMinutes': 120}}}
        self.assertEqual(self.clock(module), ('13:00', '15:00'))
        # Every other date still runs to the group's clock.
        self.assertEqual(self.clock(module, session_date='2026-09-10'), ('09:00', '11:00'))

    def test_nothing_is_written_back_to_the_module_row(self):
        module = {'session_week_day': 'Monday', 'session_start_time': '14:00'}
        before = dict(module)
        views['module_delivery_row'](module, GROUP)
        self.assertEqual(module, before)


if __name__ == '__main__':
    unittest.main()
