"""Directory reads use canonical identity and tolerate absent stored projections."""
import json
from contextlib import ExitStack
from datetime import date
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.db import DatabaseError
from django.test import RequestFactory, SimpleTestCase

from . import directory_projection as projection, views


OWNER = 'coach@example.test'
OTHER = 'other@example.test'


class ProjectionSourceTests(SimpleTestCase):
    def query(self, shared, legacy, emails=None):
        connection = MagicMock()
        connection.ops.quote_name.side_effect = lambda name: f'"{name}"'
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.return_value = (shared, legacy)
        with patch.object(projection, 'connections', {'default': connection}), \
             patch.object(projection.router, 'db_for_read', return_value='default'):
            result = projection.dashboard_projection_sql({OWNER} if emails is None else emails)
        return result, cursor

    def test_shared_source_works_without_the_retired_legacy_table(self):
        (database, sql, params), cursor = self.query('platform_read_models', None)
        self.assertEqual(database, 'default')
        self.assertIn('"platform_read_models"', sql)
        self.assertNotIn('owner_email', sql)
        self.assertIn("status = 'ready'", sql)
        self.assertIn('schema_version = %s', sql)
        self.assertEqual(params, ['coach.dashboard', 'coach', 23, [OWNER]])
        cursor.execute.assert_called_once()

    def test_legacy_source_still_works_without_shared_storage(self):
        (_, sql, params), _ = self.query(None, 'legacy')
        self.assertNotIn('platform_read_models', sql)
        self.assertIn('lower(trim(owner_email)) = ANY(%s)', sql)
        self.assertEqual(params, [[OWNER]])

    def test_shared_projection_takes_precedence_without_duplicate_coaches(self):
        (_, sql, params), _ = self.query('shared', 'legacy')
        self.assertIn('DISTINCT ON (email)', sql)
        self.assertIn('ORDER BY email, priority, refreshed_at DESC', sql)
        self.assertEqual(params[-1], [OWNER])
        self.assertEqual(params[-2], [OWNER])

    def test_no_projection_tables_produces_an_empty_read_not_a_missing_table_error(self):
        (_, sql, params), _ = self.query(None, None)
        self.assertIn('WHERE FALSE', sql)
        self.assertNotIn('FROM', sql)
        self.assertEqual(params, [])

    def test_empty_coach_scope_does_not_access_the_database(self):
        (_, _, params), cursor = self.query('shared', 'legacy', emails=set())
        cursor.execute.assert_not_called()
        self.assertEqual(params, [])


