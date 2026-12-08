"""Current Coach source composition, identity and read-only regressions."""
from contextlib import ExitStack
from datetime import date, datetime, timezone
from inspect import unwrap
import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.db.backends.postgresql.base import DatabaseWrapper
from django.test import RequestFactory, SimpleTestCase

from coach_api import models, views
from coach_api.domain_identity import CoachOwned
from coach_api.dashboard_view import coach_dashboard_section
from coach_api.services.dashboard import current, sections
from coach_api.services.dashboard.context import CoachDashboardContext
from coach_api.selectors.dashboard.marking import dashboard_marking_projection

OWNER = 'coach@example.invalid'
OTHER = 'other@example.invalid'


class CurrentSourceTests(SimpleTestCase):
    def test_each_section_ignores_whole_dashboard_storage(self):
        for section in ('summary', 'learners', 'risk', 'meetings'):
            with self.subTest(section=section), patch.object(current, 'build_current', return_value={
                'readModel': {'source': 'current-tables'}, 'learners': [], 'meetings': {'events': []},
            }) as build, patch.object(models.CoachDashboardSnapshot, 'objects') as old:
                result = sections.load_section(OWNER, section)
                build.assert_called_once_with(OWNER, section=section)
                old.filter.assert_not_called()
                self.assertEqual(result['readModel']['source'], 'current-tables')

    def test_old_response_cache_cannot_hide_current_data_or_schedule_refresh(self):
        request = RequestFactory().get('/coach/dashboard/summary')
        request.coach_email = OWNER
        live = {'readModel': {'source': 'current-tables'}, 'learners': [], 'meetings': {'events': []}}
        with patch('coach_api.dashboard_cache.get_cached_dashboard_section', return_value={
                'learners': [{'id': 'wrong-owner'}], 'readModel': {'version': 23}}), \
             patch('coach_api.dashboard_cache.cache_dashboard_section'), \
             patch('coach_api.dashboard_view.load_section', return_value=live) as load, \
             patch('coach_api.dashboard_view.CoachDashboardService.refresh') as write, \
             patch('coach_api.dashboard_view.schedule_coach_dashboard_refresh') as schedule:
            response = unwrap(coach_dashboard_section)(request, 'summary')
        self.assertEqual(response.status_code, 200)
        self.assertNotIn('wrong-owner', response.content.decode())
        load.assert_called_once_with(OWNER, 'summary')
        write.assert_not_called()
        schedule.assert_not_called()

    def test_current_read_failure_is_visible_and_does_not_fall_back_to_snapshot(self):
        request = RequestFactory().get('/coach/dashboard/risk')
        request.coach_email = OWNER
        with patch('coach_api.dashboard_cache.get_cached_dashboard_section', return_value=None), \
             patch('coach_api.dashboard_view.load_section', side_effect=RuntimeError('private secret')), \
             patch('coach_api.dashboard_view.logging.getLogger'):
            response = unwrap(coach_dashboard_section)(request, 'risk')
        self.assertEqual(response.status_code, 503)
        self.assertNotIn('secret', response.content.decode())

    def test_marking_uses_canonical_ids_and_names_and_excludes_extra_activities(self):
        context = CoachDashboardContext(OWNER, date(2026, 12, 6))
        context.rows = [SimpleNamespace(id=37, enrolment_id=None, learner_type='commercial',
            full_name='Synthetic Learner', programme='Programme', group_name='Group')]
        cursor = MagicMock()
        cursor.fetchall.return_value = [(37, 2, None, None), (99, 100, None, None)]
        connection = MagicMock()
        connection.cursor.return_value.__enter__.return_value = cursor
        with patch('coach_api.selectors.dashboard.marking.connections', {'enrolment': connection}):
            result = dashboard_marking_projection(context)
        sql, params = cursor.execute.call_args.args
        self.assertNotIn('learner_name', sql)
        self.assertIn("activity_type <> 'extra_activity'", sql)
        self.assertEqual(params, [37, 'commercial'])
        self.assertEqual(result['summary']['pendingItems'], 2)
        self.assertEqual(result['items'][0]['learnerId'], '37')
        self.assertEqual(result['items'][0]['learner'], 'Synthetic Learner')

    def test_saved_attendance_matches_current_learner_rule_in_one_batch(self):
        from learner_api.dashboard_overview import attendance_to_date
        source = SimpleNamespace(id=77, pk=77, aptem_id='700')
        profile = SimpleNamespace(id=12, pk=12, enrolment_id=77, _caseload_source=source,
            full_name='Synthetic Learner', email='learner@example.invalid')
        historical = {'learner_id': 77, 'catchup_completed': False, 'updated_at': None, 'session_id': 'legacy', 'session_date': date(2026, 11, 1),
                      'attendance_status': 'absent', 'minutes_late': 0, 'module_title': 'Module', 'source': 'kbc-attendance'}
        live = {'learner_id': 77, 'catchup_completed': False, 'updated_at': None, 'session_id': 'current', 'session_date': date(2026, 11, 2),
                'attendance_status': 'present', 'minutes_late': 0, 'module_title': 'Module', 'module_catalogue_id': 'module-1',
                'source': 'microsoft-teams'}
        cursor = MagicMock()
        cursor.fetchall.return_value = [(12, 'module-1')]
        connection = MagicMock()
        connection.cursor.return_value.__enter__.return_value = cursor
        with patch('learner_api.attendance.fetch_kbc_attendance_rows_bulk', return_value=[historical]) as history, \
             patch('coach_api.bulk_register.register_rows', return_value={'12': [live]}) as register, \
             patch('django.db.connections', {'enrolment': connection}), \
             patch('coach_api.services.dashboard.current.timezone.now', return_value=datetime(2026, 12, 6, tzinfo=timezone.utc)):
            result = current.current_attendance([profile])
        self.assertEqual(result['12']['attendance'], 50)
        self.assertEqual(result['12']['sessions'], 2)
        self.assertEqual(result['12']['absent'], 1)
        history.assert_called_once()
        register.assert_called_once_with([profile])
        self.assertEqual(cursor.execute.call_args.args[1], [[12]])

    def test_directory_keeps_owner_buckets_and_unknown_metrics_distinct(self):
        profiles = [SimpleNamespace(owner_key=OWNER, programme_status='Active'),
                    SimpleNamespace(owner_key=OTHER, programme_status='Active')]
        facts = [{'enrollmentStatus': 'active', 'otjhRagStatus': 'at-risk',
                  'attendanceRateAvailable': True, 'attendanceRate': 0},
                 {'enrollmentStatus': 'active', 'otjhRagStatus': 'unavailable'}]
        with patch.object(current, 'load_profiles', return_value=profiles) as load, \
             patch.object(current, 'learner_metrics', return_value=facts):
            result = current.performance_learner_metrics({OWNER, OTHER}, today=date(2026, 12, 6))
        load.assert_called_once_with({OWNER, OTHER}, plans=False)
        self.assertEqual(result[OWNER]['atRisk'], 1)
        self.assertEqual(result[OWNER]['attendanceRate'], 0)
        self.assertIsNone(result[OTHER]['attendanceRate'])
        self.assertFalse(result[OTHER]['otjhAvailable'])
        self.assertEqual(result[OTHER]['unavailable'], 1)
        self.assertEqual(result[OWNER]['unavailable'], 0)

    def test_meetings_section_does_not_read_progress_marking_or_hours(self):
        with patch.object(current, 'load_profiles', return_value=[]), \
             patch.object(current, 'load_meetings', return_value={'events': []}) as meetings, \
             patch.object(current, 'learner_metrics') as metrics, \
             patch('coach_api.selectors.dashboard.marking.dashboard_marking_projection') as marking, \
             patch.object(views, 'coach_staff_display_name', return_value='Coach'):
            result = current.build_current(OWNER, section='meetings', today=date(2026, 12, 6))
        metrics.assert_not_called()
        marking.assert_not_called()
        meetings.assert_called_once()
        self.assertEqual(result['meetings'], {'events': []})

    def test_directory_sections_keep_the_same_rules_without_loading_the_other_section(self):
        profiles = [SimpleNamespace(id=12, owner_key=OWNER, programme_status='Active'),
                    SimpleNamespace(id=13, owner_key=OTHER, programme_status='Active')]
        def hours(payload, rows, **kwargs):
            for learner in payload['learners']:
                learner['otjhRagStatus'] = 'at-risk' if learner['id'] == '12' else 'on-track'
        for section in ('otjh', 'attendance'):
            with self.subTest(section=section), \
                 patch.object(current, 'load_profiles', return_value=profiles), \
                 patch('coach_api.services.dashboard.chart_cache.otjh_totals', return_value={}), \
                 patch.object(current, 'refresh_otjh_rows', side_effect=hours) as otjh, \
                 patch.object(current, 'current_attendance', return_value={'12': {'attendance': 0, 'hasAttendance': True}}) as attendance:
                result = current.performance_learner_metrics({OWNER, OTHER}, today=date(2026, 12, 7), metric=section)
            if section == 'otjh':
                attendance.assert_not_called()
                otjh.assert_called_once()
                self.assertEqual(result[OWNER]['atRisk'], 1)
                self.assertEqual(result[OTHER]['onTrack'], 1)
            else:
                otjh.assert_not_called()
                attendance.assert_called_once()
                self.assertEqual(result[OWNER]['attendanceRate'], 0)
                self.assertIsNone(result[OTHER]['attendanceRate'])


