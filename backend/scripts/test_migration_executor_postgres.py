"""Real MigrationExecutor acceptance checks on disposable PostgreSQL only.

The project owns an externally provisioned schema, so these checks deliberately
separate schema provisioning from Django's migration-history reconciliation.
They never read application settings or an existing database.
"""
from pathlib import Path
import importlib
import socket
import subprocess
import sys
import time
import unittest
import uuid

import psycopg


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

HISTORICAL_SCHEMA = """
CREATE SCHEMA curriculum;
CREATE TABLE curriculum.modules (
    module_catalogue_id varchar(128) PRIMARY KEY, source_type text, source_id text,
    title text, description text, cover_image_url text, total_otjh numeric,
    is_for_sale boolean DEFAULT false, price numeric(10,2), currency varchar(3) DEFAULT 'GBP',
    deleted_at timestamp, created_at timestamp, updated_at timestamp
);
CREATE TABLE curriculum.weeks (
    id varchar(128) PRIMARY KEY, module_catalogue_id varchar(128), week_number integer,
    title text, display_order integer, deleted_at timestamp,
    created_at timestamp, updated_at timestamp
);
CREATE TABLE curriculum.components (
    id varchar(128) PRIMARY KEY, module_catalogue_id varchar(128), week_id varchar(128),
    type varchar(64), title text, description text, expected_otjh numeric, points integer,
    reflection_required boolean, workplace_evidence_required boolean,
    tutor_validation_required boolean, display_order integer, settings_json jsonb,
    deleted_at timestamp, created_at timestamp, updated_at timestamp
);
"""

NORMALIZED_FREE_COURSE_SCHEMA = """
CREATE SCHEMA curriculum;
CREATE TABLE curriculum.free_courses (
    id varchar(128) CONSTRAINT free_programme_modules_id_not_null NOT NULL,
    course_name text CONSTRAINT free_programme_modules_title_not_null NOT NULL,
    description text,
    cover_image_url text,
    display_order integer CONSTRAINT free_programme_modules_display_order_not_null NOT NULL DEFAULT 0,
    week_count integer CONSTRAINT free_courses_week_count_not_null NOT NULL DEFAULT 0,
    component_count integer CONSTRAINT free_programme_modules_component_count_not_null NOT NULL DEFAULT 0,
    total_otjh numeric(8,2) CONSTRAINT free_programme_modules_total_otjh_not_null NOT NULL DEFAULT 0,
    created_at timestamp CONSTRAINT free_programme_modules_created_at_not_null NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at timestamp CONSTRAINT free_programme_modules_updated_at_not_null NOT NULL DEFAULT CURRENT_TIMESTAMP,
    course_type varchar(16) CONSTRAINT free_courses_course_type_not_null NOT NULL DEFAULT 'free',
    is_for_sale boolean CONSTRAINT free_courses_is_for_sale_not_null NOT NULL DEFAULT false,
    price numeric(10,2),
    currency varchar(3) CONSTRAINT free_courses_currency_not_null NOT NULL DEFAULT 'GBP',
    CONSTRAINT free_programme_modules_pkey PRIMARY KEY (id),
    CONSTRAINT free_courses_course_type_check CHECK (course_type IN ('free','apprentices')),
    CONSTRAINT free_courses_currency_check CHECK (currency = 'GBP'),
    CONSTRAINT free_courses_sale_price_check CHECK (
        (is_for_sale = false AND price IS NULL) OR
        (is_for_sale = true AND price IS NOT NULL AND price > 0 AND price <= 99999999.99)
    ),
    CONSTRAINT free_courses_display_order_uniq UNIQUE (display_order) DEFERRABLE INITIALLY DEFERRED
);
CREATE INDEX curriculum_free_courses_order_idx
    ON curriculum.free_courses (display_order, id);
CREATE TABLE curriculum.free_course_weeks (id varchar(128) PRIMARY KEY);
CREATE TABLE curriculum.free_programme_components (id varchar(128) PRIMARY KEY);
"""

