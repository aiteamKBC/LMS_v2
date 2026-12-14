"""Calendar window boundaries, stable numbering and durable moved bookings."""
from datetime import date, time
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

from .calendar_review_window import ReviewWindow, select_headers, moved_review_links, bounded_booking_query
from .models import CoachCalendarEvent
from .review_sources import ReviewIdentityConflict, linked_booking
from . import views

START, END = date(2026, 12, 7), date(2026, 12, 11)


def header(pk, planned, *, profile=1, kind='MCM', completed=None, key=None, source='11', **extra):
    return {'id': pk, 'learner_id': profile, 'aptem_review_id': key or f'R-{pk}',
        'review_type': kind, 'planned_scheduled_date': planned, 'completed_date': completed,
        'fallback_planned': None, 'fallback_completed': None, 'source_learner_id': source, **extra}


def window(rows, **kwargs):
    return select_headers(rows, {1: 11, 2: 22}, start=START, end=END, **kwargs)


class HeaderWindowTests(SimpleTestCase):
    def test_only_window_details_keep_whole_plan_sequence_per_learner_and_family(self):
        result = window([header(1, '2026-01-01'), header(2, '2026-12-08'),
            header(3, '2026-12-08', kind='Progress Review'),
            header(4, '2026-12-09', kind='Gateway Review'),
            header(5, '2027-01-01'), header(6, '2026-12-08', profile=2, source='22')])
        self.assertEqual(result.sequences, {2: 2, 3: 1, 4: 2, 6: 1})
        self.assertEqual(result.contributors, {1, 2})

    def test_planned_date_is_display_authority_even_when_completed_elsewhere(self):
        result = window([header(1, '2026-12-08', completed='2026-12-20'),
                         header(2, '2026-11-30', completed='2026-12-08')])
        self.assertEqual(result.sequences, {1: 2})

    def test_completed_date_is_used_when_planned_date_cannot_be_parsed(self):
        self.assertEqual(window([header(1, 'bad-date', completed='2026-12-08')]).sequences, {1: 1})

    def test_range_is_inclusive_without_loading_neighbouring_days(self):
        result = window([header(day, f'2026-12-{day:02}') for day in (6, 7, 11, 12)])
        self.assertEqual(result.sequences, {7: 2, 11: 3})

    def test_legacy_metadata_dates_use_the_existing_parser_and_numbering(self):
        result = window([header(1, None, fallback_planned='01 January 2026'),
                         header(2, None, fallback_planned='8 Dec 2026 at 10:30'),
                         header(3, 'unparseable')])
        self.assertEqual(result.sequences, {2: 2})

    def test_identity_mismatch_and_duplicates_never_create_or_renumber_events(self):
        result = window([header(1, '2026-01-01', key='same'),
            header(2, '2026-12-08', key='same'), header(3, '2026-02-01', source='999'),
            header(4, '2026-12-09'), header(5, '2026-12-09', profile=99)])
        self.assertEqual(result.sequences, {4: 2})

    def test_booking_moved_in_is_selected_by_exact_key_or_source_id(self):
        result = window([header(1, '2026-01-01'), header(2, '2027-01-01'), header(3, '2027-02-01')],
                        moved_ids={2}, moved_keys={'imported-review:R-1'})
        self.assertEqual(result.sequences, {1: 1, 2: 2})

    def test_empty_week_preserves_source_presence_without_hydrating_history(self):
        result = window([header(1, '2026-01-01')])
        self.assertEqual(result.sequences, {})
        self.assertEqual(result.contributors, {1})


