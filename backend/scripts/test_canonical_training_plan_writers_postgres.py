"""Canonical Training Plan writer tests in a disposable local PostgreSQL cluster.

The shared launcher initializes a fresh loopback-only cluster with installed
PostgreSQL binaries, verifies its data directory and absence of a Neon branch
identifier, and stops it after this module returns. No application database URL
survives into Django setup.
"""
from __future__ import annotations

import os
import sys
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def run(config):
    port = int(config["port"])
    local_url = f"postgresql://postgres@127.0.0.1:{port}/postgres"
    os.environ.update({
        "DJANGO_SETTINGS_MODULE": "config.settings",
        "DJANGO_USE_SQLITE": "false",
        "DB_POOL": "false",
        "DATABASE_URL": local_url,
        "DATABASEURL": local_url,
        "Database_url": local_url,
        "ENROLMENT_DATABASE_URL": local_url,
        "NEW_ENDPOINT_URL": "",
        "ASSISTANT_CONVERSATIONS_DATABASE_URL": "",
        "TICKETING_DATABASE_URL": "",
        "AUDIT_DATABASE_URL": "",
        "AUDIT_CLONE_DATABASE_URL": "",
        "LASR-ADUTIOD-CLNE": "",
        "KBC_ATTENDANCE_DATABASE_URL": "",
        "RUN_APP_ON_TEST_BRANCH": "false",
        "USE_SECURITY_TEST_BRANCH": "true",
    })

    import django

    django.setup()

    from django.conf import settings
    from django.db import close_old_connections, connections, transaction
    from django.db.models.signals import post_delete, post_save
    from learner_api import learning_plan
    from learner_api.models import LearnerFreeCourse, LearnerTrainingPlanModule
    from learner_api.read_model_signals import learner_detail_changed
    from learner_api.training_plan_writes import (
        TrainingPlanAuthorization,
        TrainingPlanAuthorizationError,
        TrainingPlanConflict,
        TrainingPlanDependencyConflict,
        TrainingPlanVersionConflict,
        reconcile_training_plan,
        training_plan_snapshot,
    )

    # The read-model outbox is a separately tested asynchronous consumer and is
    # deliberately absent from this minimal writer schema. Disconnect only its
    # Training Plan signal in this disposable process; writer transactions and
    # database constraints remain real PostgreSQL operations.
    post_save.disconnect(
        learner_detail_changed,
        sender=LearnerTrainingPlanModule,
        dispatch_uid="learner_home_plan_changed",
    )
    post_delete.disconnect(
        learner_detail_changed,
        sender=LearnerTrainingPlanModule,
        dispatch_uid="learner_home_plan_changed",
    )

    if set(settings.DATABASES) != {"default", "enrolment"}:
        raise AssertionError(f"Unexpected database aliases: {sorted(settings.DATABASES)}")
    for alias, database in settings.DATABASES.items():
        if (
            not database["ENGINE"].endswith("postgresql")
            or database["HOST"] != "127.0.0.1"
            or int(database["PORT"]) != port
            or database["NAME"] != "postgres"
            or database["USER"] != "postgres"
        ):
            raise AssertionError(f"{alias} is not the disposable loopback PostgreSQL cluster")

    with psycopg.connect(**config, autocommit=True) as database:
        host, actual_port, data_directory, branch = database.execute(
            "SELECT host(inet_server_addr()),inet_server_port(),"
            "current_setting('data_directory'),current_setting('neon.branch_id',true)"
        ).fetchone()
        if host != "127.0.0.1" or actual_port != port or branch or not data_directory:
            raise AssertionError("The integration database is not the disposable local cluster")
        if database.execute(
            "SELECT count(*) FROM pg_namespace WHERE nspname IN ('Learner','curriculum','enrolment')"
        ).fetchone()[0]:
            raise AssertionError("The disposable cluster was not empty before provisioning")

        database.execute('''
            CREATE SCHEMA "Learner";
            CREATE SCHEMA curriculum;
            CREATE SCHEMA enrolment;

            CREATE TABLE curriculum.modules(
                module_catalogue_id varchar(128) PRIMARY KEY,
                programme_id varchar(255), cohort_id varchar(255), group_id varchar(255),
                tutor_id varchar(255), title text NOT NULL, description text,
                quality_score integer NOT NULL DEFAULT 0,
                status varchar(32) NOT NULL DEFAULT 'active',
                created_at timestamptz NOT NULL DEFAULT now(),
                updated_at timestamptz NOT NULL DEFAULT now()
            );
            CREATE TABLE curriculum.weeks(
                id varchar(128) PRIMARY KEY,
                module_catalogue_id varchar(128), week_number integer NOT NULL DEFAULT 1,
                title text NOT NULL DEFAULT '', summary text, learning_outcomes jsonb,
                display_order integer NOT NULL DEFAULT 0,
                holiday_note_enabled boolean NOT NULL DEFAULT false,
                holiday_note text NOT NULL DEFAULT '', status varchar(32) NOT NULL DEFAULT 'active',
                copied_from_id varchar(128), created_at timestamptz NOT NULL DEFAULT now(),
                updated_at timestamptz NOT NULL DEFAULT now()
            );
            CREATE TABLE curriculum.components(
                id varchar(128) PRIMARY KEY, week_id varchar(128) NOT NULL,
                module_catalogue_id varchar(128) NOT NULL, type varchar(64) NOT NULL,
                title text NOT NULL DEFAULT '', description text,
                expected_otjh numeric(8,2) NOT NULL DEFAULT 0,
                points integer NOT NULL DEFAULT 0,
                reflection_required boolean NOT NULL DEFAULT false,
                workplace_evidence_required boolean NOT NULL DEFAULT false,
                tutor_validation_required boolean NOT NULL DEFAULT false,
                coach_validation_required boolean NOT NULL DEFAULT false,
                display_order integer NOT NULL DEFAULT 0, settings_json jsonb,
                "Reflection_Question" text, live_sessions_link text,
                status varchar(32) NOT NULL DEFAULT 'active', copied_from_id varchar(128),
                created_at timestamptz NOT NULL DEFAULT now(),
                updated_at timestamptz NOT NULL DEFAULT now()
            );

            CREATE TABLE "Learner".learners(
                id bigint PRIMARY KEY, enrolment_id bigint UNIQUE
            );
            CREATE TABLE "Learner".learner_training_plan_modules(
                id bigserial PRIMARY KEY,
                learner_id bigint NOT NULL REFERENCES "Learner".learners(id) ON DELETE CASCADE,
                position integer NOT NULL CHECK(position > 0),
                curriculum_module_id varchar(128) REFERENCES curriculum.modules(module_catalogue_id) ON DELETE RESTRICT,
                UNIQUE(learner_id, position), UNIQUE(learner_id, curriculum_module_id)
            );
            CREATE TABLE "Learner".learner_training_plan_weeks(
                id bigserial PRIMARY KEY,
                plan_module_id bigint NOT NULL REFERENCES "Learner".learner_training_plan_modules(id) ON DELETE CASCADE,
                position integer NOT NULL CHECK(position > 0),
                curriculum_week_id varchar(128) NOT NULL REFERENCES curriculum.weeks(id) ON DELETE RESTRICT,
                UNIQUE(plan_module_id, position), UNIQUE(plan_module_id, curriculum_week_id)
            );
            CREATE TABLE "Learner".learner_training_plan_components(
                id bigserial PRIMARY KEY,
                plan_week_id bigint NOT NULL REFERENCES "Learner".learner_training_plan_weeks(id) ON DELETE CASCADE,
                position integer NOT NULL CHECK(position > 0),
                curriculum_component_id varchar(128) REFERENCES curriculum.components(id) ON DELETE RESTRICT,
                UNIQUE(plan_week_id, position), UNIQUE(plan_week_id, curriculum_component_id)
            );
            CREATE TABLE "Learner".learner_progress_entries(
                id bigserial PRIMARY KEY, learner_id bigint NOT NULL,
                plan_component_id bigint REFERENCES "Learner".learner_training_plan_components(id) ON DELETE SET NULL
            );
            CREATE TABLE "Learner".learner_free_courses(
                id bigserial PRIMARY KEY, learner_id bigint NOT NULL REFERENCES "Learner".learners(id) ON DELETE CASCADE,
                position integer NOT NULL, free_course_ref text NOT NULL,
                UNIQUE(learner_id, position), UNIQUE(learner_id, free_course_ref)
            );

            INSERT INTO curriculum.modules(module_catalogue_id,title,status) VALUES
                ('MOD-A','Module A','active'),('MOD-B','Module B','active'),
                ('MOD-INACTIVE','Inactive history','inactive');
            INSERT INTO curriculum.weeks(id,module_catalogue_id,week_number,title,display_order,status) VALUES
                ('W-A','MOD-A',1,'Week A',1,'active'),
                ('W-B','MOD-B',1,'Week B',1,'active'),
                ('W-INACTIVE','MOD-INACTIVE',1,'Historical week',1,'inactive');
            INSERT INTO curriculum.components(id,week_id,module_catalogue_id,type,title,display_order,status) VALUES
                ('C-A','W-A','MOD-A','reading','Component A',1,'active'),
                ('C-B','W-B','MOD-B','reading','Component B',1,'active'),
                ('C-INACTIVE','W-INACTIVE','MOD-INACTIVE','reading','Historical component',1,'inactive');
            INSERT INTO "Learner".learners(id,enrolment_id) VALUES
                (1,101),(2,102),(3,103),(4,104),(5,105),(6,106),(7,107),(8,108),
                (9,109),(10,110),(11,111),(12,112);
            INSERT INTO "Learner".learner_free_courses(learner_id,position,free_course_ref)
                VALUES (7,1,'FREE-KEEP');
        ''')

    auth = TrainingPlanAuthorization.for_staff()

    def tree(module="MOD-A", week="W-A", component="C-A"):
        return [{
            "moduleId": module,
            "weeks": [{"weekId": week, "components": [{"componentId": component}]}],
        }]

    class CanonicalWriterPostgresIntegration(unittest.TestCase):
        def test_outer_transaction_rollback(self):
            with self.assertRaisesRegex(RuntimeError, "synthetic outer failure"):
                with transaction.atomic(using="enrolment"):
                    reconcile_training_plan(1, tree(), authorization=auth)
                    raise RuntimeError("synthetic outer failure")
            self.assertEqual(training_plan_snapshot(1, using="enrolment").plan, ())

        def test_stale_version_rejected_without_partial_write(self):
            initial = training_plan_snapshot(2, using="enrolment")
            first = reconcile_training_plan(
                2, tree(), authorization=auth,
                expected_version=initial.plan_version, using="enrolment",
            )
            with self.assertRaises(TrainingPlanVersionConflict):
                reconcile_training_plan(
                    2, tree("MOD-B", "W-B", "C-B"), authorization=auth,
                    expected_version=initial.plan_version, using="enrolment",
                )
            self.assertEqual(training_plan_snapshot(2, using="enrolment").plan_version,
                             first.plan_version)

        def test_concurrent_mutations_yield_one_success_and_one_conflict(self):
            initial = training_plan_snapshot(3, using="enrolment")
            barrier = threading.Barrier(2)
            outcomes = []
            lock = threading.Lock()

            def write(payload):
                close_old_connections()
                try:
                    barrier.wait(timeout=10)
                    reconcile_training_plan(
                        3, payload, authorization=auth,
                        expected_version=initial.plan_version, using="enrolment",
                    )
                    outcome = "success"
                except TrainingPlanVersionConflict:
                    outcome = "stale"
                finally:
                    close_old_connections()
                with lock:
                    outcomes.append(outcome)

            workers = [
                threading.Thread(target=write, args=(tree(),)),
                threading.Thread(target=write, args=(tree("MOD-B", "W-B", "C-B"),)),
            ]
            for worker in workers:
                worker.start()
            for worker in workers:
                worker.join(timeout=20)
            self.assertTrue(all(not worker.is_alive() for worker in workers))
            self.assertCountEqual(outcomes, ["success", "stale"])

        def test_projection_failure_rolls_back_canonical_mutation(self):
            source = SimpleNamespace(pk=104)
            profile = SimpleNamespace(id=4)
            with patch.object(learning_plan, "_canonical_profile_for", return_value=profile), \
                    patch.object(learning_plan, "_requested_canonical_plan", return_value=tree()), \
                    patch.object(learning_plan, "_compatibility_projection", return_value=[]), \
                    patch.object(
                        learning_plan,
                        "_write_compatibility_projection",
                        side_effect=TrainingPlanConflict(
                            "compatibility_projection_not_saved", "synthetic projection failure"
                        ),
                    ):
                with self.assertRaises(TrainingPlanConflict):
                    learning_plan.reconcile_canonical_module_selection(
                        source, ["MOD-A"], authorization=auth,
                    )
            self.assertEqual(training_plan_snapshot(4, using="enrolment").plan, ())

        def test_historical_progress_blocks_removal_and_preserves_link(self):
            created = reconcile_training_plan(5, tree(), authorization=auth, using="enrolment")
            component_id = created.plan[0]["weeks"][0]["components"][0]["id"]
            with connections["enrolment"].cursor() as cursor:
                cursor.execute(
                    'INSERT INTO "Learner".learner_progress_entries(learner_id,plan_component_id) VALUES (%s,%s)',
                    [5, component_id],
                )
            with self.assertRaises(TrainingPlanDependencyConflict):
                reconcile_training_plan(5, [], authorization=auth, using="enrolment")
            with connections["enrolment"].cursor() as cursor:
                cursor.execute(
                    'SELECT plan_component_id FROM "Learner".learner_progress_entries WHERE learner_id=5'
                )
                self.assertEqual(cursor.fetchone(), (component_id,))

        def test_inactive_historical_assignment_is_preserved_exactly(self):
            payload = tree("MOD-INACTIVE", "W-INACTIVE", "C-INACTIVE")
            created = reconcile_training_plan(6, payload, authorization=auth, using="enrolment")
            repeated = reconcile_training_plan(
                6, payload, authorization=auth,
                expected_version=created.plan_version, reorder=True, using="enrolment",
            )
            self.assertFalse(repeated.changed)
            self.assertEqual(repeated.plan_version, created.plan_version)

        def test_empty_plan_and_free_course_isolation(self):
            created = reconcile_training_plan(7, tree(), authorization=auth, using="enrolment")
            emptied = reconcile_training_plan(
                7, [], authorization=auth,
                expected_version=created.plan_version, using="enrolment",
            )
            self.assertEqual(emptied.plan, ())
            self.assertEqual(
                list(LearnerFreeCourse._base_manager.using("enrolment")
                     .filter(learner_id=7)
                     .values_list("free_course_ref", "position")),
                [("FREE-KEEP", 1)],
            )

        def test_cross_learner_authorization_fails_closed(self):
            with self.assertRaises(TrainingPlanAuthorizationError):
                reconcile_training_plan(
                    8, tree(),
                    authorization=TrainingPlanAuthorization.for_learner(7),
                    using="enrolment",
                )
            self.assertEqual(training_plan_snapshot(8, using="enrolment").plan, ())

        def test_current_readers_share_canonical_membership_and_one_bulk_read(self):
            from django.test.utils import CaptureQueriesContext
            from learner_api.attendance_assignments import assigned_module_ids
            from learner_api.learning_plan import (
                effective_training_plan,
                install_canonical_training_plan_module_ids,
            )

            reconcile_training_plan(9, tree(), authorization=auth, using="enrolment")
            source = SimpleNamespace(
                pk=109, id=109, group_id="GROUP-WITH-PRESET",
                training_plan=[{"moduleId": "MOD-B"}], learning_plan=None,
            )
            owner = {"id": 9, "enrolment_id": 109}
            with CaptureQueriesContext(connections["enrolment"]) as queries:
                installed = install_canonical_training_plan_module_ids(source, owner)
            self.assertEqual(len(queries), 1)
            print(
                "Canonical compact membership metric:",
                f"queries={len(queries)}",
                f"database_time={queries.captured_queries[0]['time']}s",
            )
            self.assertEqual(installed, [{"moduleId": "MOD-A"}])
            self.assertEqual(assigned_module_ids(source), ["MOD-A"])
            self.assertEqual(effective_training_plan(source), [{"moduleId": "MOD-A"}])
            self.assertEqual(source.training_plan, [{"moduleId": "MOD-B"}])

        def test_caseload_bulk_projection_reads_multiple_plans_once(self):
            from django.test.utils import CaptureQueriesContext
            from learner_api.learning_plan import install_canonical_training_plan_modules_bulk

            reconcile_training_plan(12, tree(), authorization=auth, using="enrolment")
            first = SimpleNamespace(pk=112, id=112)
            empty = SimpleNamespace(pk=108, id=108)
            profiles = [
                (first, SimpleNamespace(pk=12, enrolment_id=112,
                                        _state=SimpleNamespace(db="enrolment"))),
                (empty, SimpleNamespace(pk=8, enrolment_id=108,
                                        _state=SimpleNamespace(db="enrolment"))),
            ]
            with CaptureQueriesContext(connections["enrolment"]) as queries:
                installed = install_canonical_training_plan_modules_bulk(profiles)
            self.assertEqual(len(queries), 1)
            self.assertEqual([row["moduleId"] for row in installed[12]], ["MOD-A"])
            self.assertEqual(installed[8], [])
            self.assertEqual(empty._canonical_training_plan, [])
            print(
                "Canonical caseload projection metric:",
                f"learners={len(profiles)}",
                f"queries={len(queries)}",
                f"database_time={queries.captured_queries[0]['time']}s",
            )

        def test_explicit_empty_reader_never_refills_from_legacy_or_preset(self):
            from learner_api.attendance_assignments import assigned_module_ids
            from learner_api.learning_plan import (
                effective_training_plan,
                install_canonical_training_plan_module_ids,
            )

            source = SimpleNamespace(
                pk=110, id=110, group_id="GROUP-WITH-PRESET",
                training_plan=[{"moduleId": "MOD-B"}], learning_plan=None,
            )
            install_canonical_training_plan_module_ids(
                source, {"id": 10, "enrolment_id": 110}
            )
            self.assertEqual(assigned_module_ids(source), [])
            self.assertEqual(effective_training_plan(source, {"GROUP-WITH-PRESET": ["MOD-A"]}), [])

        def test_inactive_assignment_is_read_and_identity_mismatch_fails_closed(self):
            from learner_api.learning_plan import install_canonical_training_plan_module_ids

            reconcile_training_plan(
                11, tree("MOD-INACTIVE", "W-INACTIVE", "C-INACTIVE"),
                authorization=auth, using="enrolment",
            )
            source = SimpleNamespace(pk=111, id=111)
            self.assertEqual(
                install_canonical_training_plan_module_ids(
                    source, {"id": 11, "enrolment_id": 111}
                ),
                [{"moduleId": "MOD-INACTIVE"}],
            )
            with self.assertRaisesRegex(ValueError, "does not own"):
                install_canonical_training_plan_module_ids(
                    SimpleNamespace(pk=112, id=112),
                    {"id": 12, "enrolment_id": 999},
                )

    print(
        "Verified disposable PostgreSQL isolation:",
        f"127.0.0.1:{port}",
        f"data_directory={data_directory}",
        "neon_branch_id=<empty>",
    )
    result = unittest.TextTestRunner(verbosity=2).run(
        unittest.defaultTestLoader.loadTestsFromTestCase(
            CanonicalWriterPostgresIntegration
        )
    )
    return result.wasSuccessful()


def main():
    from scripts import test_source_activity_ksbs_postgres as isolated

    isolated.run = run
    return isolated.main()


if __name__ == "__main__":
    raise SystemExit(main())
