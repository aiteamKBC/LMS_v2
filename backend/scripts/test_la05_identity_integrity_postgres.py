"""LA-05 identity regressions in a fresh loopback-only PostgreSQL cluster."""

from __future__ import annotations

import io
import os
import sys
import unittest
from pathlib import Path

import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def run(config):
    port = int(config["port"])
    local_url = f"postgresql://postgres@127.0.0.1:{port}/postgres"
    os.environ.update({
        "DJANGO_SETTINGS_MODULE": "config.settings", "DJANGO_USE_SQLITE": "false",
        "DB_POOL": "false", "DATABASE_URL": local_url, "DATABASEURL": local_url,
        "Database_url": local_url, "ENROLMENT_DATABASE_URL": local_url,
        "NEW_ENDPOINT_URL": "", "ASSISTANT_CONVERSATIONS_DATABASE_URL": "",
        "TICKETING_DATABASE_URL": "", "AUDIT_DATABASE_URL": "",
        "AUDIT_CLONE_DATABASE_URL": "", "LASR-ADUTIOD-CLNE": "",
        "KBC_ATTENDANCE_DATABASE_URL": "", "RUN_APP_ON_TEST_BRANCH": "false",
        "USE_SECURITY_TEST_BRANCH": "true",
    })

    import django
    django.setup()

    from django.conf import settings
    from django.core.management import call_command
    from login.identity import fetch_subject
    from learner_api.aptem_identity import APTEM_IDENTITY_CTES

    for alias, database in settings.DATABASES.items():
        if (not database["ENGINE"].endswith("postgresql")
                or database["HOST"] != "127.0.0.1"
                or int(database["PORT"]) != port
                or database["NAME"] != "postgres"):
            raise AssertionError(f"{alias} is not the disposable loopback PostgreSQL cluster")

    with psycopg.connect(**config, autocommit=True) as database:
        host, actual_port, data_directory, branch = database.execute(
            "SELECT host(inet_server_addr()),inet_server_port(),"
            "current_setting('data_directory'),current_setting('neon.branch_id',true)"
        ).fetchone()
        if host != "127.0.0.1" or actual_port != port or branch or not data_directory:
            raise AssertionError("The integration database is not the disposable local cluster")
        if database.execute(
            "SELECT count(*) FROM pg_namespace WHERE nspname IN ('Learner','login','enrolment')"
        ).fetchone()[0]:
            raise AssertionError("The disposable cluster was not empty before LA-05 provisioning")

        database.execute('''
            CREATE SCHEMA "Learner"; CREATE SCHEMA curriculum; CREATE SCHEMA enrolment;
            CREATE SCHEMA login; CREATE SCHEMA "LMS"; CREATE SCHEMA kbc_quality_reporting;
            CREATE TABLE curriculum.programmes(programme_id text PRIMARY KEY,name text);
            CREATE TABLE curriculum.cohorts(cohort_id text PRIMARY KEY,cohort_name text);
            CREATE TABLE curriculum.groups(group_id text PRIMARY KEY,group_name text);
            CREATE TABLE curriculum.coaches(id text PRIMARY KEY,name text,email text);
            CREATE TABLE enrolment."Organisations"(id bigint PRIMARY KEY,"Levy_payer" text);
            CREATE TABLE enrolment."Created_users"(
                id bigint PRIMARY KEY,"Email" text,"Username" text,"Preferred_name" text,
                "Learner_type" text,aptem_id text,"Employer_id" bigint,uuid uuid,
                programme_id text,cohort_id text,group_id text);
            CREATE TABLE "Learner".learners(
                id bigint PRIMARY KEY,enrolment_id bigint UNIQUE,aptem_id bigint,full_name text,
                email text,programme_status text,lifecycle_status text,programme_id text,
                cohort_id text,group_id text,coach_id text,start_date date,end_date date,
                planned_hours numeric,target_hours numeric,completed_hours numeric);
            CREATE TABLE login."Login_accounts"(
                id bigint PRIMARY KEY,"Subject_type" text,"Subject_id" bigint,"Email" text,
                "Display_name" text,"Role" text,"Password_hash" text,"Password_set_at" timestamptz,
                "Is_active" boolean,"Failed_attempts" integer,"Locked_until" timestamptz,
                "Last_login_at" timestamptz,"Last_login_ip" text,
                "Created_at" timestamptz DEFAULT now(),"Updated_at" timestamptz DEFAULT now());
            CREATE TABLE "LMS".non_active_users(
                "ID" bigint PRIMARY KEY,"FullName" text,"Email" text,"Program-Status" text,
                "Program Name" text,"Group" text,"OwnerName" text,"OwnerEmail" text,
                "Start-Date" date,"End-Date" date,"Planned" numeric,"Target" text,
                "Completed" numeric,"Levy or Not" text,components_json jsonb);
            CREATE TABLE kbc_quality_reporting.aptem_reporting_legacy_attributes(
                aptem_id bigint PRIMARY KEY,full_name text,email text,programme_status text,
                programme_name text,owner_name text,owner_email text,start_date date,end_date date);

            INSERT INTO enrolment."Created_users" VALUES
                (275,'owner540@example.test','Owner 540',NULL,'commercial','5400',NULL,gen_random_uuid(),NULL,NULL,NULL),
                (1502,'owner584@example.test','Owner 584',NULL,'apprenticeship','5840',NULL,gen_random_uuid(),NULL,NULL,NULL),
                (900,'current@example.test','Current',NULL,'commercial','100',NULL,gen_random_uuid(),NULL,NULL,NULL);
            INSERT INTO "Learner".learners(id,enrolment_id,aptem_id,full_name,email,programme_status,lifecycle_status)
            VALUES (361,275,5400,'Owner 540','owner540@example.test','Active','active'),
                   (1220,1502,5840,'Owner 584','owner584@example.test','Active','active'),
                   (901,900,100,'Current','current@example.test','Active','active');
            INSERT INTO login."Login_accounts" VALUES
                (540,'learner',275,'stale540@example.test','Owner 540','learner','',NULL,true,0,NULL,NULL,NULL,now(),now()),
                (584,'learner',1502,'stale584@example.test','Owner 584','learner','',NULL,true,0,NULL,NULL,NULL,now(),now()),
                (257,'learner',999999,'orphan@example.test','Orphan','learner','',NULL,true,0,NULL,NULL,NULL,now(),now());
            INSERT INTO "LMS".non_active_users VALUES
                (200,'Historical 200','h200@example.test','Completed','Old programme','Old group',
                 'Old coach','coach@example.test','2020-01-01','2021-01-01',100,'90',80,'Levy','[]'),
                (100,'Stale current copy','stale@example.test','Completed','Old programme',NULL,NULL,NULL,
                 NULL,NULL,NULL,NULL,NULL,NULL,'[]');
            INSERT INTO kbc_quality_reporting.aptem_reporting_legacy_attributes VALUES
                (200,'Reporting 200','reporting200@example.test','Completed','Reporting programme',
                 'Reporting coach','reporting@example.test','2020-01-01','2021-01-01'),
                (300,'Historical 300','h300@example.test','Completed','Old programme',NULL,NULL,NULL,NULL),
                (100,'Stale current report','stale2@example.test','Completed','Old programme',NULL,NULL,NULL,NULL);
        ''')

        class La05PostgresTests(unittest.TestCase):
            def test_historical_identity_projection_uses_preserved_sources(self):
                rows = database.execute(
                    "WITH " + APTEM_IDENTITY_CTES
                    + " SELECT aptem_id,source_kind,full_name FROM aptem_identity ORDER BY aptem_id"
                ).fetchall()
                self.assertEqual(rows, [
                    (100, 'current', 'Current'),
                    (200, 'historical', 'Historical 200'),
                    (300, 'historical', 'Historical 300'),
                    (5400, 'current', 'Owner 540'),
                    (5840, 'current', 'Owner 584'),
                ])

            def test_email_sync_is_dry_run_by_default_then_application_managed(self):
                output = io.StringIO()
                call_command(
                    'sync_learner_account_email', '--account-id', '540',
                    '--account-id', '584', stdout=output,
                )
                before = database.execute(
                    'SELECT id,"Email" FROM login."Login_accounts" WHERE id IN (540,584) ORDER BY id'
                ).fetchall()
                self.assertEqual(before, [(540, 'stale540@example.test'), (584, 'stale584@example.test')])
                call_command(
                    'sync_learner_account_email', '--account-id', '540',
                    '--account-id', '584', '--apply', stdout=io.StringIO(),
                )
                after = database.execute(
                    'SELECT id,"Email" FROM login."Login_accounts" WHERE id IN (540,584) ORDER BY id'
                ).fetchall()
                self.assertEqual(after, [(540, 'owner540@example.test'), (584, 'owner584@example.test')])

            def test_orphan_ownership_fails_closed_without_touching_row(self):
                self.assertIsNone(fetch_subject('learner', 999999))
                self.assertIsNotNone(fetch_subject('learner', 275))
                self.assertEqual(database.execute(
                    'SELECT "Is_active" FROM login."Login_accounts" WHERE id=257'
                ).fetchone(), (True,))

        print(
            'Verified disposable PostgreSQL isolation:', f'127.0.0.1:{port}',
            f'data_directory={data_directory}', 'neon_branch_id=<empty>',
        )
        return unittest.TextTestRunner(verbosity=2).run(
            unittest.defaultTestLoader.loadTestsFromTestCase(La05PostgresTests)
        ).wasSuccessful()


def main():
    from scripts import test_source_activity_ksbs_postgres as isolated
    isolated.run = run
    return isolated.main()


if __name__ == '__main__':
    raise SystemExit(main())
