"""Real-SQL LA-04 checks in a disposable loopback PostgreSQL cluster."""
from __future__ import annotations

import os
import sys
import time
import unittest
from pathlib import Path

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
    from login.platform_admin import (
        CANONICAL_ACTIVE_LEARNER_PREDICATE,
        CANONICAL_DELIVERY_COUNTS_SQL,
        DRILL_METRICS,
        _drill_count_sql,
        _drill_rows_sql,
    )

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
        database.execute('''
            CREATE SCHEMA "Learner";
            CREATE TABLE "Learner".learners(
                id bigint PRIMARY KEY,
                enrolment_id bigint UNIQUE,
                full_name text,
                email text,
                learner_type text,
                lifecycle_status text,
                programme_status text,
                programme_id text,
                cohort_id text,
                group_id text
            );
            INSERT INTO "Learner".learners
                (id,enrolment_id,full_name,email,learner_type,lifecycle_status,programme_status)
            VALUES
                (1,101,'Active','active@example.test','apprenticeship','active','Active'),
                (2,102,'Delivery','delivery@example.test','apprenticeship','delivery','Delivery'),
                (3,103,'Onboarding','onboarding@example.test','apprenticeship','onboarding','Onboarding'),
                (4,104,'Withdrawn','withdrawn@example.test','commercial','withdrawn','Withdrawn'),
                (5,105,'On break','break@example.test','commercial','on break','On Break'),
                (6,106,'Completed','completed@example.test','commercial','completed','Completed'),
                (7,107,'Null','null@example.test','commercial',NULL,NULL),
                (8,108,'Blank','blank@example.test','commercial','',''),
                (9,109,'Lifecycle conflict','conflict-a@example.test','commercial','active','Delivery'),
                (10,110,'Programme conflict','conflict-b@example.test','commercial','delivery','Active'),
                (11,111,'Missing programme','missing-programme@example.test','commercial','active',NULL),
                (12,112,'Missing lifecycle','missing-lifecycle@example.test','commercial',NULL,'Active'),
                (13,113,'Trimmed active','trimmed@example.test','commercial',' ACTIVE ',' active ');
        ''')

        class CanonicalAdminSqlTests(unittest.TestCase):
            def test_removed_relations_are_absent(self):
                relations = database.execute('''SELECT
                    to_regclass('"Learner"."Active_users"'),
                    to_regclass('"Learner"."Unactive_users"'),
                    to_regclass('"Learner"."Absence"'),
                    to_regclass('"Learner"."Aptem_users"')''').fetchone()
                self.assertEqual(relations, (None, None, None, None))

            def test_overview_and_drill_counts_agree_for_every_supported_state(self):
                started = time.perf_counter()
                active, inactive = database.execute(CANONICAL_DELIVERY_COUNTS_SQL).fetchone()
                elapsed = time.perf_counter() - started
                self.assertEqual((active, inactive), (3, 10))
                classifications = dict(database.execute(f'''SELECT id,
                    ({CANONICAL_ACTIVE_LEARNER_PREDICATE}) AS is_active
                    FROM "Learner".learners ORDER BY id''').fetchall())
                self.assertEqual(
                    classifications,
                    {1: True, 2: True, 3: False, 4: False, 5: False, 6: False,
                     7: False, 8: False, 9: False, 10: False, 11: False,
                     12: False, 13: True},
                )
                for metric, expected in (
                    ("delivery.activeLearners", active),
                    ("delivery.inactiveLearners", inactive),
                ):
                    spec = DRILL_METRICS[metric]
                    count = database.execute(_drill_count_sql(spec)).fetchone()[0]
                    rows = database.execute(_drill_rows_sql(spec, 100)).fetchall()
                    self.assertEqual(count, expected)
                    self.assertEqual(len(rows), expected)
                print(
                    "Canonical admin delivery metric:",
                    f"queries=3 active={active} inactive={inactive}",
                    f"overview_time={elapsed:.6f}s",
                )

            def test_queries_plan_without_removed_relations(self):
                plan = "\n".join(
                    row[0] for row in database.execute(
                        "EXPLAIN (COSTS OFF) " + CANONICAL_DELIVERY_COUNTS_SQL
                    ).fetchall()
                )
                self.assertIn("learners", plan)
                self.assertNotIn("Active_users", plan)
                self.assertNotIn("Unactive_users", plan)

        print(
            "Verified disposable PostgreSQL isolation:",
            f"127.0.0.1:{port}",
            f"data_directory={data_directory}",
            "neon_branch_id=<empty>",
        )
        result = unittest.TextTestRunner(verbosity=2).run(
            unittest.defaultTestLoader.loadTestsFromTestCase(CanonicalAdminSqlTests)
        )
        return result.wasSuccessful()


def main():
    from scripts import test_source_activity_ksbs_postgres as isolated
    isolated.run = run
    return isolated.main()


if __name__ == "__main__":
    raise SystemExit(main())
