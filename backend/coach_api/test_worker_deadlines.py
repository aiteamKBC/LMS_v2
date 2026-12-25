"""Synthetic clocks, notifications, permissions and weekend coverage. No provider or database."""
from datetime import datetime, timedelta, timezone
from threading import Event
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

from django.http import JsonResponse
from django.test import RequestFactory

from curriculum_api import session_deadlines, session_recording_review, teams_tutor_change
from curriculum_api.management.commands import run_session_jobs as scheduler
from engagement_api import quality_ticket_runtime as quality
from . import activity_plan_snapshots as snapshots, coach_watches, graph_delivery, graph_wakeup


class DeadlineTests(unittest.TestCase):
    def test_day_of_idle_and_weekend_signals(self):
        self._exercise_day()

    @patch.dict('os.environ', LMS_IDLE_COALESCE='true')
    def test_coalesced_day_keeps_immediate_weekend_and_burst_signals(self):
        self._exercise_day()

    def _exercise_day(self):
        # Exercise the actual scheduler with a virtual monotonic clock. No real wait.
        for signals in ([], [600, 43000], list(range(90, 86000, 450))):
            now, received, batches = [0], list(signals), []
            stop, wake, connected = Event(), Event(), Event()
            connected.set()
            def wait(delay):
                if received and received[0] < now[0]+delay:
                    now[0] = received.pop(0)
                    wake.set()
                else:
                    now[0] += delay
                if now[0] >= 86400:
                    stop.set()
            wake.wait = Mock(side_effect=wait)
            with patch.object(graph_wakeup, 'time', side_effect=lambda: now[0]), \
                    patch.object(scheduler, 'monotonic', side_effect=lambda: now[0]), \
                    patch.object(scheduler, 'run_batch', side_effect=lambda limit: batches.append(now[0])), \
                    patch.object(scheduler, 'MIN_BATCH_GAP', 0), patch.object(scheduler, 'connections'), \
                    patch.object(graph_delivery, 'enabled', return_value=True), \
                    patch.object(session_deadlines, 'next_batch', return_value=900), \
                    patch.object(session_recording_review, 'review_due_page',
                                 return_value=({'queued': 0, 'errors': 0}, graph_delivery.SWEEP)) as check:
                scheduler.serve(stop, wake, 10, connected)
                self.assertEqual(check.call_count, 4)
                self.assertTrue(set(signals).issubset(batches))
                if not signals:
                    self.assertEqual(len(batches), 96)

    @patch.dict('os.environ', LMS_IDLE_COALESCE='true')
    def test_idle_recovery_aligns_only_long_waits_and_never_delays_a_job(self):
        with patch.object(graph_wakeup, 'time', return_value=1000):
            self.assertEqual(graph_wakeup.idle_wait(900), 800)
            self.assertEqual(graph_wakeup.idle_wait(23), 23)
            self.assertEqual(graph_wakeup.idle_wait(899.8), 800)
        with patch.object(graph_wakeup, 'time', return_value=1798):
            self.assertEqual(graph_wakeup.idle_wait(900), 900)

    def test_quiet_activities_skip_claims_and_keep_both_build_slots_when_due(self):
        pool = Mock()
        with patch.object(snapshots, '_next_snapshot', return_value=None) as next_at, patch.object(
                snapshots.time, 'monotonic', return_value=0):
            self.assertEqual(snapshots._snapshot_pass(pool, 150, True), 150)
            pool.submit.assert_not_called()
            next_at.return_value = datetime(2001, 1, 1, tzinfo=timezone.utc)
            pool.submit.return_value.result.return_value = True
            self.assertEqual(snapshots._snapshot_pass(pool, 150, True), 0)
            self.assertEqual(pool.submit.call_count, 2)

    def test_snapshot_delay_handles_idle_retry_and_revision_deadlines(self):
        now = datetime(2026, 12, 26, tzinfo=timezone.utc)
        with patch.object(snapshots, 'store') as store:
            due = store.return_value.filter.return_value.aggregate
            due.return_value = {'first': None}
            self.assertEqual(snapshots._idle_seconds(now, 21600), 900)
            due.return_value = {'first': now+timedelta(seconds=42)}
            self.assertEqual(snapshots._idle_seconds(now, 21600), 42)
            self.assertEqual(snapshots._idle_seconds(now, 10), 10)

    def test_ticket_events_are_hints_and_do_not_run_a_full_scan(self):
        ticket = uuid4()
        with patch.object(quality, 'quality_ticket_events') as hints, patch.object(
                quality, 'worker_clock') as clocks, patch.object(quality, 'automation') as tickets:
            hints.pending.return_value = [(uuid4(), ticket), (uuid4(), ticket)]
            tickets.reconcile_closures.return_value = {'scanned': 1}
            quality._portal_events()
            tickets.reconcile_closures.assert_called_once_with(ticket_ids={ticket}, limit=100)
            tickets.reconcile_legacy_closures.assert_not_called()
            tickets.retry_pending.assert_not_called()
            hints.complete.assert_called_once()
            clocks.claim.return_value.finish.assert_called_once_with(21600)

    def test_snapshot_failed_review_retries_and_lost_lease_uses_owner_deadline(self):
        with patch.object(graph_wakeup, 'enabled', return_value=True), patch(
                'engagement_api.worker_clock.claim') as claim, patch(
                'engagement_api.worker_clock.delay', return_value=58), patch(
                'coach_api.activity_plan_reconcile.reconcile') as reconcile:
            reconcile.side_effect = RuntimeError()
            with self.assertRaises(RuntimeError):
                snapshots._reconcile_due()
            claim.return_value.finish.assert_called_once_with(120)
            reconcile.side_effect = None
            claim.return_value.finish.return_value = False
            self.assertEqual(snapshots._reconcile_due(), 58)
            claim.return_value.finish.return_value = True
            self.assertEqual(snapshots._reconcile_due(), 21600)
            claim.return_value = None
            self.assertEqual(snapshots._reconcile_due(), 58)
            self.assertEqual(reconcile.call_count, 3)

    def test_review_pages_only_wake_maintenance_for_queued_repairs(self):
        stop, wake, now = Event(), Event(), [0]
        def wait(delay):
            if not wake.is_set():
                now[0] += delay
            if now[0] >= 20:
                stop.set()
        wake.wait = Mock(side_effect=wait)
        batches = []
        def batch(*args):
            batches.append(now[0])
            return 900
        with patch.object(scheduler, 'monotonic', side_effect=lambda: now[0]), patch.object(
                scheduler, '_maintenance', side_effect=batch), patch.object(scheduler, 'connections'), patch.object(
                scheduler, 'MIN_BATCH_GAP', 0), patch.object(graph_delivery, 'enabled', return_value=True), patch.object(
                session_recording_review, 'review_due_page',
                side_effect=[({'queued': int(i == 2), 'errors': 0}, 5) for i in range(4)]):
            scheduler.serve(stop, wake, 10)
        self.assertEqual(batches, [0, 10])

    def test_recording_page_yields_between_requests_without_reporting_the_tail(self):
        rows = [('a', 's', '', '', {'x': 1}), ('b', 's', '', '', {'x': 1})]
        with patch('time.monotonic', side_effect=[0, 31]), patch(
                'curriculum_api.session_bunny_policy.bunny_recording', return_value={'state': 'pending'}):
            result = session_recording_review.review_ready_recordings(page=rows)
        self.assertEqual(result, {'checked': 1, 'queued': 0, 'errors': 0})

    def test_session_preflight_failure_stops_before_integrity_scan(self):
        with patch.object(scheduler, 'run_batch', side_effect=scheduler.CommandError('configuration')), patch.object(
                scheduler, '_review') as review, patch.object(scheduler, 'connections'):
            with self.assertRaises(scheduler.CommandError):
                scheduler.serve(Event(), Event(), 10)
            review.assert_not_called()

    def test_closure_pass_does_not_restart_completed_legacy_page(self):
        with patch.object(quality, 'worker_clock') as clocks, patch.object(quality, 'automation') as tickets:
            page = clocks.claim.return_value
            page.checkpoint = {'linked': 'cursor', 'legacy': None}
            tickets.reconcile_closures.return_value = {'nextCursor': ''}
            quality._closures()
            tickets.reconcile_legacy_closures.assert_not_called()
            page.finish.assert_called_once_with(21600)

    def test_media_wakes_only_eligible_work(self):
        row = Mock(target_kind='live_session', status='queued', scope={})
        with patch.object(graph_wakeup, 'enabled', return_value=True), patch.object(graph_wakeup, 'notify') as send:
            def save():
                session_deadlines.media_saved(None, row, False, False, 'default', {'status'})
            save()
            row.target_kind = 'video_health'
            save()
            send.assert_called_once_with('session', using='default')

    def test_coach_external_and_private_events_cannot_start_watches(self):
        event = {'watchEligible': True, 'organizer': {'emailAddress': {'address': 'guest@example.invalid'}}}
        with patch.object(coach_watches, 'microsoft_user', return_value='coach@example.invalid'), \
                patch.object(coach_watches, 'event_join_url', return_value='verified'):
            self.assertFalse(coach_watches._owned('coach@example.invalid', event))
            self.assertFalse(coach_watches._owned('coach@example.invalid', dict(event, watchEligible=False)))