NORMALIZED_LEARNER_SCHEMA = r'''
CREATE SCHEMA curriculum;
CREATE SCHEMA "Learner";
CREATE SCHEMA "Last_audit";
CREATE TABLE curriculum.modules (
    module_catalogue_id text PRIMARY KEY,source_type text,status text
);
CREATE TABLE curriculum.weeks (
    id text PRIMARY KEY,module_catalogue_id text,status text
);
CREATE TABLE curriculum.components (
    id text PRIMARY KEY,week_id text,module_catalogue_id text,
    expected_otjh numeric,status text
);
CREATE TABLE "Learner".learners (
    id bigint PRIMARY KEY,enrolment_id bigint,learner_type text,aptem_id bigint
);
CREATE TABLE "Learner".learner_training_plan_modules (
    id bigint PRIMARY KEY,learner_id bigint,curriculum_module_id text
);
CREATE TABLE "Learner".learner_training_plan_weeks (
    id bigint PRIMARY KEY,plan_module_id bigint,curriculum_week_id text
);
CREATE TABLE "Learner".learner_training_plan_components (
    id bigint PRIMARY KEY,plan_week_id bigint,curriculum_component_id text
);
CREATE TABLE curriculum.programmes (
    programme_id text PRIMARY KEY,standard_ref text,standard_version text,status text
);
CREATE TABLE curriculum.source_courses (
    id bigint PRIMARY KEY,source_course_ref text,source_system text,
    curriculum_programme_ref text,curriculum_module_ref text,deleted_at timestamptz
);
CREATE TABLE curriculum.source_activities (
    id bigint PRIMARY KEY,source_course_id bigint,source_activity_id text,
    source_system text,source_material_id bigint,source_payload jsonb,deleted_at timestamptz
);
CREATE TABLE curriculum.ksb_standard_definitions (
    id bigint PRIMARY KEY,ksb_code text,ksb_description text,ksb_type text,
    standard_ref text,standard_version text
);
CREATE TABLE curriculum.ksb_source_activity_mappings (
    id bigint PRIMARY KEY,source_activity_id bigint,standard_ksb_id bigint,
    legacy_activity_id bigint,legacy_ksb_code text,legacy_ksb_snapshot jsonb,
    mapping_status text,version bigint,created_by text,updated_by text,
    created_at timestamptz,updated_at timestamptz
);
CREATE TABLE "Learner".learner_source_course_memberships (
    id bigint PRIMARY KEY,learner_id bigint,source_course_id bigint,deleted_at timestamptz
);
CREATE TABLE "Learner".ksb_learner_activity_mappings (
    id bigint PRIMARY KEY,learner_id bigint,activity_id bigint,ksbs jsonb,
    source_preference text,source_metadata jsonb,source_kind text,version bigint,
    created_by text,updated_by text,created_at timestamptz,updated_at timestamptz
);
CREATE TABLE "Last_audit".activities (activity_id bigint PRIMARY KEY,raw jsonb);

INSERT INTO "Learner".learners VALUES (407,285,'commercial',7001);
INSERT INTO curriculum.modules VALUES
    ('MOD-1','old_lms','active'),('MOD-2','old_lms','active'),('MOD-3','old_lms','active');
INSERT INTO curriculum.weeks
SELECT 'W-'||g,CASE WHEN g<=19 THEN 'MOD-1' WHEN g<=37 THEN 'MOD-2' ELSE 'MOD-3' END,'active'
FROM generate_series(1,55) g;
INSERT INTO curriculum.components
SELECT 'C-'||g,w.id,w.module_catalogue_id,1.00,'active'
FROM generate_series(1,644) g
JOIN curriculum.weeks w ON w.id='W-'||(((g-1)%55)+1);
INSERT INTO "Learner".learner_training_plan_modules VALUES
    (1,407,'MOD-1'),(2,407,'MOD-2'),(3,407,'MOD-3');
INSERT INTO "Learner".learner_training_plan_weeks
SELECT g,CASE WHEN g<=19 THEN 1 WHEN g<=37 THEN 2 ELSE 3 END,'W-'||g
FROM generate_series(1,55) g;
INSERT INTO "Learner".learner_training_plan_components
SELECT g,((g-1)%55)+1,'C-'||g FROM generate_series(1,644) g;

INSERT INTO curriculum.programmes VALUES ('P1','ST0001','1.0','active');
INSERT INTO curriculum.source_courses VALUES
    (1,'COURSE-1','old_lms','P1','MOD-1',NULL),
    (2,'COURSE-2','old_lms','P1','MOD-2',NULL),
    (3,'COURSE-3','old_lms','P1','MOD-3',NULL);
INSERT INTO "Learner".learner_source_course_memberships VALUES
    (1,407,1,NULL),(2,407,2,NULL),(3,407,3,NULL);
INSERT INTO curriculum.source_activities VALUES
    (900,1,'ACT-1','old_lms',42,'{"activity_id":42}',NULL);
INSERT INTO curriculum.ksb_standard_definitions VALUES
    (11,'K1','Synthetic knowledge','knowledge','ST0001','1.0');
INSERT INTO curriculum.ksb_source_activity_mappings VALUES
    (21,900,11,42,'K1','{"code":"K1","description":"Historical knowledge","type":"knowledge"}',
     'verified',1,'synthetic','synthetic',CURRENT_TIMESTAMP,CURRENT_TIMESTAMP);
'''