class CanonicalCoachIdentityTests(SimpleTestCase):
    def compile(self, model, *fields):
        connection = DatabaseWrapper({'NAME': 'compile-only', 'ENGINE': 'django.db.backends.postgresql'})
        query = model.objects.filter(owner_email__iexact=OWNER).values(*fields)
        return query.query.get_compiler(connection=connection).as_sql()

    def test_all_normalized_coach_models_resolve_owner_through_fk(self):
        for model in (models.ReviewBookingReschedule, models.ImportedReviewInstance,
                      models.ImportedMeetingOwnership, models.CoachAbsenceReport,
                      models.CoachManualAttendance, models.CoachAttendanceSourceAdjustment,
                      models.CoachCalendarColorPreference):
            with self.subTest(model=model.__name__):
                sql, params = self.compile(model, 'id', 'owner_email')
                self.assertIn('"coach_id"', sql)
                self.assertIn('curriculum"."coaches', sql)
                self.assertNotIn(f'{model._meta.db_table}"."owner_email"', sql)
                self.assertIn(OWNER, params)
                self.assertNotIn(OWNER, sql)

    def test_absence_legacy_enrolment_id_is_derived_from_canonical_profile(self):
        sql, _ = self.compile(models.CoachAbsenceReport, 'enrolment_id', 'learner_email')
        self.assertIn('domain_identity."enrolment_id"', sql)
        self.assertIn(f'domain_identity.id="{models.CoachAbsenceReport._meta.db_table}"."learner_id"', sql)
        physical = {field.column for field in models.CoachAbsenceReport._meta.concrete_fields}
        self.assertNotIn('learner_email', physical)
        self.assertIn('learner_id', physical)

    def test_new_identity_conflicts_fail_before_a_write(self):
        record = models.ImportedReviewInstance(owner_coach_id='coach-a', owner_email=OTHER,
                                              learner_profile_id=12)
        with patch('coach_api.domain_identity.coach_id_for', return_value='coach-b'), \
             patch('django.db.models.Model.save') as save:
            with self.assertRaisesRegex(ValueError, 'Conflicting'):
                record.save(using='default')
        save.assert_not_called()

    def test_existing_review_partial_save_preserves_canonical_owner_and_signatures(self):
        record = models.ImportedReviewInstance(owner_coach_id='coach-a', learner_profile_id=12,
            answers={'signature': 'retained'}, status='completed')
        record._state.adding = False
        with patch('coach_api.domain_identity.coach_id_for') as resolve, \
             patch('django.db.models.Model.save') as save:
            record.save(update_fields=['meeting_intelligence'], using='default')
        resolve.assert_not_called()
        self.assertEqual(save.call_args.kwargs['update_fields'], {'meeting_intelligence'})
        self.assertEqual(record.answers, {'signature': 'retained'})
        self.assertEqual(record.owner_coach_id, 'coach-a')

    def test_existing_owner_handover_updates_fk_without_changing_answers(self):
        record = models.ImportedReviewInstance(owner_coach_id='coach-a', learner_profile_id=12,
            answers={'signature': 'retained'}, status='awaiting-signature')
        record._state.adding = False
        record._identity_owner_email = OWNER
        record.owner_email = OTHER
        with patch('coach_api.domain_identity.coach_id_for', return_value='coach-b'), \
             patch('django.db.models.Model.save') as save:
            record.save(update_fields=['owner_email', 'updated_at'], using='default')
        self.assertEqual(record.owner_email, OTHER)
        self.assertEqual(record.owner_coach_id, 'coach-b')
        self.assertEqual(record.answers, {'signature': 'retained'})
        self.assertEqual(save.call_args.kwargs['update_fields'], {'owner_coach', 'updated_at'})

    def test_enrolment_alias_resolves_profile_and_rejects_collision(self):
        candidates = MagicMock()
        candidates.filter.return_value.values_list.return_value.__getitem__.return_value = [12]
        with patch('learner_api.models.LearnerProfile.objects.using', return_value=candidates):
            record = models.CoachAbsenceReport(owner_coach_id='coach-a', enrolment_id=77)
            record.prepare_identity('default')
            self.assertEqual(record.learner_profile_id, 12)
            other = models.CoachAbsenceReport(owner_coach_id='coach-a', learner_profile_id=77, enrolment_id=77)
            with self.assertRaisesRegex(ValueError, 'learner identity'):
                other.prepare_identity('default')


