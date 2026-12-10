"""read_module_calendar_context counts authored weeks when none is stored (no database)."""
from unittest.mock import patch

from django.test import SimpleTestCase

from ... import delivery_calendar


class AuthoredWeekCountTests(SimpleTestCase):
    """The normalised database has no modules.weeks_number column.

    A calendar-weeks module then planned zero study weeks, so the learner
    calendar and the coach timetable dropped every one of its live sessions.
    """

    def read(self, rows, stored, weeks):
        calls = []

        def fetch(table, *args, **kwargs):
            calls.append(table)
            if table == 'weeks':
                return weeks
            return stored

        with patch('curriculum_api.catalogue.infrastructure.authoring_runtime.authoring_fetch_all', side_effect=fetch), \
                patch.object(delivery_calendar, 'hydrate_module_calendars', side_effect=lambda merged: merged):
            return delivery_calendar.read_module_calendar_context(rows), calls

    def test_missing_weeks_number_counts_active_week_rows(self):
        rows, calls = self.read(
            [{'module_catalogue_id': 'M1'}],
            [{'module_catalogue_id': 'M1', 'week_boundary_mode': 'calendar', 'start_date': '2026-12-06'}],
            [{'module_catalogue_id': 'M1', 'status': 'active'},
             {'module_catalogue_id': 'M1', 'status': 'active'},
             {'module_catalogue_id': 'M1', 'status': 'inactive'},
             {'module_catalogue_id': 'M1', 'status': 'active', 'deleted_at': '2026-12-01'}],
        )
        self.assertEqual(rows[0]['weeks_number'], 2)
        self.assertEqual(calls.count('weeks'), 1)

    def test_stored_weeks_number_wins_without_reading_weeks(self):
        rows, calls = self.read(
            [{'module_catalogue_id': 'M1'}],
            [{'module_catalogue_id': 'M1', 'weeks_number': 9}],
            [{'module_catalogue_id': 'M1', 'status': 'active'}],
        )
        self.assertEqual(rows[0]['weeks_number'], 9)
        self.assertNotIn('weeks', calls)

    def test_caller_supplied_weeks_number_is_left_alone(self):
        rows, calls = self.read(
            [{'module_catalogue_id': 'M1', 'weeks_number': None}],
            [{'module_catalogue_id': 'M1'}],
            [{'module_catalogue_id': 'M1', 'status': 'active'}],
        )
        self.assertIsNone(rows[0]['weeks_number'])
        self.assertNotIn('weeks', calls)

    def test_module_without_week_rows_keeps_no_count(self):
        rows, _calls = self.read(
            [{'module_catalogue_id': 'M1'}],
            [{'module_catalogue_id': 'M1'}],
            [],
        )
        self.assertNotIn('weeks_number', rows[0])
