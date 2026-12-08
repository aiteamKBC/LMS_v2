"""Retired automatic schedule, scoped manual recovery and request pass-through."""
import asyncio
from datetime import datetime, timedelta, timezone as dt_timezone
from io import StringIO
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase, override_settings

from coach_api import dashboard_snapshot_scheduler as scheduler

NOW = datetime(2026, 10, 5, 12, 0, tzinfo=dt_timezone.utc)


def snapshot_rows(*, claimed, exists=True):
    rows = MagicMock()
    rows.filter.return_value.update.return_value = 1 if claimed else 0
    rows.exists.return_value = exists
    return rows


class SnapshotClaimTests(SimpleTestCase):
    @patch("coach_api.models.CoachDashboardSnapshot.objects")
    def test_a_due_snapshot_is_claimed_by_one_conditional_update(self, objects):
        objects.filter.return_value = snapshot_rows(claimed=True)

        self.assertTrue(scheduler.claim("coach@example.invalid", now=NOW))

        objects.filter.assert_called_once_with(owner_email="coach@example.invalid")
        objects.filter.return_value.filter.return_value.update.assert_called_once_with(refreshed_at=NOW)

    @patch("coach_api.models.CoachDashboardSnapshot.objects")
    def test_a_fresh_or_already_claimed_snapshot_is_skipped(self, objects):
        objects.filter.return_value = snapshot_rows(claimed=False, exists=True)

        self.assertFalse(scheduler.claim("coach@example.invalid", now=NOW))

    @patch("django.core.cache.cache.add", return_value=False)
    @patch("coach_api.models.CoachDashboardSnapshot.objects")
    def test_a_first_snapshot_is_claimed_once_through_the_cache(self, objects, add):
        objects.filter.return_value = snapshot_rows(claimed=False, exists=False)

        self.assertFalse(scheduler.claim("coach@example.invalid", now=NOW))
        add.assert_called_once()

    @patch("django.core.cache.cache.add", side_effect=ConnectionError("redis unavailable"))
    @patch("coach_api.models.CoachDashboardSnapshot.objects")
    def test_cache_outage_still_builds_a_missing_first_snapshot(self, objects, _add):
        objects.filter.return_value = snapshot_rows(claimed=False, exists=False)

        self.assertTrue(scheduler.claim("coach@example.invalid", now=NOW))

    @patch.dict("os.environ", {"COACH_DASHBOARD_SNAPSHOT_INTERVAL_SECONDS": "60"})
    def test_manual_due_age_keeps_the_existing_minimum_and_hourly_default(self):
        self.assertEqual(scheduler.interval(), timedelta(seconds=300))
        with patch.dict("os.environ", {"COACH_DASHBOARD_SNAPSHOT_INTERVAL_SECONDS": ""}):
            self.assertEqual(scheduler.interval(), timedelta(hours=1))


@patch("coach_api.dashboard_cache.invalidate_coach_dashboard_cache")
@patch("coach_api.services.dashboard.service.CoachDashboardService.refresh")
class RefreshDueSnapshotsTests(SimpleTestCase):
    def test_missing_explicit_coaches_never_discovers_accounts(self, refresh, invalidate):
        with patch.object(scheduler, "coach_emails") as discover:
            with self.assertRaisesMessage(ValueError, "explicit coach"):
                scheduler.refresh_due_snapshots()
        discover.assert_not_called()
        refresh.assert_not_called()
        invalidate.assert_not_called()

    def test_empty_explicit_scope_does_not_refresh_any_coach(self, refresh, invalidate):
        with patch.object(scheduler, "coach_emails") as discover:
            counts = scheduler.refresh_due_snapshots(emails=[])
        self.assertEqual(counts, {'refreshed': 0, 'skipped': 0, 'failed': 0, 'failedCoaches': []})
        discover.assert_not_called()
        refresh.assert_not_called()
        invalidate.assert_not_called()

    def test_only_claimed_coaches_are_rebuilt_and_their_response_cache_dropped(self, refresh, invalidate):
        with patch.object(scheduler, "claim", side_effect=lambda email, now: email == "due@example.invalid"):
            counts = scheduler.refresh_due_snapshots(
                emails=["due@example.invalid", "fresh@example.invalid"], now=NOW,
            )

        self.assertEqual((counts["refreshed"], counts["skipped"], counts["failed"]), (1, 1, 0))
        refresh.assert_called_once_with()
        invalidate.assert_called_once_with("due@example.invalid")

    def test_one_coach_failing_does_not_stop_the_others(self, refresh, invalidate):
        refresh.side_effect = [RuntimeError("source unavailable"), {"learners": []}]
        with patch.object(scheduler, "claim", return_value=True), \
                self.assertLogs("coach_api.dashboard_snapshot_scheduler", level="ERROR"):
            counts = scheduler.refresh_due_snapshots(emails=["a@example.invalid", "b@example.invalid"], now=NOW)

        self.assertEqual((counts["refreshed"], counts["failed"]), (1, 1))
        self.assertEqual(counts["failedCoaches"], ["a@example.invalid"])
        invalidate.assert_called_once_with("b@example.invalid")

    def test_force_rebuilds_without_claiming(self, refresh, _invalidate):
        with patch.object(scheduler, "claim") as claim:
            counts = scheduler.refresh_due_snapshots(emails=["a@example.invalid"], force=True)

        claim.assert_not_called()
        self.assertEqual(counts["refreshed"], 1)
        refresh.assert_called_once_with()


