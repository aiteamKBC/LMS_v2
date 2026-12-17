"""A single canonical booking must not load unrelated coach calendars/plans."""
from unittest.mock import patch
from django.test import SimpleTestCase
from django.db.backends.postgresql.base import DatabaseWrapper
from . import views
from learner_api.models import LearnerProfile


class BookingResolutionScopeTests(SimpleTestCase):
    def test_native_occurrence_scopes_existing_resolver_and_preserves_full_event(self):
        for key in ('review:42:REV-SYNTHETIC:2', 'review:42:REV-SYNTHETIC:manual:ADD-SYNTHETIC'):
            with self.subTest(key=key):
                event = {'eventKey': key, 'status': 'completed', 'reviewInstanceId': 'REVI-SYNTHETIC'}
                with patch.object(views, 'collect_generated_timetable', return_value={
                    'events': [event], 'owner_name': 'Synthetic'}) as collect:
                    self.assertEqual(views.find_generated_timetable_event('coach@example.invalid', key), (event, 'Synthetic'))
                collect.assert_called_once_with('coach@example.invalid', learner_id=42,
                    include_live_sessions=False, include_scheduler_queues=False)

    def test_legacy_keys_keep_existing_resolution(self):
        with patch.object(views, 'collect_generated_timetable', return_value={
                'events': [], 'owner_name': 'Synthetic'}) as collect:
            self.assertEqual(views.find_generated_timetable_event('coach@example.invalid', 'mcr:42:2:2026-09-01'), (None, 'Synthetic'))
        collect.assert_called_once_with('coach@example.invalid')

    def test_profile_scope_retains_owner_filter_and_joins_placement(self):
        captured = []
        # Capture the actual query before executing it, with no database access.
        def iterate(query):
            captured.append(query.query)
            return iter([])
        from django.db.models.query import QuerySet
        with patch.object(QuerySet, '__iter__', iterate), patch.object(views, 'fetch_source_schedule_rows', return_value=({}, {})), \
                patch('learner_api.learner_coach_columns.learner_coach_keyed', return_value=True):
            views.fetch_caseload_timetable_profiles('coach@example.invalid', learner_id=42)
            query = next(query for query in captured if query.model is LearnerProfile)
            sql, params = query.get_compiler(connection=DatabaseWrapper(
                {'ENGINE': 'django.db.backends.postgresql', 'NAME': 'compile_only'}, 'compile_only')).as_sql()
        self.assertIn('coach@example.invalid', params)
        self.assertIn(42, params)
        for table in ('programmes', 'cohorts', 'groups'):
            self.assertIn(f'"curriculum"."{table}"', sql)