OLD = ("curriculum_api", "0080_free_course_storage")
NEW = ("curriculum_api", "0093_baseline_independent_free_course_storage")


def suite(config):
    from django.conf import settings
    if not settings.configured:
        from django.apps import AppConfig
        database = {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": config["dbname"],
            "USER": config["user"],
            "HOST": config["host"],
            "PORT": str(config["port"]),
            "CONN_MAX_AGE": 0,
            "OPTIONS": {"connect_timeout": 5},
        }
        settings.configure(
            SECRET_KEY="synthetic-migration-executor",
            INSTALLED_APPS=[AppConfig(name, importlib.import_module(name))
                            for name in ("curriculum_api", "learner_api", "login")],
            DATABASES={"default": database, "enrolment": dict(database)},
            DEFAULT_AUTO_FIELD="django.db.models.BigAutoField",
            USE_TZ=True,
        )
        import django
        django.setup()

    from django.db import connection
    from django.db.migrations.executor import MigrationExecutor
    from django.db.migrations.loader import MigrationLoader
    from django.db.migrations.recorder import MigrationRecorder

    class MigrationExecutorPostgresTests(unittest.TestCase):
        def setUp(self):
            connection.close()
            with psycopg.connect(**config, autocommit=True) as db:
                db.execute("DROP SCHEMA IF EXISTS curriculum CASCADE")
                db.execute('DROP SCHEMA IF EXISTS "Learner" CASCADE')
                db.execute('DROP SCHEMA IF EXISTS "Last_audit" CASCADE')
                db.execute("DROP SCHEMA IF EXISTS public CASCADE")
                db.execute("CREATE SCHEMA public")
            connection.connect()

        def tearDown(self):
            connection.close()

        def executor(self, *, replacements):
            executor = MigrationExecutor(connection)
            executor.loader = MigrationLoader(connection, replace_migrations=replacements)
            executor.recorder = MigrationRecorder(connection)
            return executor

        def record_ancestors(self, executor, target):
            for app, name in executor.loader.graph.forwards_plan(target):
                if (app, name) != target:
                    executor.record_migration(app, name)
            executor.loader = MigrationLoader(
                connection, replace_migrations=executor.loader.replace_migrations
            )

        def assert_no_retired_bridge(self):
            with connection.cursor() as cursor:
                cursor.execute("""SELECT count(*) FROM information_schema.columns
                    WHERE table_schema='curriculum' AND column_name IN
                    ('module_catalogue_id','authoring_week_id','authoring_component_id',
                     'content_ref','authoring_data','storage_version','week_title')
                    AND table_name IN
                    ('free_courses','free_course_weeks','free_programme_components')""")
                columns = cursor.fetchone()[0]
                cursor.execute("""SELECT count(*) FROM pg_proc p
                    JOIN pg_namespace n ON n.oid=p.pronamespace
                    WHERE n.nspname='curriculum' AND
                    (p.proname LIKE 'refresh_free_course%' OR
                     p.proname LIKE 'mirror_free_course%' OR
                     p.proname LIKE '%free_course_storage%')""")
                functions = cursor.fetchone()[0]
                cursor.execute("""SELECT count(*) FROM pg_trigger t
                    JOIN pg_class c ON c.oid=t.tgrelid
                    JOIN pg_namespace n ON n.oid=c.relnamespace
                    WHERE n.nspname='curriculum' AND NOT t.tgisinternal
                    AND t.tgname LIKE 'free_course_%'""")
                triggers = cursor.fetchone()[0]
            self.assertEqual((columns, functions, triggers), (0, 0, 0))

        def test_historical_0080_executes_through_real_executor(self):
            with connection.cursor() as cursor:
                cursor.execute(HISTORICAL_SCHEMA)
            executor = self.executor(replacements=False)
            self.record_ancestors(executor, OLD)
            executor.migrate([OLD])
            self.assertIn(OLD, executor.recorder.applied_migrations())
            with connection.cursor() as cursor:
                cursor.execute("""SELECT count(*) FROM pg_trigger t
                    JOIN pg_class c ON c.oid=t.tgrelid
                    JOIN pg_namespace n ON n.oid=c.relnamespace
                    WHERE n.nspname='curriculum' AND NOT t.tgisinternal
                    AND t.tgname LIKE 'free_course_%'""")
                self.assertEqual(cursor.fetchone()[0], 9)

        def test_fresh_normalized_schema_records_replacement_baseline(self):
            with connection.cursor() as cursor:
                cursor.execute(NORMALIZED_FREE_COURSE_SCHEMA)
            executor = self.executor(replacements=True)
            self.record_ancestors(executor, NEW)
            executor.migrate([NEW])
            applied = executor.recorder.applied_migrations()
            self.assertIn(OLD, applied)
            self.assertIn(NEW, applied)
            self.assert_no_retired_bridge()

        def test_existing_0080_history_is_accepted_without_replaying_bridge(self):
            with connection.cursor() as cursor:
                cursor.execute(NORMALIZED_FREE_COURSE_SCHEMA)
            executor = self.executor(replacements=True)
            self.record_ancestors(executor, NEW)
            executor.recorder.record_applied(*OLD)
            executor = self.executor(replacements=True)
            self.assertEqual(executor.migration_plan([NEW]), [])
            executor.migrate([NEW])
            self.assertIn(NEW, executor.recorder.applied_migrations())
            self.assert_no_retired_bridge()

        def test_disposable_planned_metadata_keeps_canonical_3_55_644_scope(self):
            with connection.cursor() as cursor:
                cursor.execute(NORMALIZED_LEARNER_SCHEMA)
            from learner_api.planned_module_metadata import with_legacy_targets
            subjects = [
                {"id": "legacy:COURSE-1", "moduleId": "MOD-1"},
                {"id": "legacy:COURSE-2", "moduleId": "MOD-2"},
                {"id": "legacy:COURSE-3", "moduleId": "MOD-3"},
            ]
            targets = with_legacy_targets(subjects, {})
            self.assertEqual(set(targets), {"MOD-1", "MOD-2", "MOD-3"})
            self.assertEqual(sum(row["weeks_number"] for row in targets.values()), 55)
            self.assertEqual(sum(float(row["total_otjh"]) for row in targets.values()), 644.0)
            with connection.cursor() as cursor:
                cursor.execute('''SELECT count(DISTINCT pm.id),count(DISTINCT pw.id),
                    count(DISTINCT pc.id) FROM "Learner".learner_training_plan_modules pm
                    JOIN "Learner".learner_training_plan_weeks pw ON pw.plan_module_id=pm.id
                    JOIN "Learner".learner_training_plan_components pc ON pc.plan_week_id=pw.id
                    WHERE pm.learner_id=407''')
                self.assertEqual(cursor.fetchone(), (3, 55, 644))
                cursor.execute('''SELECT count(*) FROM information_schema.columns
                    WHERE table_schema='curriculum' AND column_name IN
                    ('weeks_number','deleted_at','deleted_via_parent','total_otjh')
                    AND table_name IN ('modules','weeks','components')''')
                self.assertEqual(cursor.fetchone()[0], 0)

        def test_disposable_employer_performance_uses_canonical_ksb_projection(self):
            with connection.cursor() as cursor:
                cursor.execute(NORMALIZED_LEARNER_SCHEMA)
            from learner_api.my_learning_ksbs import read_catalogue_ksb_mappings
            actual = read_catalogue_ksb_mappings(
                {"id": 407},
                [{"source_course_ref": "COURSE-1", "source_activity_id": "ACT-1"}],
            )
            self.assertEqual(actual, {"catalogue:COURSE-1:ACT-1": {"K1"}})

    return unittest.defaultTestLoader.loadTestsFromTestCase(MigrationExecutorPostgresTests)


