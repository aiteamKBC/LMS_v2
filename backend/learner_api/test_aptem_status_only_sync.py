"""Aptem-authoritative status refreshes must leave every other fact intact."""
import copy
import json
from contextlib import nullcontext
from datetime import date
from io import StringIO
from types import SimpleNamespace
from unittest.mock import patch

from django.core.management.base import CommandError
from django.test import SimpleTestCase

from .aptem_learner_sync import plan_update
from .management.commands.sync_aptem_learner_details import Command


def records(local="Withdrawn", kind="commercial"):
    enrolment = SimpleNamespace(
        pk=71, aptem_id="10001", username="Local Example", programme_status=local,
        learner_type=kind, start_date="2024-01-01", end_date="2028-12-31",
        learning_plan={"module": "preserve"}, planned_hours="600",
    )
    profile = SimpleNamespace(
        pk=82, enrolment_id=71, aptem_id=10001, full_name="Local Example",
        programme_status=local, lifecycle_status=local.casefold(),
        learner_type=kind, start_date=date(2024, 1, 1), end_date=date(2028, 12, 31),
        coach_email="coach@example.invalid", completed_hours="12",
        learning_plan={"module": "preserve"}, historical_progress=[{"hours": 12}],
    )
    account = SimpleNamespace(
        pk=93, subject_type="learner", subject_id=71, display_name="Local Example",
        is_active=False, password_hash="synthetic-preserved-value",
    )
    return enrolment, profile, account


def source(status="Active", **values):
    return {
        "aptem_id": "10001", "programme_status": status,
        "full_name": "Different Imported Name", "start_date": date(2026, 1, 1),
        "end_date": date(2027, 12, 31), **values,
    }


class AptemStatusOnlyPlanTests(SimpleTestCase):
    def test_every_supported_status_replaces_every_local_state_for_both_learner_kinds(self):
        states = (
            ("Active", "Active"), ("OnBreak", "On break"),
            ("Withdrawn", "Withdrawn"), ("Completed", "Completed"),
            ("EnteredEpa", "EnteredEpa"), ("Onboarding", "Onboarding"),
            ("ReadyToEnrol", "Ready to enrol"), ("NonStarter", "NonStarter"),
            ("UnderReview", "UnderReview"),
        )
        for external, expected in states:
            for local in ("", "Fresh user", "Delivery", *(canonical for _, canonical in states)):
                for kind in ("commercial", "apprenticeship"):
                    with self.subTest(external=external, local=local, kind=kind):
                        e, p, a = records(local, kind)
                        before = copy.deepcopy((vars(e), vars(p), vars(a)))
                        plan = plan_update(source(external), e, p, a, status_only=True)
                        self.assertEqual(plan["enrolment"],
                                         {} if local == expected else {"programme_status": expected})
                        self.assertEqual(plan["profile"], {} if local == expected else {
                            "programme_status": expected, "lifecycle_status": expected.casefold(),
                        })
                        self.assertEqual(plan["account"], {})
                        self.assertEqual(plan["review"], [])
                        self.assertEqual(plan["preserved"], [])
                        self.assertEqual((vars(e), vars(p), vars(a)), before)

    def test_name_and_date_quality_cannot_block_a_status_only_refresh(self):
        e, p, a = records()
        plan = plan_update(source("Onboarding", full_name=None,
                                  start_date="invalid", end_date="invalid"),
                           e, p, a, status_only=True)
        self.assertEqual(plan["enrolment"], {"programme_status": "Onboarding"})
        self.assertEqual(plan["profile"], {
            "programme_status": "Onboarding", "lifecycle_status": "onboarding",
        })
        self.assertEqual(plan["review"], [])
        self.assertEqual(plan["account"], {})

    def test_missing_or_unknown_status_does_not_write_any_field(self):
        for status in (None, "", " ", "Unknown future status"):
            with self.subTest(status=status):
                plan = plan_update(source(status), *records(), status_only=True)
                self.assertFalse(any(plan[key] for key in ("enrolment", "profile", "account")))
                self.assertEqual(plan["review"],
                                 ["unsupported_status" if status and status.strip() else "missing_status"])

    def test_stale_profile_is_corrected_when_enrolment_already_matches(self):
        e, p, a = records("Active")
        p.programme_status, p.lifecycle_status = "Withdrawn", "withdrawn"
        plan = plan_update(source(), e, p, a, status_only=True)
        self.assertEqual(plan["enrolment"], {})
        self.assertEqual(plan["profile"], {"programme_status": "Active", "lifecycle_status": "active"})

    def test_existing_profile_bridge_is_used_without_backfilling_identity(self):
        e, p, a = records()
        e.aptem_id = None
        plan = plan_update(source(), e, p, a, status_only=True)
        self.assertEqual(plan["enrolment"], {"programme_status": "Active"})
        self.assertNotIn("aptem_id", plan["profile"])

    def test_unlinked_or_conflicting_identity_prevents_all_changes(self):
        for target, field, value in (
            (0, "aptem_id", "invalid"), (1, "aptem_id", 10002),
            (1, "enrolment_id", 999), (2, "subject_type", "staff"),
        ):
            with self.subTest(target=target, field=field):
                rows = records()
                setattr(rows[target], field, value)
                plan = plan_update(source(), *rows, status_only=True)
                self.assertTrue(plan["review"])
                self.assertFalse(any(plan[key] for key in ("enrolment", "profile", "account")))

    def test_repeating_a_status_only_refresh_is_a_noop(self):
        rows = records()
        plan = plan_update(source("NonStarter"), *rows, status_only=True)
        for target, row in zip(("enrolment", "profile", "account"), rows):
            for field, value in plan[target].items():
                setattr(row, field, value)
        second = plan_update(source("NonStarter"), *rows, status_only=True)
        self.assertFalse(any(second[key] for key in ("enrolment", "profile", "account")))
        self.assertEqual(rows[0].username, "Local Example")
        self.assertEqual(rows[1].completed_hours, "12")
        self.assertFalse(rows[2].is_active)

    def test_status_only_refresh_does_not_require_or_plan_a_missing_profile(self):
        e, _, _ = records()
        plan = plan_update(source(), e, status_only=True)
        self.assertEqual(plan["enrolment"], {"programme_status": "Active"})
        self.assertEqual(plan["profile"], {})
        self.assertEqual(plan["account"], {})