class WindowHydrationTests(SimpleTestCase):
    def profile(self):
        return SimpleNamespace(id=1, enrolment_id=101, learner_type='apprenticeship',
            username='Synthetic learner', email='learner@example.invalid', programme='Programme',
            cohort='Cohort', group_name='Group')

    def test_empty_selection_skips_the_full_review_query(self):
        with patch('coach_api.calendar_review_window.imported_review_window', return_value=ReviewWindow({}, {1})), \
             patch.object(views, 'connections') as connections:
            events, contributors = views.fetch_aptem_review_events([self.profile()], {1: 11},
                owner_email='coach@example.invalid', owner_name='Coach', calendar_window=(START, END))
        connections.__getitem__.assert_not_called()
        self.assertEqual((events, contributors), ([], {1}))

    def test_full_review_read_is_bounded_and_keeps_its_original_sequence(self):
        row = {**header(7, date(2026, 12, 8)), 'review_name': 'Monthly meeting',
            'reviewer_name': 'Coach', 'learner_name': 'Synthetic learner', 'status': 'Planned',
            'review_data': {}, 'extraction_status': 'complete', 'last_error': None, 'has_review_sections': True}
        with patch('coach_api.calendar_review_window.imported_review_window', return_value=ReviewWindow({7: 12}, {1, 2})), \
             patch.object(views, 'connections') as connections:
            cursor = connections[views.get_learner_db_alias()].cursor.return_value.__enter__.return_value
            cursor.description = [(key,) for key in row]
            cursor.fetchall.return_value = [tuple(row.values())]
            events, contributors = views.fetch_aptem_review_events([self.profile()], {1: 11},
                owner_email='coach@example.invalid', owner_name='Coach', calendar_window=(START, END))
            sql, params = cursor.execute.call_args.args
        self.assertIn('AND lr.id=ANY(%s)', sql)
        self.assertEqual(params[-1], [7])
        self.assertEqual(events[0]['sequence'], 12)
        self.assertEqual(events[0]['eventKey'], 'imported-review:R-7')
        self.assertTrue(events[0]['hasReviewForm'])
        self.assertEqual(contributors, {1, 2})

    def test_moved_bookings_include_legacy_and_explicit_reconciliations(self):
        bookings = MagicMock()
        bookings.filter.return_value.values.return_value = [
            {'id': 1, 'event_key': 'imported-review:R-4', 'idempotency_key': ''},
            {'id': 2, 'event_key': 'legacy', 'idempotency_key': 'learner-book:mcm:apprenticeship:101:2026-01:5'},
            {'id': 3, 'event_key': 'native-reconciled', 'idempotency_key': ''}]
        overlays = MagicMock()
        overlays.filter.return_value.values_list.return_value = [6]
        links = MagicMock()
        links.return_value.values_list.return_value = [7]
        with patch('coach_api.models.CoachCalendarEvent.objects', bookings), \
             patch('coach_api.models.ImportedReviewInstance.objects', overlays), \
             patch('coach_api.reconciliation_links.active_links', links):
            ids, keys = moved_review_links([self.profile()], start=START, end=END)
        self.assertEqual(ids, {5, 6, 7})
        self.assertIn('imported-review:R-4', keys)
        bookings.filter.assert_called_once_with(learner_profile_id__in={1, 101}, scheduled_date__range=(START, END))
        links.assert_called_once_with(calendar_event_id__in=[1, 2, 3])

    def test_legacy_booking_lookup_is_limited_to_selected_reviews_without_pinning_the_month(self):
        from .local_mcm_bookings import legacy_mcm_calendar_records
        manager = MagicMock()
        query = manager.filter.return_value
        query.filter.return_value = query
        query.annotate.return_value = query
        query.__iter__.return_value = iter([])
        with patch('coach_api.local_mcm_bookings.CoachCalendarEvent.objects', manager), \
             patch('coach_api.local_mcm_bookings._review_rows') as read:
            result = legacy_mcm_calendar_records(None, ['imported-review:R-7'],
                owner_emails={'coach@example.invalid'}, review_ids=[7])
        query.filter.assert_any_call(idempotency_key__regex=r'^learner-book:mcm:[^:]+:[0-9]+:[^:]*:(7)$')
        self.assertEqual(result, {})
        read.assert_not_called()

    def test_candidate_query_preserves_conflict_and_reconciliation_checks(self):
        event = {'eventKey': 'imported-review:R-7', 'learnerId': '1', 'enrolmentId': '101',
                 'reviewId': '7', 'source': 'mcr', 'learnerType': 'apprenticeship'}
        with patch('coach_api.models.CoachCalendarEvent.objects') as manager:
            bounded_booking_query([event], [SimpleNamespace(event_key='overlay-key')],
                                  [SimpleNamespace(calendar_event_id=55)])
        condition = manager.filter.call_args.args[0]
        self.assertIn(('event_key__in', {'imported-review:R-7', 'overlay-key'}), condition.children)
        self.assertIn(('pk__in', [55]), condition.children)
        wrong = CoachCalendarEvent(event_key=event['eventKey'], learner_profile_id=999,
                                   event_type='mcr', target_date=START)
        with self.assertRaises(ReviewIdentityConflict):
            linked_booking(event, [wrong], reconciliations=[])

    def test_booking_moved_out_keeps_identity_and_is_not_a_window_event(self):
        event = {'eventKey': 'imported-review:R-7', 'learnerId': '1', 'enrolmentId': '101',
            'reviewId': '7', 'source': 'mcr', 'learnerType': 'apprenticeship', 'reviewSource': 'aptem',
            'targetDate': START.isoformat(), 'sourcePlannedDate': START.isoformat(), 'status': 'not-scheduled'}
        record = CoachCalendarEvent(event_key='legacy', learner_profile_id=1, event_type='mcr',
            idempotency_key='learner-book:mcm:apprenticeship:101:2026-01:7', target_date=START,
            scheduled_date=date(2026, 12, 20), scheduled_time=time(10), owner_email='coach@example.invalid',
            status='scheduled', sync_state='synced', graph_event_id='synthetic', meeting_link='https://example.invalid/meeting')
        match = linked_booking(event, [record], reconciliations=[])
        updated = views.overlay_calendar_record(event, match)
        self.assertEqual(updated['calendarEventKey'], 'legacy')
        self.assertEqual(updated['scheduledDate'], '2026-12-20')
        self.assertFalse(START.isoformat() <= updated['date'] <= END.isoformat())