class RefreshCommandTests(SimpleTestCase):
    @patch("coach_api.management.commands.refresh_coach_dashboard_snapshots.refresh_due_snapshots",
           return_value={"refreshed": 1, "skipped": 0, "failed": 0, "failedCoaches": []})
    @patch("coach_api.management.commands.refresh_coach_dashboard_snapshots.coach_emails",
           return_value=["a@example.invalid"])
    def test_command_rebuilds_only_the_explicit_coach(self, emails, refresh):
        out = StringIO()
        call_command("refresh_coach_dashboard_snapshots", "--coach", " A@example.invalid ", stdout=out)

        emails.assert_called_once_with("a@example.invalid")
        refresh.assert_called_once_with(emails=["a@example.invalid"], force=True)
        self.assertIn("refreshed=1", out.getvalue())

    def test_missing_or_blank_coach_is_refused_before_any_discovery(self):
        for arguments in ([], ['--coach', '   ']):
            with self.subTest(arguments=arguments), \
                    patch('coach_api.management.commands.refresh_coach_dashboard_snapshots.coach_emails') as emails, \
                    patch('coach_api.management.commands.refresh_coach_dashboard_snapshots.refresh_due_snapshots') as refresh:
                with self.assertRaises(CommandError):
                    call_command('refresh_coach_dashboard_snapshots', *arguments, stdout=StringIO())
                emails.assert_not_called()
                refresh.assert_not_called()

    @patch("coach_api.management.commands.refresh_coach_dashboard_snapshots.refresh_due_snapshots",
           return_value={"refreshed": 0, "skipped": 0, "failed": 1, "failedCoaches": ["a@example.invalid"]})
    @patch("coach_api.management.commands.refresh_coach_dashboard_snapshots.coach_emails",
           return_value=["a@example.invalid"])
    def test_due_only_run_reports_failures_as_a_command_error(self, _emails, refresh):
        with self.assertRaises(CommandError):
            call_command("refresh_coach_dashboard_snapshots", "--coach", "a@example.invalid", "--due", stdout=StringIO())
        refresh.assert_called_once_with(emails=["a@example.invalid"], force=False)

    @patch("coach_api.management.commands.refresh_coach_dashboard_snapshots.coach_emails", return_value=[])
    def test_unknown_coach_is_refused(self, _emails):
        with self.assertRaises(CommandError):
            call_command("refresh_coach_dashboard_snapshots", "--coach", "nobody@example.invalid", stdout=StringIO())


