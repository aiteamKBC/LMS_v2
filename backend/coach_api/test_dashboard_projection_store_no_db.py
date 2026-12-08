"""Dashboard GETs are independent of either historical snapshot store."""
from unittest.mock import patch
from django.db import DatabaseError
from django.test import SimpleTestCase
from coach_api.services.dashboard import sections


class DashboardProjectionStoreTests(SimpleTestCase):
    def test_every_section_reads_current_tables_even_when_both_snapshot_stores_are_missing(self):
        for section in ('summary', 'learners', 'risk', 'meetings'):
            with self.subTest(section=section), patch('coach_api.services.dashboard.current.build_current',
                    return_value={'readModel': {'source': 'current-tables'}, 'learners': [], 'meetings': {'events': []}}) as current, \
                 patch('coach_api.models.CoachDashboardSnapshot.objects') as legacy, \
                 patch('coach_api.directory_projection.dashboard_projection_sql') as shared:
                result = sections.load_section('coach@example.invalid', section)
                current.assert_called_once_with('coach@example.invalid', section=section)
                legacy.filter.assert_not_called()
                shared.assert_not_called()
                self.assertEqual(result['readModel']['source'], 'current-tables')

    def test_two_coaches_have_separate_bound_source_scopes(self):
        for owner in ('coach@example.invalid', 'other@example.invalid'):
            with patch('coach_api.services.dashboard.current.build_current', return_value={}) as current:
                sections.load_section(owner, 'summary')
                current.assert_called_once_with(owner, section='summary')

    def test_source_failure_is_not_returned_as_an_empty_or_stale_success(self):
        with patch('coach_api.services.dashboard.current.build_current', side_effect=DatabaseError('synthetic unavailable')):
            with self.assertRaisesRegex(DatabaseError, 'synthetic unavailable'):
                sections.load_section('coach@example.invalid', 'summary')