class AptemStatusOnlyCommandTests(SimpleTestCase):
    def test_parser_and_watch_pass_status_only_to_every_cycle(self):
        command = Command(stdout=StringIO(), stderr=StringIO())
        options = command.create_parser("manage.py", "sync_aptem_learner_details").parse_args(
            ["--apply", "--all", "--status-only", "--watch"])
        with patch.object(command, "_once") as once, \
             patch("learner_api.management.commands.sync_aptem_learner_details.connections"), \
             patch("learner_api.management.commands.sync_aptem_learner_details.time.sleep",
                   side_effect=[None, KeyboardInterrupt]):
            with self.assertRaises(KeyboardInterrupt):
                command.handle(**vars(options))
        self.assertEqual(once.call_count, 2)
        self.assertTrue(all(call.kwargs == {"status_only": True} for call in once.call_args_list))

    def run_cycle(self, *, imported=None, apply=False, scoped_ids=None):
        command = Command(stdout=StringIO(), stderr=StringIO())
        e, p, a = records()
        other = SimpleNamespace(pk=72, aptem_id=None)
        with patch.object(command, "_records", return_value=[e, other]), \
             patch.object(command, "_related", return_value=([p], [a])), \
             patch.object(command, "_sources", return_value=imported if imported is not None else [source()]), \
             patch.object(command, "_write_many") as write, \
             patch("learner_api.management.commands.sync_aptem_learner_details.transaction.atomic",
                   return_value=nullcontext()), \
             patch("learner_api.management.commands.sync_aptem_learner_details.transaction.on_commit"), \
             patch("learner_api.management.commands.sync_aptem_learner_details.enqueue_coach_dashboard_refresh"):
            command.handle(apply=apply, all_rows=True, aptem_ids=list(scoped_ids or set()),
                           status_only=True)
        return json.loads(command.stdout.getvalue()), write

    def test_apply_only_plans_status_changes_for_linked_local_learners(self):
        report, write = self.run_cycle(apply=True, imported=[source(), source(aptem_id="10002")])
        self.assertEqual(report["counts"]["local_records"], 2)
        self.assertEqual(report["counts"]["without_trusted_aptem_id"], 1)
        self.assertEqual(report["counts"]["changed"], 1)
        pending = write.call_args.args[0]
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0][0].pk, 71)
        self.assertEqual(pending[0][3]["enrolment"], {"programme_status": "Active"})
        self.assertEqual(pending[0][3]["profile"], {
            "programme_status": "Active", "lifecycle_status": "active",
        })
        self.assertEqual(pending[0][3]["account"], {})

    def test_dry_run_does_not_write(self):
        report, write = self.run_cycle()
        self.assertEqual(report["mode"], "dry_run")
        self.assertEqual(report["counts"]["changed"], 1)
        write.assert_not_called()

    def test_missing_source_retains_local_status_and_is_reported(self):
        report, write = self.run_cycle(imported=[source(aptem_id="10002")])
        self.assertEqual(report["review"], {"missing_source": 1})
        write.assert_not_called()

    def test_duplicate_sources_are_not_resolved_by_order(self):
        report, write = self.run_cycle(imported=[source(), source("Onboarding")])
        self.assertEqual(report["review"], {"ambiguous_aptem_id": 1})
        write.assert_not_called()

    def test_empty_sources_never_cause_mass_withdrawal(self):
        with self.assertRaisesMessage(CommandError, "no learner was changed"):
            self.run_cycle(imported=[])

    def test_write_updates_only_status_fields_on_existing_records(self):
        e, p, a = records()
        plan = plan_update(source(), e, p, a, status_only=True)
        with patch("learner_api.management.commands.sync_aptem_learner_details.EnrolmentUser") as enrolments, \
             patch("learner_api.management.commands.sync_aptem_learner_details.LearnerProfile") as profiles, \
             patch("learner_api.management.commands.sync_aptem_learner_details.LoginAccount") as accounts:
            Command._write(e, p, a, plan)
        enrolments.all_learners.using.return_value.filter.assert_called_once_with(pk=71)
        self.assertEqual(enrolments.all_learners.using.return_value.filter.return_value.update.call_args.kwargs,
                         {"programme_status": "Active"})
        self.assertEqual(set(profiles.objects.using.return_value.filter.return_value.update.call_args.kwargs),
                         {"programme_status", "lifecycle_status", "updated_at"})
        accounts.objects.using.assert_not_called()
        enrolments.all_learners.create.assert_not_called()
        profiles.objects.create.assert_not_called()
