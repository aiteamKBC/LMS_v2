"""Deleting teaching content must not leave a future session in the catalogue."""
from datetime import datetime, timedelta
from unittest.mock import patch

from . import views
from .catalogue_activity import read_catalogue_facts
from .tests import CurriculumTeamsRequestTestCase


class WithdrawnSessionTests(CurriculumTeamsRequestTestCase):
    module_id = 'MOD-WITHDRAW'
    series_id = 'LIVE-WITHDRAW'

    def setUp(self):
        views.reset_schema_ready_flags()
        views.ensure_module_authoring_tables()
        self.enterContext(patch('curriculum_api.bunny_module_collections.queue_module'))
        self.prepare_teams_fixtures('PROG-SYNC')
        # The synthetic module has no learners or KSB assignments.
        self.enterContext(patch.object(views, 'sync_progress_ksbs'))
        today = datetime.utcnow().replace(hour=9, minute=0, second=0, microsecond=0)
        self.past, self.future = today - timedelta(days=5), today + timedelta(days=2)
        views.authoring_upsert(views.AUTHORING_MODULES_TABLE, ['module_catalogue_id'], {
            'module_catalogue_id': self.module_id, 'programme_id': 'PROG-SYNC',
            'title': 'Synthetic module', 'start_date': self.past.date(), 'end_date': self.past.date(),
        })
        views.authoring_upsert(views.LIVE_SESSIONS_TABLE, ['id'], {
            'id': self.series_id, 'module_catalogue_id': self.module_id, 'status': 'active',
            'organizer_email': 'owner@example.invalid', 'graph_event_id': 'synthetic-event',
            'start_datetime': self.past, 'repeat_pattern': 'weekly', 'repeat_occurrences': 2,
        })
        self.weeks = []
        for number, start in enumerate((self.past, self.future), 1):
            occurrence_id = f'OCC-WITHDRAW-{number}'
            views.authoring_upsert(views.LIVE_SESSION_OCCURRENCES_TABLE, ['id'], {
                'id': occurrence_id, 'live_session_id': self.series_id, 'session_number': number,
                'scheduled_start': start, 'scheduled_end': start + timedelta(hours=1),
                'status': 'completed' if number == 1 else 'scheduled', 'graph_event_id': 'synthetic-event',
            })
            component = {
                'id': f'COMP-WITHDRAW-{number}', 'type': 'live-session', 'title': 'Live session',
                'settings': {'teamsLiveSessionId': self.series_id, 'teamsOccurrenceId': occurrence_id,
                             'teamsSessionNumber': number, 'sessionDate': start.date().isoformat()},
            }
            self.weeks.append({'id': f'WEEK-WITHDRAW-{number}', 'weekNumber': number,
                               'title': f'Week {number}', 'components': [component]})
        self.save()

    def save(self, partial=False):
        options = {}
        if partial:
            rows = views.module_structure_source_rows(self.module_id)
            options = dict(light=True, write_changed_only=True, stored_rows=rows,
                           stored_structure=views.get_authoring_structure_payload(self.module_id, source_rows=rows))
        views.save_module_authoring_structure(self.module_id, {
            'title': 'Synthetic module', 'programmeId': 'PROG-SYNC', 'programmeName': 'Programme',
            'startDate': self.past.date().isoformat(), 'endDate': self.past.date().isoformat(),
            'weekStructure': self.weeks,
        }, repair_links=False, **options)

    def summary(self):
        response = self.client.get('/curriculum_api/curriculum/teams-meetings/summary/',
                                   {'module_catalogue_ids': self.module_id})
        self.assertEqual(response.status_code, 200)
        return response.json()['results'][0]

    def occurrence(self, number=2):
        return views.authoring_fetch_all(views.LIVE_SESSION_OCCURRENCES_TABLE,
            'live_session_id = %s AND session_number = %s', [self.series_id, number])[0]

    def test_deleted_week_drops_from_both_counts_without_cancelling_the_invitation(self):
        self.assertEqual(self.summary()['upcomingCount'], 1)
        self.assertEqual(read_catalogue_facts()[self.module_id]['lastLiveDate'], self.future.date().isoformat())
        self.weeks.pop()
        self.save(partial=True)
        self.assertEqual(self.occurrence()['status'], 'superseded')
        self.assertEqual(self.occurrence()['graph_event_id'], 'synthetic-event')
        self.assertEqual(self.occurrence(1)['status'], 'completed')
        summary = self.summary()
        self.assertEqual((summary['upcomingCount'], summary['nextOccurrence'], summary['occurrenceCount']), (0, '', 1))
        self.assertEqual(read_catalogue_facts()[self.module_id]['lastLiveDate'], self.past.date().isoformat())
        self.assertTrue(views.module_future_teams_sessions(self.module_id))

    def test_full_save_removes_only_the_final_reference_and_preserves_history(self):
        live = self.weeks[1]['components'][0]
        self.weeks[0]['components'].append({**live, 'id': 'COMP-SECOND-REFERENCE'})
        self.save()
        self.weeks[1]['components'].clear()
        self.save()
        self.assertEqual(self.occurrence()['status'], 'scheduled')
        self.weeks[0]['components'].clear()
        self.save()
        self.save()
        self.assertEqual(self.occurrence()['status'], 'superseded')
        self.assertEqual(self.occurrence(1)['status'], 'completed')

    def test_moving_or_rescheduling_a_session_keeps_its_booking(self):
        live = self.weeks.pop()['components'][0]
        live['settings']['sessionDate'] = (self.future + timedelta(days=7)).date().isoformat()
        self.weeks[0]['components'].append(live)
        self.save(partial=True)
        self.assertEqual(self.occurrence()['status'], 'scheduled')
        self.assertEqual(self.summary()['upcomingCount'], 1)

    def test_retired_dates_cannot_revive_an_empty_calendar(self):
        views.update_authoring_rows(views.LIVE_SESSION_OCCURRENCES_TABLE, 'id = %s',
                                    ['OCC-WITHDRAW-1'], {'status': 'cancelled'})
        views.authoring_upsert(views.LIVE_SESSIONS_TABLE, ['id'], {
            'id': 'LIVE-OLD', 'module_catalogue_id': self.module_id, 'status': 'superseded',
            'organizer_email': 'owner@example.invalid', 'graph_event_id': 'previous-event',
            'start_datetime': self.future,
        })
        self.weeks.pop()
        self.save()
        self.assertEqual(read_catalogue_facts()[self.module_id]['lastLiveDate'], '')
        self.assertEqual(self.summary()['upcomingCount'], 0)

    def test_shared_calendar_and_linked_copy_keep_their_session(self):
        views.authoring_upsert(views.AUTHORING_MODULES_TABLE, ['module_catalogue_id'], {
            'module_catalogue_id': 'MOD-COPY', 'programme_id': 'PROG-SYNC', 'title': 'Shared copy',
            'teams_shared_source_module_id': self.module_id})
        self.weeks.pop()
        self.save()
        self.assertEqual(self.occurrence()['status'], 'scheduled')
        self.assertEqual(read_catalogue_facts()['MOD-COPY']['lastLiveDate'], self.future.date().isoformat())

    def test_removal_preserves_a_scheduled_row_with_attendance_evidence(self):
        views.update_authoring_rows(views.LIVE_SESSION_OCCURRENCES_TABLE, 'id = %s',
                                    ['OCC-WITHDRAW-2'], {'attendance_report_id': 'synthetic-report'})
        self.weeks.pop()
        self.save()
        self.assertEqual(self.occurrence()['status'], 'scheduled')

    def test_removal_preserves_a_recording_even_without_an_attendance_report(self):
        views.authoring_upsert(views.LIVE_SESSION_ARTIFACTS_TABLE, ['id'], {
            'id': 'ARTIFACT-KEEP', 'occurrence_id': 'OCC-WITHDRAW-2',
            'artifact_type': 'recording', 'graph_artifact_id': 'synthetic-recording'})
        self.weeks.pop()
        self.save()
        self.assertEqual(self.occurrence()['status'], 'scheduled')

    def test_replacement_card_with_a_legacy_series_number_keeps_the_session(self):
        live = self.weeks[1]['components'][0]
        live['id'] = 'COMP-NEW'
        del live['settings']['teamsOccurrenceId']
        self.save()
        self.assertEqual(self.occurrence()['status'], 'scheduled')

    def test_removal_cannot_retire_another_modules_booking(self):
        views.authoring_upsert(views.AUTHORING_MODULES_TABLE, ['module_catalogue_id'], {
            'module_catalogue_id': 'MOD-OTHER', 'programme_id': 'PROG-SYNC', 'title': 'Other module'})
        views.update_authoring_rows(views.LIVE_SESSIONS_TABLE, 'id = %s', [self.series_id],
                                    {'module_catalogue_id': 'MOD-OTHER'})
        self.weeks.pop()
        self.save()
        self.assertEqual(self.occurrence()['status'], 'scheduled')
