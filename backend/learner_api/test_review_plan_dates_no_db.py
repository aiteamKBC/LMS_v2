"""Personal review dates agree across plan, learner and coach projections."""
from datetime import date
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase

from coach_api import views as coach
from learner_api.calendar import _curriculum_cycle_events, _generated_cycle_events
from learner_api.learning_plan import _meetings


class ReviewPlanDatesTests(SimpleTestCase):
    def setUp(self):
        self.source = SimpleNamespace(
            pk=101, id=101, learner_type='commercial', aptem_id=None,
            programme='Synthetic programme', programme_id='PROG-DATES', programme_status='Active',
            start_date='2025-05-01', end_date='2027-06-01',
            learner_start_date='2026-10-01', learner_end_date='2028-10-30',
            email='learner@example.invalid',
        )
        self.profile = SimpleNamespace(
            pk=248, id=248, enrolment_id=101, learner_type='commercial', aptem_id=None,
            programme='Synthetic programme', programme_id='PROG-DATES', programme_status='Active',
            start_date=date(2025, 5, 1), end_date=date(2027, 6, 1),
            username='Synthetic learner', email='learner@example.invalid',
            cohort='', group_name='', coach_name='Coach', coach_email='coach@example.invalid',
            _caseload_source=self.source,
        )
        self.template = {
            'id': 'REV-DATES', 'name': 'Monthly Coaching Meeting', 'enabled': True,
            'review_type_id': 'TYPE-MCM', 'recurrence_interval': 1, 'recurrence_unit': 'months',
            'counts_towards_otjh': True, 'expected_otjh': 1,
        }
        self.mock('learner_api.learning_plan.placement_ids', return_value={'programme_id': 'PROG-DATES'})
        self.mock('coach_api.views.resolve_curriculum_programme_id', return_value='PROG-DATES')
        self.mock('coach_api.views.resolve_effective_aptem_ids', return_value=({}, set()))
        self.mock('curriculum_api.review_management.application.otjh_queries.otjh_template_rows', return_value=[self.template])
        self.mock('curriculum_api.review_management.application.learner_occurrences.list_enabled_review_templates', return_value=[self.template])
        self.mock('curriculum_api.review_management.application.learner_occurrences.review_type_index', return_value={
            'TYPE-MCM': {'id': 'TYPE-MCM', 'code': 'mcm', 'name': 'Monthly Coaching Meeting', 'is_system': True},
        })
        self.mock('curriculum_api.review_management.application.learner_occurrences._fetch_learner_scoped_overrides', return_value={})
        self.mock('curriculum_api.review_management.application.learner_occurrences._fetch_learner_scoped_overrides_for_reviews', return_value={})
        self.mock('curriculum_api.review_management.application.learner_occurrences.list_active_learner_review_additions', return_value=[])

    def mock(self, target, **kwargs):
        return self.enterContext(patch(target, **kwargs))

    def coach_events(self, **filters):
        source_maps = ({248: self.source}, {}) if self.source.learner_type == 'commercial' else ({}, {248: self.source})
        return coach.resolve_coach_review_events(
            'coach@example.invalid', 'Coach', [self.profile],
            source_schedule_rows=source_maps, **filters,
        )['events']

    def test_ticket_dates_match_all_three_readers_for_both_learner_types(self):
        for kind in ('commercial', 'apprenticeship'):
            with self.subTest(kind=kind):
                self.source.learner_type = self.profile.learner_type = kind
                plan, reason = _meetings(self.source)
                learner = _generated_cycle_events(self.source, self.profile, set())
                coached = self.coach_events()
                self.assertEqual(reason, '')
                self.assertEqual(plan[0]['occurrences'], 24)
                self.assertEqual(plan[0]['hours'], 24)
                self.assertEqual((plan[0]['startDate'], plan[0]['endDate']), ('2026-11-01', '2028-10-01'))
                self.assertEqual(len(learner), 24)
                self.assertEqual([row['date'] for row in learner], [row['date'] for row in coached])
                self.assertEqual([row['eventKey'] for row in learner], [row['eventKey'] for row in coached])

    def test_personal_end_can_shorten_the_programme_window(self):
        self.source.learner_end_date = '2027-02-15'
        plan, _ = _meetings(self.source)
        self.assertEqual(plan[0]['occurrences'], 4)
        self.assertEqual(plan[0]['endDate'], '2027-02-01')
        self.assertEqual(len(_generated_cycle_events(self.source, self.profile, set())), 4)
        self.assertEqual(len(self.coach_events()), 4)

    def test_explicit_calendar_filters_do_not_extend_the_learner_window(self):
        self.assertEqual(len(self.coach_events(start_date=date(2024, 1, 1), end_date=date(2030, 1, 1))), 24)
        self.assertEqual(self.coach_events(start_date=date(2029, 1, 1), end_date=date(2029, 2, 1)), [])
        self.assertEqual(_generated_cycle_events(self.source, self.profile, set(), month='2028-11'), [])
        rows = _generated_cycle_events(self.source, self.profile, set(), month='2028-10')
        self.assertEqual([row['date'] for row in rows], ['2028-10-01'])

    def test_missing_or_invalid_personal_start_never_uses_the_cohort_start(self):
        for value in (None, '', 'not-a-date'):
            with self.subTest(value=value):
                self.source.learner_start_date = value
                self.assertEqual(_meetings(self.source), ([], 'no-dates'))
                self.assertEqual(_generated_cycle_events(self.source, self.profile, set()), [])
                self.assertEqual(self.coach_events(), [])

    def test_invalid_or_reversed_personal_end_produces_no_occurrences(self):
        for value in ('not-a-date', '2026-09-30'):
            with self.subTest(value=value):
                self.source.learner_end_date = value
                self.assertEqual(_meetings(self.source), ([], 'no-dates'))
                self.assertEqual(_generated_cycle_events(self.source, self.profile, set()), [])
                self.assertEqual(self.coach_events(), [])

    def test_absent_personal_end_retains_the_existing_end_fallback(self):
        for value in (None, ''):
            with self.subTest(value=value):
                self.source.learner_end_date = value
                self.assertEqual(_meetings(self.source)[0][0]['occurrences'], 8)
                self.assertEqual(len(_generated_cycle_events(self.source, self.profile, set())), 8)
                self.assertEqual(len(self.coach_events()), 8)

    def test_template_occurrence_limit_is_still_authoritative(self):
        self.template['occurrence_count'] = 6
        self.assertEqual(_meetings(self.source)[0][0]['occurrences'], 6)
        self.assertEqual(len(_generated_cycle_events(self.source, self.profile, set())), 6)
        self.assertEqual(len(self.coach_events()), 6)

    def test_general_schedule_window_keeps_its_existing_default(self):
        self.assertEqual(coach.resolve_schedule_window(248, {248: self.source}, {}, self.profile),
                         (date(2025, 5, 1), date(2027, 6, 1)))

    def test_extending_projection_keeps_saved_booking_dates_status_and_identity(self):
        for status in ('scheduled', 'completed'):
            with self.subTest(status=status):
                self.source.learner_end_date = ''
                first = _generated_cycle_events(self.source, self.profile, set())[0]
                record = SimpleNamespace(
                    event_key=first['eventKey'], learner_profile_id=248,
                    review_template_id='REV-DATES', occurrence_number=1, status=status,
                )
                saved = {
                    'eventKey': record.event_key, 'id': 'saved-booking', 'status': status,
                    'date': '2026-11-12', 'scheduledDate': '2026-11-12',
                    'meetingLink': 'https://example.invalid/existing-meeting',
                }
                self.source.learner_end_date = '2028-10-30'
                with patch('learner_api.calendar._serialize_event', return_value=saved.copy()):
                    events = _curriculum_cycle_events(self.source, self.profile, [record])
                self.assertEqual(len(events), 24)
                matching = [row for row in events if row['eventKey'] == record.event_key]
                self.assertEqual(len(matching), 1)
                for key, value in saved.items():
                    self.assertEqual(matching[0][key], value)

    def test_one_learner_end_change_does_not_change_another_projection(self):
        other = SimpleNamespace(**{**vars(self.source), 'id': 102, 'pk': 102, 'learner_end_date': '2027-02-15'})
        self.assertEqual(_meetings(other)[0][0]['occurrences'], 4)
        self.assertEqual(_meetings(self.source)[0][0]['occurrences'], 24)