class SchedulerStartTests(SimpleTestCase):
    def test_test_runs_never_start_the_schedule(self):
        with patch("threading.Thread") as thread:
            self.assertFalse(scheduler.start_scheduler())
        thread.assert_not_called()

    @patch.dict("os.environ", {"COACH_DASHBOARD_SNAPSHOT_SCHEDULE": "false"})
    def test_deployments_can_opt_out(self):
        with patch("sys.argv", ["daphne"]), patch("threading.Thread") as thread:
            self.assertFalse(scheduler.start_scheduler())
        thread.assert_not_called()

    @override_settings(CHAT_TEST_MODE=False, RUN_APP_ON_TEST_BRANCH=False)
    def test_serving_process_never_starts_a_thread_even_with_legacy_flag_enabled(self):
        for flag in (None, 'true', 'false'):
            with self.subTest(flag=flag), patch('sys.argv', ['daphne']), \
                    patch.dict('os.environ', {}, clear=False) as env, \
                    patch('threading.Thread') as thread, \
                    patch.object(scheduler, 'coach_emails') as discover, \
                    patch.object(scheduler, 'refresh_due_snapshots') as refresh:
                env.pop('PYTEST_CURRENT_TEST', None)
                env.pop('COACH_DASHBOARD_SNAPSHOT_SCHEDULE', None)
                if flag is not None:
                    env['COACH_DASHBOARD_SNAPSHOT_SCHEDULE'] = flag
                self.assertFalse(scheduler.start_scheduler())
                self.assertFalse(scheduler.start_scheduler())
                thread.assert_not_called()
                discover.assert_not_called()
                refresh.assert_not_called()

    def test_asgi_requests_pass_through_without_scheduler_or_data_work(self):
        calls, messages = [], []

        async def receive():
            return {'type': 'http.request', 'body': b''}

        async def send(message):
            messages.append(message)

        async def app(scope, actual_receive, actual_send):
            calls.append((scope, actual_receive, actual_send))
            if scope['type'] == 'http':
                await actual_send({'type': 'http.response.body', 'body': b'ok'})

        scopes = [{'type': 'http', 'path': '/coach_api/coach/dashboard'},
                  {'type': 'http', 'path': '/coach_api/coach/dashboard/learners'},
                  {'type': 'websocket'}, {'type': 'lifespan'}]
        with patch.object(scheduler, 'start_scheduler') as start, \
                patch.object(scheduler, 'refresh_due_snapshots') as refresh, \
                patch('threading.Thread') as thread:
            wrapped = scheduler.CoachDashboardSnapshotASGI(app)
            for scope in scopes:
                asyncio.run(wrapped(scope, receive, send))
            start.assert_not_called()
            refresh.assert_not_called()
            thread.assert_not_called()
        self.assertEqual(calls, [(scope, receive, send) for scope in scopes])
        self.assertEqual(messages, [{'type': 'http.response.body', 'body': b'ok'}] * 2)

    def test_wsgi_requests_pass_through_without_scheduler_or_data_work(self):
        environ = {'PATH_INFO': '/coach_api/coach/dashboard', 'REQUEST_METHOD': 'GET'}
        start_response = MagicMock()
        app = MagicMock(return_value=[b"ok"])
        with patch.object(scheduler, "start_scheduler") as start, \
                patch.object(scheduler, 'refresh_due_snapshots') as refresh, \
                patch('threading.Thread') as thread:
            wrapped = scheduler.CoachDashboardSnapshotWSGI(app)
            for _ in range(2):
                self.assertIs(wrapped(environ, start_response), app.return_value)
            start.assert_not_called()
            refresh.assert_not_called()
            thread.assert_not_called()
        self.assertEqual(app.call_count, 2)
        app.assert_called_with(environ, start_response)


class ExplicitCoachLookupTests(SimpleTestCase):
    @patch('coach_api.identities.coach_for_email')
    def test_missing_identity_never_enumerates_staff(self, objects):
        for requested in ('', '   '):
            with self.assertRaisesMessage(ValueError, 'explicit coach'):
                scheduler.coach_emails(requested)
        objects.assert_not_called()

    @patch('coach_api.identities.coach_for_email')
    def test_only_named_staff_with_a_coach_grant_are_selected(self, objects):
        objects.return_value = SimpleNamespace(email='a@example.invalid')
        self.assertEqual(scheduler.coach_emails(' A@example.invalid '), ['a@example.invalid'])
        objects.assert_called_once_with('a@example.invalid')
        objects.return_value = None
        self.assertEqual(scheduler.coach_emails('a@example.invalid'), [])


class ProgressHistoryQueryTests(SimpleTestCase):
    """The snapshot build must not issue one deferred-field query per progress entry."""

    def test_history_query_loads_every_field_the_record_reads(self):
        from coach_api import views

        class Entry:
            def __init__(self):
                object.__setattr__(self, "read", set())

            def __getattr__(self, name):
                self.read.add(name)
                return None

        entry = Entry()
        views.progress_entry_history_record(entry)
        with patch("coach_api.views.LearnerProgressEntry.objects") as objects:
            views.caseload_progress_history([MagicMock(id=7)])
        loaded = set(objects.filter.return_value.exclude.return_value.only.call_args.args)

        self.assertTrue(entry.read)
        self.assertLessEqual(entry.read, loaded, f"deferred per-entry reads: {sorted(entry.read - loaded)}")
