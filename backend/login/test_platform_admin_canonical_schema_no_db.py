"""LA-04 removed Learner relation boundaries without database access."""
import inspect
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase

from coach_api import views as coach_views
from learner_api import models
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
        sources = [inspect.getsource(platform_admin)] + [
            inspect.getsource(module) for name, module in list(sys.modules.items())
            if name.startswith("login.admin_console.") and module is not None
        ]
        for removed in ("Active_users", "Unactive_users"):
            for source in sources:
                self.assertNotIn(removed, source)

    def test_removed_orm_models_have_no_runtime_declarations(self):
        for name in ("ActiveUser", "UnactiveUser", "LearnerAbsence"):
            with self.subTest(name=name):
                self.assertFalse(hasattr(models, name))

    def test_removed_runtime_models_remain_in_immutable_historical_state(self):
        migration = (
            Path(models.__file__).parent / "migrations" / "0001_initial.py"
        ).read_text(encoding="utf-8")
        for name in ("ActiveUser", "UnactiveUser", "LearnerAbsence"):
            with self.subTest(name=name):
                self.assertIn(f"name='{name}'", migration)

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

    def test_removed_mirror_management_commands_are_not_discoverable(self):
        commands = Path(models.__file__).parent / "management" / "commands"
        retired = (
            "apply_coach_rag_column.py",
            "apply_epa_milestone_columns.py",
            "apply_weekly_quizzes_column.py",
            "backfill_cohort_dates.py",
        )
        for name in retired:
            with self.subTest(command=name):
                self.assertFalse((commands / name).exists())

    def test_no_maintenance_entry_point_queries_removed_learner_aptem_relation(self):
        backend = Path(__file__).resolve().parents[1]
        needle = '"Learner".' + '"Aptem_users"'
        offenders = [
            str(path.relative_to(backend))
            for root in (
                backend / "learner_api" / "management" / "commands",
                backend / "scripts",
            )
            for path in root.glob("*.py")
            if not path.name.startswith(("test_", "tests_"))
            if needle in path.read_text(encoding="utf-8", errors="ignore")
        ]
        self.assertEqual(offenders, [])
        reconciliations = (
            "apply_additional_hours_approved_candidates.py",
            "apply_femi_commercial_intelligence_write.py",
            "apply_remaining_80_additional.py",
            "reconcile_11_closure_exception.py",
            "reconcile_additional_hours_social_media.py",
            "reconcile_current_20_evidence.py",
            "reconcile_femi_commercial_intelligence_dryrun.py",
            "reconcile_old_lms_missing_ssot.py",
            "reconcile_sharon_ai_group.py",
            "reconcile_social_media_groups.py",
            "redistribute_54_activity_timestamps.py",
        )
        for name in reconciliations:
            with self.subTest(script=name):
                source = (backend / "scripts" / name).read_text(encoding="utf-8")
                self.assertIn("learner_start_date AS start_date", source)
                self.assertIn("learner_end_date AS end_date", source)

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