class DirectoryPerformanceTests(SimpleTestCase):
    def metrics(self, *, available=True, keyed=True, metric='all'):
        cursor = MagicMock()
        cursor.fetchall.return_value = [
            (OWNER, 76 if available else None, 4, 12, 5, 2, 11, 8, 7, 1, 18, 16, 2, available),
        ]
        connection = MagicMock()
        connection.cursor.return_value.__enter__.return_value = cursor
        with patch('coach_api.services.dashboard.current.performance_learner_metrics',
                   side_effect=AssertionError('Reviews must not load hours or attendance') if metric == 'reviews' else None,
                   return_value={OWNER: {'attendanceRate': 76 if available else None, 'otjhAvailable': available,
                                        'onTrack': 12, 'needAttention': 5, 'atRisk': 2, 'unavailable': 0}}), \
             patch.object(views, 'get_learner_db_alias', return_value='default'), \
             patch('learner_api.learner_coach_columns.learner_coach_keyed', return_value=keyed), \
             patch.object(views, 'connections', {'default': connection}):
            result = views.coach_performance_metrics_by_coach({OWNER}, today=date(2026, 12, 6), metric=metric)
        return result[OWNER], cursor.execute.call_args.args if cursor.execute.called else None

    def test_review_and_marking_metrics_do_not_wait_for_hours_or_attendance(self):
        metrics, _ = self.metrics(metric='reviews')
        self.assertEqual(metrics['pendingMarking'], 4)
        self.assertEqual(metrics['progressReviewRate'], 88)
        self.assertEqual(metrics['completedReviews'], 11)
        self.assertFalse(metrics['otjhAvailable'])
        self.assertIsNone(metrics['attendanceRate'])

    def test_hour_and_attendance_responses_do_not_read_or_fabricate_review_metrics(self):
        for metric in ('otjh', 'attendance'):
            with self.subTest(metric=metric):
                metrics, query = self.metrics(metric=metric)
                self.assertIsNone(query)
                self.assertNotIn('pendingMarking', metrics)
                self.assertFalse(metrics['reviewsAvailable'])
                if metric == 'otjh':
                    self.assertEqual(metrics['otjh']['atRisk'], 2)
                    self.assertNotIn('attendanceRate', metrics)
                else:
                    self.assertEqual(metrics['attendanceRate'], 76)
                    self.assertNotIn('otjh', metrics)

    def test_canonical_ownership_uses_coach_id_and_reviews_use_student_id(self):
        metrics, (sql, params) = self.metrics()
        self.assertIn('learner_coach.id=learners.coach_id', sql)
        self.assertNotIn('learners.coach_email', sql)
        self.assertIn('reviews.learner_id = profiles.profile_id', sql)
        self.assertIn('assignments.learner_id = profiles.profile_id', sql)
        self.assertIn('assignments.learner_kind = profiles.learner_type', sql)
        self.assertNotIn('WHERE enrolment_id IS NOT NULL', sql)
        self.assertEqual(params[:2], [[OWNER], [OWNER]])
        self.assertEqual(metrics['attendanceRate'], 76)
        self.assertEqual(metrics['progressReviewRate'], 88)
        self.assertEqual(metrics['monthlyCoaching'], {'required': 18, 'completed': 16, 'overdue': 2})

    def test_reviews_and_marking_are_independent_of_a_missing_projection(self):
        metrics, (sql, _) = self.metrics(available=False)
        self.assertNotIn('selected.payload', sql)
        self.assertNotIn('coach_dashboard_snapshot', sql)
        self.assertTrue(metrics['available'])
        self.assertFalse(metrics['otjhAvailable'])
        self.assertIsNone(metrics['attendanceRate'])
        self.assertEqual(metrics['pendingMarking'], 4)
        self.assertEqual(metrics['completedReviews'], 11)

    def test_legacy_coach_columns_remain_supported(self):
        _, (sql, _) = self.metrics(keyed=False)
        self.assertIn('lower(trim(learners.coach_email))', sql)


