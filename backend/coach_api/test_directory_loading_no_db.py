"""Directory batches preserve domain results without hydrating unrelated data."""
from copy import deepcopy
from datetime import date, datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from django.db import DatabaseError

from coach_api import review_sources, views
from coach_api.services.dashboard import current
from learner_api import canonical_learning as canonical


class DirectoryBatchTests(SimpleTestCase):
    def test_failed_optional_employer_batch_retains_source_contact_fallback(self):
        from coach_api.test_review_source_selection_no_db import learner
        profiles = [learner(1), learner(2)]
        events = [{'learnerId': str(row.id), 'eventKey': f'imported-review:{row.id}',
                   'source': 'progress-review', 'reviewSource': 'aptem'} for row in profiles]
        sources = {row.id: SimpleNamespace(employer_id=7, manager_email='manager@example.test') for row in profiles}
        with patch.object(views, 'resolve_effective_aptem_ids', return_value=({1: 101, 2: 102}, set())), \
             patch.object(views, 'fetch_aptem_review_events', return_value=(events, {1, 2})), \
             patch.object(views.Employer.objects, 'filter', side_effect=DatabaseError('unavailable')) as employers, \
             patch.object(views.logger, 'warning') as warning:
            result = views.resolve_coach_review_events('coach@example.test', 'Coach', profiles,
                source_schedule_rows=(sources, {}))
        employers.assert_called_once_with(pk__in={7})
        warning.assert_called_once()
        self.assertEqual([event['employerEmail'] for event in result['events']], ['manager@example.test'] * 2)

    def test_booking_candidates_preserve_wrong_owner_key_conflicts_and_duplicates(self):
        event = {'learnerId': '12', 'enrolmentId': '77', 'learnerType': 'apprenticeship',
                 'eventKey': 'imported-review:1', 'reviewId': '1', 'source': 'mcr'}
        def booking(pk, learner, key):
            return SimpleNamespace(pk=pk, learner_id=learner, event_key=key, event_type='mcr',
                review_instance_id='', review_template_id='', idempotency_key='')
        unrelated = [booking(i, 200 + i, f'other:{i}') for i in range(100)]
        query = MagicMock()
        query.filter.return_value.annotate.return_value.only.return_value = []
        links = MagicMock()
        links.select_related.return_value = []
        with patch('coach_api.models.ImportedReviewInstance.objects.filter', return_value=query), \
             patch('coach_api.reconciliation_links.active_links', return_value=links), \
             patch.object(review_sources, 'linked_booking', wraps=review_sources.linked_booking) as match:
            good = booking(101, 12, event['eventKey'])
            actual, _ = review_sources.load_imported_links([event], records=[*unrelated, good], compact=True)
            self.assertIs(actual[event['eventKey']], good)
            self.assertEqual(match.call_args.args[1], [good])
            for conflict in (booking(102, 999, event['eventKey']), booking(103, 12, event['eventKey'])):
                with self.assertRaises(review_sources.ReviewIdentityConflict):
                    review_sources.load_imported_links([event], records=[*unrelated, good, conflict], compact=True)

    def test_inactive_profiles_are_not_hydrated_and_empty_coaches_stay_visible(self):
        active = SimpleNamespace(id=12, owner_key='a@example.test', programme_status='Active')
        inactive = SimpleNamespace(id=13, owner_key='a@example.test', programme_status='Withdrawn')
        owners = {'a@example.test', 'b@example.test'}
        with patch.object(current, 'load_profiles', return_value=[active, inactive]), \
             patch.object(current, 'learner_metrics', return_value=[{
                 'enrollmentStatus': 'active', 'otjhRagStatus': 'on-track',
                 'attendanceRateAvailable': True, 'attendanceRate': 80}]) as metrics:
            result = current.performance_learner_metrics(owners, today=date(2026, 12, 7))
        metrics.assert_called_once_with([active], today=date(2026, 12, 7), compact=True)
        self.assertEqual(result['a@example.test']['onTrack'], 1)
        self.assertEqual(result['a@example.test']['attendanceRate'], 80)
        self.assertEqual(result['b@example.test']['onTrack'], 0)
        self.assertIsNone(result['b@example.test']['attendanceRate'])

    def test_contact_batch_preserves_missing_and_invalid_employer_fallbacks(self):
        employers = {'7': SimpleNamespace(full_name='Employer', email='employer@example.test')}
        with patch.object(views.Employer.objects, 'filter', side_effect=AssertionError('Per-learner query')):
            for raw in (7, '7'):
                self.assertEqual(views.learner_employer_attendee(SimpleNamespace(),
                    {'employer_id': raw}, employers=employers)['email'], 'employer@example.test')
            for raw in ('invalid', 99, None):
                self.assertEqual(views.learner_employer_attendee(SimpleNamespace(),
                    {'employer_id': raw, 'manager_email': 'manager@example.test'}, employers=employers)['email'],
                    'manager@example.test')

    def test_review_types_are_reused_inside_request_but_reloaded_next_request(self):
        from curriculum_api.review_management.application import learner_occurrences as occurrences
        with patch.object(occurrences, 'review_type_index', return_value={'t': {'code': 'mcm'}}) as types, \
             patch.object(occurrences, 'list_enabled_review_templates', return_value=[{'id': 'r', 'review_type_id': 't'}]):
            cache = occurrences.ReviewTemplateCache()
            for _ in range(40):
                self.assertEqual(occurrences.programme_review_template_identifiers('p', template_cache=cache), [('r', 'mcm')])
            types.assert_called_once()
            occurrences.programme_review_template_identifiers('p', template_cache=occurrences.ReviewTemplateCache())
            self.assertEqual(types.call_count, 2)

    def test_calendar_uses_prefetched_false_form_verdict_without_lazy_body_reads(self):
        class Overlay(SimpleNamespace):
            @property
            def template_snapshot(self):
                raise AssertionError('Calendar must not read form bodies')
        event = {'eventKey': 'imported-review:1', 'sourceStatus': 'completed', 'sourceCompletedDate': '2026-12-01',
                 'ownerEmail': 'coach@example.test', 'source': 'mcr'}
        for has_form, history, status in ((False, False, 'not-scheduled'), (True, True, 'awaiting-signature')):
            overlay = Overlay(source_review_id=1, _has_lms_form=has_form,
                _has_lms_completion_history=history, status=status, completed_at=None,
                event_key='imported-review:1', owner_email='coach@example.test')
            with patch('coach_api.migrated_reviews.has_completed_lms_form', side_effect=AssertionError('Lazy form read')):
                actual = review_sources.apply_imported_state(event, overlay=overlay)
            self.assertEqual(actual['migratedForm'], has_form)
            self.assertEqual(actual['status'], status if history else 'completed')