class BulkLedgerTests(SimpleTestCase):
    def test_bulk_ledger_matches_single_projection_without_reading_per_owner(self):
        from learner_api import canonical_learning as canonical
        owners = [{'id': 12, 'enrolment_id': 77}, {'id': 77, 'enrolment_id': 300}]
        facts = [{'id': 1, 'learner_id': 12, 'actual_seconds': 3600, 'accepted': True},
                 {'id': 2, 'learner_id': 77, 'actual_seconds': 7200, 'accepted': True}]
        with patch.object(canonical, '_entry_facts_bulk', return_value=facts) as read, \
             patch.object(canonical, 'current_records_bulk', return_value={77: [], 300: []}) as current_read, \
             patch('learner_api.journal_sources.enabled', return_value=False), \
             patch('learner_api.attendance_otjh.read_bulk', return_value={12: [], 77: []}) as attendance, \
             patch('learner_api.attendance_otjh.projection', side_effect=lambda rows, facts: rows), \
             patch.object(canonical, 'entries_for') as single:
            result = canonical.entries_for_bulk(owners)
        read.assert_called_once_with(owners, lineage_only=True)
        attendance.assert_called_once()
        current_read.assert_called_once()
        single.assert_not_called()
        self.assertEqual([row['id'] for row in result[12]], [1])
        self.assertEqual([row['id'] for row in result[77]], [2])

    def test_empty_bulk_never_queries(self):
        from learner_api import canonical_learning as canonical
        with patch.object(canonical, 'query') as query:
            self.assertEqual(canonical.entries_for_bulk([]), {})
        query.assert_not_called()

    def test_frozen_transfer_reads_are_batched_and_preserve_current_hours(self):
        from learner_api import canonical_learning as canonical
        owners = [{'id': 12, 'enrolment_id': 77, 'progress_transfer_active': True},
                  {'id': 77, 'enrolment_id': 300, 'progress_transfer_active': True}]
        facts = [{'id': 1, 'learner_id': 12, 'actual_seconds': 120, 'accepted': True},
                 {'id': 2, 'learner_id': 77, 'actual_seconds': 240, 'accepted': True}]
        states = {77: {'items': [], 'records': [{'id': 1, 'completed': True, 'actual_seconds': 9999}]},
                  300: {'items': [], 'records': [{'id': 2, 'completed': False, 'actual_seconds': 9999}]}}
        with patch.object(canonical, '_entry_facts_bulk', return_value=facts), \
             patch.object(canonical, 'current_records_bulk', return_value={77: [], 300: []}), \
             patch('learner_api.journal_sources.enabled', return_value=False), \
             patch('learner_api.attendance_otjh.read_bulk', return_value={12: [], 77: []}), \
             patch('learner_api.attendance_otjh.projection', side_effect=lambda rows, facts: rows), \
             patch('learner_api.progress_transfer_store.read_states', return_value=states) as read, \
             patch('learner_api.progress_transfer_store.read_state') as single:
            result = canonical.entries_for_bulk(owners)
        read.assert_called_once_with([77, 300], include_records=True)
        single.assert_not_called()
        self.assertTrue(result[12][0]['completed'])
        self.assertFalse(result[77][0]['completed'])
        self.assertEqual(result[12][0]['actual_seconds'], 120)
        self.assertEqual(result[77][0]['actual_seconds'], 240)

    def test_transfer_store_keeps_records_with_their_enrolment_in_two_queries(self):
        from learner_api.progress_transfer_store import read_states
        cursor = MagicMock()
        stamp = datetime(2026, 11, 1, tzinfo=timezone.utc)
        cursor.fetchall.side_effect = [
            [(77, 'request-a', 'approved', stamp, stamp, {'courseRef': 'legacy:10'}),
             (300, 'request-b', 'pending', stamp, None, {'courseRef': 'legacy:11'})],
            [(300, [{'id': 2}]), (77, '[{"id": 1}]')],
        ]
        connection = MagicMock()
        connection.cursor.return_value.__enter__.return_value = cursor
        with patch('learner_api.progress_transfer_store.connections', {'enrolment': connection}):
            result = read_states([77, 300, 90], include_records=True)
        self.assertEqual(result[77]['records'], [{'id': 1}])
        self.assertEqual(result[300]['records'], [{'id': 2}])
        self.assertEqual(result[90], {'items': [], 'records': []})
        self.assertEqual(cursor.execute.call_count, 2)
        self.assertEqual(cursor.execute.call_args.args[1], [[77, 300]])


