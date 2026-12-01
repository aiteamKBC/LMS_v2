"""LA-04 removed Learner relation boundaries without database access."""
import inspect
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from django.core.management.base import CommandError
from django.apps import apps
from django.db.migrations.autodetector import MigrationAutodetector
from django.db.migrations.loader import MigrationLoader
from django.db.migrations.questioner import NonInteractiveMigrationQuestioner
from django.db.migrations.state import ProjectState
from django.test import SimpleTestCase

from coach_api import views as coach_views
from learner_api import models
from learner_api.management.commands import (
    apply_coach_rag_column,
    apply_epa_milestone_columns,
    apply_weekly_quizzes_column,
    backfill_cohort_dates,
)
from login import platform_admin


class CanonicalAdminSchemaTests(SimpleTestCase):
    def test_overview_and_drills_share_the_exact_canonical_predicates(self):
        active = platform_admin.DRILL_METRICS["delivery.activeLearners"]
        inactive = platform_admin.DRILL_METRICS["delivery.inactiveLearners"]
        self.assertEqual(active["table"], '"Learner".learners')
        self.assertEqual(inactive["table"], '"Learner".learners')
        self.assertEqual(active["predicate"], platform_admin.CANONICAL_ACTIVE_LEARNER_PREDICATE)
        self.assertEqual(inactive["predicate"], platform_admin.CANONICAL_INACTIVE_LEARNER_PREDICATE)
        self.assertIn(active["predicate"], platform_admin.CANONICAL_DELIVERY_COUNTS_SQL)
        self.assertIn(inactive["predicate"], platform_admin.CANONICAL_DELIVERY_COUNTS_SQL)
        normalized = " ".join(active["predicate"].lower().split())
        self.assertIn("in ('active', 'delivery')", normalized)
        self.assertIn(
            "lower(btrim(coalesce(lifecycle_status, ''))) = "
            "lower(btrim(coalesce(programme_status, '')))",
            normalized,
        )
        for removed in ("Active_users", "Unactive_users"):
            self.assertNotIn(removed, inspect.getsource(platform_admin))

    def test_removed_orm_models_are_abstract_historical_state_only(self):
        self.assertTrue(models.ActiveUser._meta.abstract)
        self.assertTrue(models.UnactiveUser._meta.abstract)
        self.assertTrue(models.LearnerAbsence._meta.abstract)

    def test_abstract_historical_models_do_not_change_migration_state(self):
        loader = MigrationLoader(None, ignore_no_migrations=True)
        changes = MigrationAutodetector(
            loader.project_state(),
            ProjectState.from_apps(apps),
            NonInteractiveMigrationQuestioner(),
        ).changes(graph=loader.graph)
        self.assertEqual(changes.get("learner_api", []), [])

    def test_coach_absence_adapter_uses_only_the_canonical_register(self):
        canonical = {
            "metrics": {"learner@example.test": {"present": 2, "absent": 1}},
            "trends": {"week": [], "month": [], "year": []},
        }
        with patch.object(
            coach_views, "fetch_attendance_detail_summary_data", return_value=canonical
        ) as reader:
            result = coach_views.fetch_learner_absence_data(["learner@example.test"])
        reader.assert_called_once_with([], ["learner@example.test"])
        self.assertEqual(result["metrics"], canonical["metrics"])
        source = inspect.getsource(coach_views)
        self.assertNotIn("LearnerAbsence", source)
        self.assertNotIn('"Learner"."Absence"', source)

    def test_coach_absence_rates_use_canonical_detail_metrics(self):
        canonical = {
            "metricsById": {7: {"present": 3, "absent": 1}},
            "metrics": {"learner@example.test": {"present": 3, "absent": 1}},
        }
        with patch.object(
            coach_views, "fetch_attendance_detail_summary_data", return_value=canonical
        ) as reader:
            result = coach_views.fetch_absence_report_attendance_rates(
                [7], ["learner@example.test"]
            )
        reader.assert_called_once_with([7], ["learner@example.test"])
        self.assertEqual(result, {
            "by_id": {7: 75},
            "by_email": {"learner@example.test": 75},
        })

    def test_coach_absence_report_history_is_bulk_scoped_to_report_learners(self):
        included = SimpleNamespace(id=7, email="learner@example.test")
        excluded = SimpleNamespace(id=8, email="other@example.test")
        reports = [SimpleNamespace(learner_profile_id=7)]
        contract = {
            "summary": {"attendanceRate": 75},
            "history": [{"date": "2026-01-02", "status": "absent"}],
        }
        with (
            patch.object(coach_views, "fetch_source_schedule_rows", return_value=({}, {})) as rows,
            patch.object(coach_views, "resolve_caseload_source_row", return_value=SimpleNamespace(id=70)),
            patch("coach_api.bulk_register.group_contracts", return_value={"7": contract}) as contracts,
        ):
            result = coach_views.fetch_absence_report_attendance_data(
                [included, excluded], reports
            )
        rows.assert_called_once_with([included])
        self.assertEqual([profile.id for profile in contracts.call_args.args[0]], [7])
        self.assertEqual(result, {
            "by_id": {7: 75},
            "by_email": {"learner@example.test": 75},
            "history_by_id": {7: contract["history"]},
        })

    def test_removed_mirror_management_commands_fail_before_database_access(self):
        commands = (
            apply_coach_rag_column.Command,
            apply_epa_milestone_columns.Command,
            apply_weekly_quizzes_column.Command,
            backfill_cohort_dates.Command,
        )
        for command_type in commands:
            with self.subTest(command=command_type.__module__), self.assertRaises(CommandError):
                command_type().handle(dry_run=True)

    def test_no_management_command_queries_removed_learner_aptem_relation(self):
        backend = Path(__file__).resolve().parents[1]
        needle = '"Learner".' + '"Aptem_users"'
        commands = backend / "learner_api" / "management" / "commands"
        offenders = [
            path.name for path in commands.glob("*.py")
            if needle in path.read_text(encoding="utf-8", errors="ignore")
        ]
        self.assertEqual(offenders, [])

    def test_no_reachable_runtime_source_contains_removed_relation_queries(self):
        backend = Path(__file__).resolve().parents[1]
        removed = (
            '"Learner"."Active_users"',
            '"Learner"."Unactive_users"',
            '"Learner"."Absence"',
            '"Learner"."Aptem_users"',
        )
        offenders = []
        for path in backend.rglob("*.py"):
            relative = path.relative_to(backend)
            if (
                "scripts" in relative.parts
                or "migrations" in relative.parts
                or ("management" in relative.parts and "commands" in relative.parts)
                or path.name.startswith(("test_", "tests"))
                or relative.as_posix() == "learner_api/models.py"
            ):
                continue
            source = path.read_text(encoding="utf-8", errors="ignore")
            if any(relation in source for relation in removed):
                offenders.append(relative.as_posix())
        self.assertEqual(offenders, [])