class DirectoryHourFactsTests(SimpleTestCase):
    def test_slim_ledger_keeps_retake_hours_free_course_boundary_and_locked_attendance(self):
        from learner_api import current_learning
        from learner_api.catalogue_fact_encoding import PROGRESS_FIELDS
        from learner_api.attendance_otjh import projection
        at = datetime(2026, 11, 1, tzinfo=timezone.utc)
        records = [
            {'id': 1, 'learner_id': 12, 'kind': 'component', 'component_ref': 'c', 'accepted': True,
             'actual_seconds': 60, 'submitted_at': at, 'source_payload': {}, 'reporting_month': '2026-11'},
            {'id': 2, 'learner_id': 12, 'kind': 'component', 'component_ref': 'c', 'accepted': True,
             'actual_seconds': 120, 'submitted_at': at, 'source_payload': {'retakeTimeChoice': 'add'},
             'reporting_month': '2026-11'},
            {'id': 3, 'learner_id': 12, 'kind': 'attendance', 'accepted': True, 'actual_seconds': 300,
             'reporting_month': '2026-10', 'source_payload': {}},
            {'id': 4, 'learner_id': 12, 'kind': 'component', 'free_course_ref': 'free', 'accepted': True,
             'actual_seconds': 3600, 'source_payload': {}},
        ]
        original = deepcopy(records)
        facts = {'protected': {'2026-10': {}}, 'lectures': [{'records': [records[2]], 'occurrence_id': 'o'}]}
        fields = PROGRESS_FIELDS + ('free_course_ref', 'free_component_ref')
        encoded = [{'payload': [row.get(field) for field in fields]} for row in records]
        with patch.object(canonical, 'query', return_value=encoded) as query, \
             patch('learner_api.journal_sources.enabled', return_value=False):
            slim = canonical._entry_facts_bulk([{'id': 12}], hours_only=True)
        sql, params = query.call_args.args
        self.assertNotIn('progress.*', sql)
        self.assertNotIn('progress_ksbs', sql)
        self.assertEqual(params, [[12]])
        totals = []
        for rows in (records, slim):
            projected = current_learning.project_current(rows, {})
            final = projection(canonical.progress_records_with_completion(rows, projected), facts)
            totals.append(canonical.metrics_from_records(final, {})['otjh']['actual'])
        self.assertEqual(totals, [round(480 / 3600, 4)] * 2)
        self.assertEqual(records, original)