class TutorChangeTests(unittest.TestCase):
    owner = 'host@example.invalid'
    old = 'old@example.invalid'
    new = 'new@example.invalid'

    def test_only_old_tutor_can_be_removed(self):
        manual = 'manual@example.invalid'
        roster = {'coOrganizers': [self.old, manual], 'presenters': [self.old], 'attendees': [self.new, 'learner@example.invalid']}
        for replace in (False, True):
            result = teams_tutor_change.roles(roster, self.owner, self.old, self.new, replace)
            self.assertEqual(self.old in result['presenters'], not replace)
            self.assertEqual(self.old in result['coOrganizers'], not replace)
            self.assertIn(manual, result['coOrganizers'])
            self.assertIn(self.new, result['coOrganizers'])
            self.assertEqual(result['attendees'], ['learner@example.invalid'])
        self.assertEqual(roster['presenters'], [self.old])

    def test_organizer_never_becomes_a_second_invitee_and_limits_do_not_remove_people(self):
        roster = {'attendees': [], 'coOrganizers': [f'person{n}@example.invalid' for n in range(10)], 'presenters': []}
        self.assertEqual(teams_tutor_change.roles(roster, self.owner, self.old, self.owner, False), roster)
        with self.assertRaises(ValueError):
            teams_tutor_change.roles(roster, self.owner, self.old, self.new, False)

    def test_schedule_from_storage_is_quiet_and_preserves_dst(self):
        from curriculum_api import views
        from contextlib import nullcontext
        roster = {'attendees': [], 'coOrganizers': [self.old], 'presenters': [self.old]}
        series = dict(id='series', status='active', module_catalogue_id='module', organizer_email=self.owner)
        change = ('module', self.old, self.new, False)
        rows = [{'session_number': 1, 'scheduled_start': '2090-07-02T09:00:00', 'scheduled_end': '2090-07-02T10:00:00'}]
        with patch.object(views, 'authoring_module_exists', return_value={'tutor_email': self.new}), \
                patch.object(views, 'saved_live_session_occurrences', return_value=rows), \
                patch.object(views, 'graph_timezone_iana', return_value='Europe/London'), \
                patch('curriculum_api.teams_people_refresh.calendar_reader', return_value=nullcontext()), \
                patch('curriculum_api.teams_people_refresh.read_people', return_value=roster):
            payload = teams_tutor_change.make_payload(series, change, {})
            self.assertTrue(payload['peopleOnly'] and payload['invitationsOnly'])
            self.assertFalse(payload['notifyAttendees'])
            self.assertEqual(payload['localStartDateTime'], '2090-07-02T10:00:00')
            rows[0]['scheduled_start'] = '2020-10-01T12:00:00'
            self.assertIsNone(teams_tutor_change.make_payload(series, change, {}))

    def test_tutor_change_does_not_erase_or_restore_unverified_manual_roles(self):
        from contextlib import nullcontext
        from curriculum_api import views
        roster = {'attendees': [], 'coOrganizers': [], 'presenters': []}
        series = dict(id='series', status='active', module_catalogue_id='module', organizer_email=self.owner)
        rows = [{'session_number': 1, 'scheduled_start': '2090-07-02T09:00:00', 'scheduled_end': '2090-07-02T10:00:00'}]
        with patch.object(views, 'authoring_module_exists', return_value={'tutor_email': self.new}), patch.object(
                views, 'saved_live_session_occurrences', return_value=rows), patch.object(
                views, 'graph_timezone_iana', return_value='Europe/London'), patch(
                'curriculum_api.teams_people_refresh.calendar_reader', return_value=nullcontext()), patch(
                'curriculum_api.teams_people_refresh.read_people', return_value=roster):
            for column in ('presenters', 'co_organizers'):
                for replace in (True, False):
                    with self.assertRaisesRegex(ValueError, 'room roles differ'):
                        teams_tutor_change.make_payload(dict(series, **{column: ['manual@example.invalid']}),
                                                        ('module', self.old, self.new, replace), {})
            series['co_organizers'] = [self.old]
            with self.assertRaisesRegex(ValueError, 'room roles differ'):
                teams_tutor_change.make_payload(series, ('module', self.old, self.new, False), {})
            result = teams_tutor_change.make_payload(series, ('module', self.old, self.new, True), {})
            self.assertEqual(result['coOrganizers'], [self.new])

    def test_role_gate_and_provider_partial_success_are_visible(self):
        from curriculum_api import views
        before = {'tutor_name': 'before', 'tutor_email': self.old}
        after = {'tutor_name': 'after', 'tutor_email': self.new}
        request = RequestFactory().patch('/module', {}, content_type='application/json')
        with patch.object(views, 'authoring_fetch_all', return_value=[{'id': 'one'}]), \
                patch.object(views, 'curriculum_teams_meeting_schedule') as apply, \
                patch('curriculum_api.teams_endpoint_guard._gate_enabled', return_value=True), \
                patch('login.sessions.authenticate_request') as account:
            account.return_value.role = 'learner'
            self.assertEqual(teams_tutor_change.sync(request, 'module', before, after, 'keep')['needsReview'], 1)
            apply.assert_not_called()
            account.return_value.role = 'staff'
            apply.return_value = JsonResponse({'updated': True, 'partial': True})
            self.assertEqual(teams_tutor_change.sync(request, 'module', before, after, 'replace')['needsReview'], 1)
            self.assertEqual(apply.call_args.kwargs['tutor_change'], ('module', self.old, self.new, True))
            apply.reset_mock()
            same_label = dict(after, tutor_name=before['tutor_name'])
            teams_tutor_change.sync(request, 'module', before, same_label, 'keep')
            self.assertEqual(apply.call_args.kwargs['tutor_change'], ('module', self.old, self.new, False))
            apply.reset_mock()
            teams_tutor_change.sync(request, 'module', before, dict(before), 'keep')
            apply.assert_not_called()