class CurrentCalendarTests(SimpleTestCase):
    def test_legacy_booking_matches_once_without_crossing_coach_ownership(self):
        from coach_api.services.dashboard import calendar
        key = 'mcr:12:1:2026-12-07'
        events = [{'id': 'generated', 'eventKey': 'review:12:template:1', 'learnerId': '12',
                   'source': 'mcr', 'sequence': 1, 'targetDate': '2026-12-07', 'date': '2026-12-07',
                   'reviewSource': 'curriculum', 'reviewTemplateId': 'template', 'occurrenceNumber': 1}]
        profile = SimpleNamespace(id=12, owner_key=OWNER, _caseload_source=None)
        records = [SimpleNamespace(id=1, event_key=key, learner_profile_id=12, owner_key=OWNER,
                                  owner_email=OWNER, review_template_id='', occurrence_number=None),
                   SimpleNamespace(id=2, event_key=key, learner_profile_id=12, owner_key=OTHER,
                                  owner_email=OTHER, review_template_id='', occurrence_number=None)]
        query = MagicMock()
        query.filter.return_value.filter.return_value.__iter__.return_value = iter(records)
        def overlay(event, record):
            return {**event, 'calendarEventId': record.id if record else None}
        with patch.object(views, 'resolve_coach_review_events', return_value={'events': events}), \
             patch.object(models.CoachCalendarEvent.objects, 'annotate', return_value=query), \
             patch.object(views, 'overlay_calendar_record', side_effect=overlay), \
             patch('coach_api.review_sources.enrich_imported_events', return_value=[]), \
             patch('coach_api.review_sources.standalone_review_records', return_value=[]) as standalone, \
             patch.object(views, 'review_type_fields_by_template', return_value={}), \
             patch.object(calendar, 'live_events', return_value={}):
            result = calendar.calendars({OWNER: 'First Coach', OTHER: 'Second Coach'}, [profile],
                start=date(2026, 12, 7), end=date(2026, 12, 11))
        self.assertEqual(len(result[OWNER]['events']), 1)
        self.assertEqual(result[OWNER]['events'][0]['eventKey'], key)
        self.assertEqual(result[OWNER]['events'][0]['calendarEventId'], 1)
        self.assertEqual(result[OTHER]['events'], [])
        self.assertIn(key, standalone.call_args.kwargs['linked_keys'])

    def test_live_events_keep_occurrence_identity_and_business_time_across_dst(self):
        from coach_api.services.dashboard.calendar import live_events
        from django.utils import timezone as business_time
        cursor = MagicMock()
        cursor.fetchall.return_value = [
            (OWNER, 'Synthetic Coach', 'module', 'Module', 'Programme', 'Cohort', 'Group',
             'occurrence', 'series', 1, datetime(2026, 7, 6, 9), datetime(2026, 7, 6, 10),
             'scheduled', 'https://example.invalid/join', 'graph-id', 'teams', '', ''),
        ]
        connection = MagicMock()
        connection.cursor.return_value.__enter__.return_value = cursor
        with patch('coach_api.services.dashboard.calendar.connections', {'enrolment': connection}), \
             patch.object(views, 'build_live_session_calendar_event', return_value={'id': 'occurrence'}) as build, \
             business_time.override('Europe/London'):
            result = live_events({OWNER}, date(2026, 7, 6), date(2026, 7, 6))
        self.assertEqual(result, {OWNER: [{'id': 'occurrence'}]})
        occurrence = build.call_args.kwargs['tracked_occurrence']
        self.assertEqual(occurrence['id'], 'occurrence')
        self.assertEqual(occurrence['graph_event_id'], 'graph-id')
        self.assertEqual(occurrence['scheduled_start'].hour, 10)
        self.assertEqual(occurrence['scheduled_start'].astimezone(timezone.utc).hour, 9)
        sql, params = cursor.execute.call_args.args
        self.assertIn('gc.coach_id=c.id', sql)
        self.assertIn('c.coach_access_enabled', sql)
        self.assertIn('c.directory_visible', sql)
        self.assertNotIn('Staff_users', sql)
        self.assertEqual(params[0], [OWNER])
        self.assertEqual(params[1].astimezone(timezone.utc), datetime(2026, 7, 5, 23, tzinfo=timezone.utc))
