"""Catch-up identity regression with real disposable ledgers and mocked booking IO."""
import json
from contextlib import ExitStack, nullcontext
from datetime import date, time
from inspect import unwrap
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.db import connections
from django.test import RequestFactory, SimpleTestCase
from django.utils import timezone

from curriculum_api.models import LiveSessionAbsence, LiveSessionLearnerAttendance
from learner_api import session_recovery
from learner_api.absence_reports import _kbc_attendance_report_id
from learner_api.attendance_lectures import report_id
from learner_api.tests_attendance_lectures import register_row

from . import views
from .models import CoachCalendarEvent


class CatchupProfileIdentityTests(SimpleTestCase):
    databases = {'default'}

    def setUp(self):
        self.connection = connections['default']
        if self.connection.vendor != 'sqlite' or not self.connection.is_in_memory_db():
            self.skipTest('Requires isolated in-memory SQLite; never provisions application databases.')
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        for model, table in (
            (LiveSessionAbsence, 'catchup_profile_absences_test'),
            (LiveSessionLearnerAttendance, 'catchup_profile_attendance_test'),
        ):
            self.stack.enter_context(patch.object(model._meta, 'db_table', table))
            with self.connection.schema_editor() as editor:
                editor.create_model(model)
            self.stack.callback(self.drop_table, model)
        self.stack.enter_context(patch('learner_api.session_recovery.router.db_for_write', return_value='default'))
        self.source = self.stack.enter_context(patch(
            'learner_api.absence_reports._source_learner', return_value=SimpleNamespace(id=12),
        ))
        self.schedule = self.stack.enter_context(patch(
            'learner_api.attendance_lectures.read_native_occurrences', return_value=[],
        ))
        self.target = self.absence(99, 12, 'missed')
        self.other_session = self.absence(99, 12, 'other-session')
        self.id_collision = self.absence(77, 99, 'missed')
        self.same_source = self.absence(88, 12, 'missed', kind='commercial')

    def drop_table(self, model):
        with self.connection.schema_editor() as editor:
            editor.delete_model(model)

    def absence(self, profile_id, source_id, occurrence, *, kind='apprenticeship'):
        result = LiveSessionAbsence.objects.using('default').create(
            learner_profile_id=profile_id, source_learner_id=source_id, source_kind=kind,
            occurrence_id=occurrence, recovery_status='requested',
        )
        LiveSessionLearnerAttendance.objects.using('default').create(
            learner_profile_id=profile_id, occurrence_id=occurrence,
            live_session_id='synthetic-session', module_catalogue_id='synthetic-module',
            attendance_status='absent', recovery_status='requested', calculated_at=timezone.now(),
        )
        return result

    def assert_only_target_linked(self):
        rows = list(LiveSessionAbsence.objects.using('default').filter(
            recovery_reference='catch-up:99:synthetic',
        ).values_list('pk', flat=True))
        self.assertEqual(rows, [self.target.pk])
        for untouched in (self.other_session, self.id_collision, self.same_source):
            untouched.refresh_from_db(using='default')
            self.assertEqual(untouched.recovery_status, 'requested')
        self.target.refresh_from_db(using='default')
        self.assertEqual(self.target.source_learner_id, 12)
        self.assertEqual(self.target.learner_profile_id, 99)
        self.assertEqual(self.target.recovery_method, 'catch-up')
        self.assertEqual(self.target.recovery_status, 'catchup_booked')
        self.assertEqual(list(LiveSessionLearnerAttendance.objects.using('default').filter(
            recovery_status='catchup_booked',
        ).values_list('learner_profile_id', 'occurrence_id')), [(99, 'missed')])

    def link_profile(self, attendance_id=None):
        return session_recovery.record_linked_catchup_for_profile(
            99, attendance_id or _kbc_attendance_report_id('12:teams:missed'), 'catch-up:99:synthetic',
        )

    def book(self, *, replay=False, learner_id=99, report_owned=True):
        learner = SimpleNamespace(id=99, enrolment_id=12, username='Synthetic learner',
                                  email='learner@example.invalid')
        self.report = SimpleNamespace(
            pk=5, attendance_id=_kbc_attendance_report_id('12:teams:missed'),
            status='pending', recovery_method='', catchup_event_key='',
            session_date=date(2099, 1, 4), save=Mock(),
        )
        record = CoachCalendarEvent(
            pk=1, event_key='catch-up:99:synthetic', event_type='catch-up', learner_profile_id=99,
            owner_email='coach@example.invalid', owner_name='Synthetic coach',
            scheduled_date=date(2099, 1, 5), scheduled_time=time(10), duration_minutes=60,
        )
        event = {'eventKey': record.event_key, 'learnerId': '99'}
        doubles = {
            'fetch_caseload_learner_profiles': [learner], 'fetch_owner_name': 'Synthetic coach',
            'coach_learner_personal_calendar_conflicts': [],
            'reserve_coach_calendar_booking': (record, True),
            'synchronize_reserved_calendar_event': (record, '', True),
            'build_booked_calendar_event': event, 'build_catchup_calendar_event': event,
            'booking_request_matches_record': True,
        }
        self.booking_mocks = {key: self.stack.enter_context(patch.object(views, key, return_value=value))
                              for key, value in doubles.items()}
        self.stack.enter_context(patch.object(views.transaction, 'atomic', side_effect=lambda: nullcontext()))
        calendar = self.stack.enter_context(patch.object(views.CoachCalendarEvent, 'objects'))
        calendar.filter.return_value.first.return_value = record if replay else None
        reports = self.stack.enter_context(patch.object(views.CoachAbsenceReport, 'objects'))
        reports.filter.return_value.first.return_value = self.report if report_owned else None
        reports.select_for_update.return_value.filter.return_value.first.return_value = self.report
        reports.select_for_update.return_value.get.return_value = self.report
        self.reports = reports
        request = RequestFactory().post('/coach_api/coach/timetable/events/book', json.dumps({
            'learnerId': learner_id, 'sessionType': 'catch-up', 'absenceReportId': 5,
            'scheduledDate': '2099-01-05', 'scheduledTime': '10:00', 'durationMinutes': 60,
        }), content_type='application/json', HTTP_IDEMPOTENCY_KEY='synthetic-catchup')
        request.coach_email = 'coach@example.invalid'
        request.coach_id = 'synthetic-coach'
        return unwrap(views.coach_timetable_book_event)(request)

    def test_new_coach_booking_links_profile_when_enrolment_id_differs(self):
        response = self.book()
        self.assertEqual(response.status_code, 201, response.content)
        self.assert_only_target_linked()
        self.assertEqual(self.booking_mocks['reserve_coach_calendar_booking'].call_args.kwargs['learner_id'], 99)
        self.assertEqual(self.report.attendance_id, _kbc_attendance_report_id('12:teams:missed'))
        self.reports.filter.assert_called_once_with(
            pk=5, owner_coach_id='synthetic-coach', learner_profile_id=99,
        )

    def test_existing_booking_replay_links_profile_without_reserving_another_meeting(self):
        response = self.book(replay=True)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertTrue(json.loads(response.content)['operation']['replayed'])
        self.booking_mocks['reserve_coach_calendar_booking'].assert_not_called()
        self.assert_only_target_linked()

    def test_enrolment_id_is_not_accepted_as_the_coach_request_learner_id(self):
        self.assertEqual(self.book(learner_id=12).status_code, 404)
        self.booking_mocks['reserve_coach_calendar_booking'].assert_not_called()
        self.assertFalse(LiveSessionAbsence.objects.using('default').exclude(recovery_reference='').exists())

    def test_unowned_report_is_rejected_before_booking_or_ledger_changes(self):
        self.assertEqual(self.book(report_owned=False).status_code, 409)
        self.booking_mocks['synchronize_reserved_calendar_event'].assert_not_called()
        self.booking_mocks['reserve_coach_calendar_booking'].assert_not_called()
        self.assertFalse(LiveSessionAbsence.objects.using('default').exclude(recovery_reference='').exists())

    def test_profile_link_is_repeatable_and_does_not_change_other_learners(self):
        self.assertEqual(self.link_profile(), 1)
        self.assertEqual(self.link_profile(), 1)
        self.assert_only_target_linked()
        self.source.assert_not_called()
        self.schedule.assert_not_called()

    def test_profile_id_is_never_substituted_into_the_historical_attendance_key(self):
        self.assertEqual(self.link_profile(_kbc_attendance_report_id('99:teams:missed')), 0)
        self.assertFalse(LiveSessionAbsence.objects.using('default').exclude(recovery_reference='').exists())

    def test_profile_link_preserves_verified_present_attendance(self):
        LiveSessionLearnerAttendance.objects.using('default').filter(learner_profile_id=99).update(
            attendance_status='present', attended_seconds=3600, recovery_status='completed',
        )
        self.assertEqual(self.link_profile(), 1)
        attendance = LiveSessionLearnerAttendance.objects.using('default').get(
            learner_profile_id=99, occurrence_id='missed',
        )
        self.assertEqual((attendance.attendance_status, attendance.attended_seconds, attendance.recovery_status),
                         ('present', 3600, 'completed'))

    def test_shared_module_uses_profile_ledger_and_preserves_source_report_id(self):
        LiveSessionAbsence.objects.using('default').filter(learner_profile_id=99).update(source_kind='commercial')
        row = register_row(
            learner_id=12, source='microsoft-teams', session_id='missed:module-copy',
            occurrence_id='missed:module-copy', module_catalogue_id='module-copy',
            attendance_source_occurrence_id='missed', attendance_source_module_id='module-source',
        )
        self.schedule.return_value = [row]
        self.assertEqual(self.link_profile(report_id(row)), 1)
        self.assert_only_target_linked()
        self.source.assert_called_once_with('commercial', 12)
        self.schedule.assert_called_once_with(self.source.return_value)

    def test_missing_source_identity_does_not_guess_that_it_equals_profile_id(self):
        LiveSessionAbsence.objects.using('default').filter(learner_profile_id=99).update(source_learner_id=None)
        self.assertEqual(self.link_profile(), 0)
        self.source.assert_not_called()
        self.assertFalse(LiveSessionAbsence.objects.using('default').exclude(recovery_reference='').exists())

    def test_ambiguous_source_mapping_does_not_scan_multiple_learner_schedules(self):
        self.other_session.source_learner_id = 13
        self.other_session.save(using='default', update_fields=['source_learner_id'])
        self.assertEqual(self.link_profile(_kbc_attendance_report_id('12:teams:missed:module-copy')), 0)
        self.source.assert_not_called()
        self.schedule.assert_not_called()
        self.assertFalse(LiveSessionAbsence.objects.using('default').exclude(recovery_reference='').exists())

    def test_no_ledger_for_legacy_register_is_a_noop(self):
        self.assertEqual(session_recovery.record_linked_catchup_for_profile(1234, 5678, 'catch-up:legacy'), 0)
        self.source.assert_not_called()
        self.schedule.assert_not_called()