def main():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    name = "lms-migration-executor-" + uuid.uuid4().hex[:10]
    started = False
    try:
        subprocess.run([
            "docker", "run", "--detach", "--rm", "--name", name,
            "--publish", f"127.0.0.1:{port}:5432",
            "--env", "POSTGRES_HOST_AUTH_METHOD=trust",
            "postgres:18.3-bookworm",
        ], check=True, capture_output=True, timeout=60)
        started = True
        config = {"host": "127.0.0.1", "port": port, "user": "postgres",
                  "dbname": "postgres", "connect_timeout": 5}
        deadline = time.monotonic() + 45
        while True:
            try:
                with psycopg.connect(**config) as db:
                    host, actual_port, branch = db.execute(
                        "SELECT host(inet_server_addr()),inet_server_port(),"
                        "current_setting('neon.branch_id',true)"
                    ).fetchone()
                    assert host and actual_port == 5432 and not branch
                break
            except psycopg.OperationalError:
                if time.monotonic() >= deadline:
                    raise RuntimeError("Disposable PostgreSQL did not become ready")
                time.sleep(0.5)
        result = unittest.TextTestRunner(verbosity=2).run(suite(config))
        return 0 if result.wasSuccessful() else 1
    finally:
        if started:
            subprocess.run(["docker", "rm", "--force", name], check=True,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)


if __name__ == "__main__":
    raise SystemExit(main())