class DirectoryResponseTests(SimpleTestCase):
    def request(self, *, access='super-admin', error=None, query=None, extra_rows=()):
        staff = MagicMock()
        staff.annotate.return_value.filter.return_value.values.return_value.order_by.return_value = [
            {'id': 1, 'username': 'Synthetic Coach', 'email': OWNER, 'staff_email_key': OWNER},
        ]
        with ExitStack() as stack:
            stack.enter_context(patch('login.permissions.authenticate_request', return_value=SimpleNamespace(role='staff')))
            stack.enter_context(patch('login.permissions._accesses_of', return_value={access}))
            stack.enter_context(patch.object(views.StaffUser, 'objects', staff))
            roster = stack.enter_context(patch('coach_api.directory_roster.directory_staff_rows', return_value=[
                {'id': 1, 'username': 'Current Placement Name', 'email': OWNER, 'staff_email_key': OWNER},
                *extra_rows,
            ]))
            counts = stack.enter_context(patch.object(views, 'caseload_counts_by_coach', return_value={OWNER: {'active': 4, 'total': 6}}))
            metrics = stack.enter_context(patch.object(views, 'coach_performance_metrics_by_coach', return_value={}, side_effect=error))
            stack.enter_context(patch.object(views.logger, 'exception'))
            response = views.coach_directory(RequestFactory().get('/coach_api/coaches', query or {}))
        return response, roster, metrics, counts

    def test_response_uses_coach_name_without_replacing_staff_account_id(self):
        response, roster, _, _ = self.request()
        self.assertEqual(response.status_code, 200)
        coach = json.loads(response.content)['coaches'][0]
        self.assertEqual((coach['id'], coach['name'], coach['email']), (1, 'Current Placement Name', OWNER))
        roster.assert_called_once()

    def test_metric_failure_is_explicit_without_losing_the_directory_or_leaking_details(self):
        response, _, _, _ = self.request(error=DatabaseError('private connection details'))
        self.assertEqual(response.status_code, 200)
        payload = json.loads(response.content)
        self.assertFalse(payload['performanceAvailable'])
        self.assertEqual(payload['coaches'][0]['activeLearnerCount'], 4)
        self.assertIsNone(payload['coaches'][0]['performance'])
        self.assertNotIn('private connection details', response.content.decode())

    def test_coach_cannot_enumerate_colleagues(self):
        response, roster, metrics, counts = self.request(access='coach')
        self.assertEqual(response.status_code, 403)
        roster.assert_not_called()
        metrics.assert_not_called()
        counts.assert_not_called()

    def test_fast_roster_returns_counts_without_starting_performance_reads(self):
        response, _, metrics, counts = self.request(query={'includePerformance': '0'})
        self.assertEqual(response.status_code, 200)
        payload = json.loads(response.content)
        self.assertEqual(payload['coaches'][0]['activeLearnerCount'], 4)
        self.assertIsNone(payload['coaches'][0]['performance'])
        self.assertFalse(payload['performanceAvailable'])
        metrics.assert_not_called()
        counts.assert_called_once_with({OWNER})

    def test_selected_page_only_reads_the_requested_authorized_coaches(self):
        extra = {'id': 2, 'username': 'Other Coach', 'email': OTHER, 'staff_email_key': OTHER}
        response, _, metrics, counts = self.request(query={'coach': [f' {OWNER.upper()} ', OWNER]}, extra_rows=[extra])
        self.assertEqual(response.status_code, 200)
        self.assertEqual([row['email'] for row in json.loads(response.content)['coaches']], [OWNER])
        metrics.assert_called_once_with({OWNER})
        counts.assert_called_once_with({OWNER})

    def test_unknown_coach_cannot_bypass_the_roster(self):
        for query in ({'coach': OTHER}, {'coach': OTHER, 'includePerformance': '0'}):
            with self.subTest(query=query):
                response, _, metrics, counts = self.request(query=query)
                self.assertEqual(response.status_code, 403)
                metrics.assert_not_called()
                counts.assert_not_called()

    def test_invalid_or_unbounded_selection_does_not_read_data(self):
        for query in ({'coach': [OWNER] * 11}, {'coach': ''}, {'coach': 'x' * 321}, {'includePerformance': 'maybe'},
                      {'performanceSection': 'reviews'}, {'coach': OWNER, 'performanceSection': 'other'},
                      {'coach': OWNER, 'performanceSection': 'reviews', 'includePerformance': '0'}):
            with self.subTest(query=query):
                response, roster, metrics, counts = self.request(query=query)
                self.assertEqual(response.status_code, 400)
                roster.assert_not_called()
                metrics.assert_not_called()
                counts.assert_not_called()

    def test_each_section_is_still_scoped_to_an_authorized_bounded_selection(self):
        for section in ('reviews', 'otjh', 'attendance'):
            with self.subTest(section=section):
                response, _, metrics, _ = self.request(query={'coach': OWNER, 'performanceSection': section})
                self.assertEqual(response.status_code, 200)
                metrics.assert_called_once_with({OWNER}, metric=section)
                response, _, metrics, counts = self.request(query={'coach': OTHER, 'performanceSection': section})
                self.assertEqual(response.status_code, 403)
                metrics.assert_not_called()
                counts.assert_not_called()
