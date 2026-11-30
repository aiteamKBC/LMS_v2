"""Retirement and query-shape guards for the old Coach snapshot scheduler."""
from io import StringIO
from unittest.mock import MagicMock, patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase

from coach_api import dashboard_snapshot_scheduler as scheduler


class SnapshotRetirementTests(SimpleTestCase):
    def test_scheduler_never_starts(self):
        self.assertFalse(scheduler.start_scheduler())

    def test_retired_refresh_command_cannot_query_or_write(self):
        with patch("django.db.backends.utils.CursorWrapper.execute") as execute:
            with self.assertRaisesMessage(CommandError, "shared platform_read_models"):
                call_command("refresh_coach_dashboard_snapshots", stdout=StringIO())
        execute.assert_not_called()

    def test_serving_configs_do_not_install_snapshot_wrappers(self):
        from pathlib import Path

        root = Path(__file__).resolve().parents[1] / "config"
        for name in ("asgi.py", "wsgi.py"):
            source = (root / name).read_text(encoding="utf-8")
            self.assertNotIn("CoachDashboardSnapshot", source)
            self.assertNotIn("dashboard_snapshot_scheduler", source)

    def test_retired_snapshot_models_are_not_registered(self):
        from django.apps import apps

        registered = {model.__name__ for model in apps.get_app_config("coach_api").get_models()}
        self.assertTrue({"CoachDashboardSnapshot", "CoachingCompletionSession",
                         "CoachingCompletionReminder", "CoachingCompletionDigest"}.isdisjoint(registered))


class ProgressHistoryQueryTests(SimpleTestCase):
    """The shared projection build must not issue one deferred read per entry."""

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
