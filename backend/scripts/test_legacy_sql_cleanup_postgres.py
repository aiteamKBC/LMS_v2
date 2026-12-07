"""Focused regressions in a disposable, loopback-only PostgreSQL container.

No application database settings, migrations, credentials, or external services
are used. The container is created for this process and removed in ``finally``.
"""
from pathlib import Path
from datetime import datetime, timezone
import json
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
from unittest.mock import patch

import psycopg
from psycopg.rows import dict_row


ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
BRIDGE_SQL = (BACKEND / "curriculum_api/catalogue/infrastructure/free_course_storage.sql").read_text(
    encoding="utf-8"
)
sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(BACKEND / "scripts"))
import audit_legacy_progress as progress_audit
import restore_legacy_course_components as component_recovery

COMPONENT_SNAPSHOT_SQL = progress_audit.COMPONENT_SNAPSHOT_SQL
MODULE_SNAPSHOT_SQL = progress_audit.MODULE_SNAPSHOT_SQL


NORMALIZED_SCHEMA = """
CREATE SCHEMA curriculum;
CREATE TABLE curriculum.modules (
    module_catalogue_id text PRIMARY KEY, title text, status text
);
CREATE TABLE curriculum.weeks (
    id text PRIMARY KEY, module_catalogue_id text, status text
);
CREATE TABLE curriculum.components (
    id text PRIMARY KEY, module_catalogue_id text, week_id text, title text,
    type text, status text, settings_json jsonb
);
CREATE TABLE curriculum.quiz_component_links (
    id bigint PRIMARY KEY, component_id text, quiz_id bigint
);
CREATE TABLE curriculum.free_courses (
    id text PRIMARY KEY, course_name text NOT NULL, status text
);
CREATE TABLE curriculum.free_course_weeks (
    id text PRIMARY KEY, course_id text NOT NULL, title text, status text
);
CREATE TABLE curriculum.free_programme_components (
    id text PRIMARY KEY, free_module_id text NOT NULL, title text, status text
);
"""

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

RECOVERY_SCHEMA = r'''
CREATE SCHEMA curriculum;
CREATE SCHEMA "MBA";
CREATE SCHEMA "Learner";
CREATE TABLE curriculum.modules (
    module_catalogue_id text PRIMARY KEY,title text,programme_name text,
    programme_id text,source_id text,status text
);
CREATE TABLE curriculum.weeks (
    id text PRIMARY KEY,module_catalogue_id text,week_number integer,
    display_order integer,title text,status text
);
CREATE TABLE curriculum.components (
    id text PRIMARY KEY,week_id text,module_catalogue_id text,type text,title text,
    description text,expected_otjh numeric,points integer,reflection_required boolean,
    workplace_evidence_required boolean,tutor_validation_required boolean,
    display_order integer,settings_json jsonb,status text
);
CREATE TABLE curriculum.source_courses (
    id bigint PRIMARY KEY,source_system text,source_course_ref text,
    source_course_title text,curriculum_module_ref text,deleted_at timestamptz
);
CREATE TABLE curriculum.source_activities (
    id bigint PRIMARY KEY,source_course_id bigint,source_activity_id text,
    source_activity_kind text,curriculum_component_ref text,
    source_material_id bigint,deleted_at timestamptz
);
CREATE TABLE curriculum.source_materials (
    id bigserial PRIMARY KEY,source_system text,material_id bigint UNIQUE,title text,
    content_type text,source_url text,video_iframe_url text,reading_iframe_url text,
    audio_iframe_url text,payload jsonb,deleted_at timestamptz
);
CREATE TABLE curriculum.quizzes (id bigserial PRIMARY KEY);
CREATE TABLE curriculum.quiz_questions (id bigserial PRIMARY KEY);
CREATE TABLE curriculum.quiz_answers (id bigserial PRIMARY KEY);
CREATE TABLE curriculum.quiz_component_links (id bigserial PRIMARY KEY,quiz_id bigint,component_id text);
CREATE TABLE curriculum.quiz_course_links (id bigserial PRIMARY KEY,quiz_id bigint,module_catalogue_id text,week_id text);
CREATE TABLE "MBA".course_curriculum (course_id bigint PRIMARY KEY,curriculum jsonb);
CREATE TABLE "Learner".learner_progress_entries (id bigint PRIMARY KEY,learner_id bigint,note text);
CREATE TABLE "Learner".learner_activity_sources (id bigint PRIMARY KEY,learner_id bigint,note text);
CREATE TABLE "Learner".learner_activity_reporting_segments (id bigint PRIMARY KEY,learner_id bigint,note text);
CREATE TABLE "Learner".learner_journal_rows (id bigint PRIMARY KEY,canonical_learner_id bigint,note text);
CREATE TABLE "Learner".learner_source_course_memberships (
    id bigint PRIMARY KEY,learner_id bigint,source_course_id bigint,note text
);
CREATE TABLE "Learner".learner_training_plan_modules (
    id bigint PRIMARY KEY,learner_id bigint,curriculum_module_id text,module_ref text,note text
);
CREATE TABLE "Learner".activity_sync_runs (
    id bigserial PRIMARY KEY,run_key text,run_kind text,status text,dry_run boolean,
    finished_at timestamptz,source_counts jsonb,result_counts jsonb
);
INSERT INTO curriculum.modules VALUES ('MOD-1','Synthetic module','Synthetic programme','PROG-1','1','active');
INSERT INTO curriculum.source_courses VALUES (1,'old_lms','1','Synthetic course','MOD-1',NULL);
INSERT INTO curriculum.source_activities VALUES (1,1,'material:10','material',NULL,NULL,NULL);
INSERT INTO "MBA".course_curriculum VALUES (1,'{"sections":[]}'::jsonb);
INSERT INTO "Learner".learner_progress_entries VALUES (1,501,'preserve');
INSERT INTO "Learner".learner_activity_sources VALUES (2,501,'preserve');
INSERT INTO "Learner".learner_activity_reporting_segments VALUES (3,501,'preserve');
INSERT INTO "Learner".learner_journal_rows VALUES (4,501,'preserve');
INSERT INTO "Learner".learner_source_course_memberships VALUES (5,501,1,'preserve');
INSERT INTO "Learner".learner_training_plan_modules VALUES (6,501,'MOD-1','MOD-1','preserve');
'''


def regression_suite(config):
    class LegacyCleanupPostgresTests(unittest.TestCase):
        def setUp(self):
            self.db = psycopg.connect(**config, autocommit=True, row_factory=dict_row)
            self.addCleanup(self.db.close)
            self.db.execute("DROP SCHEMA IF EXISTS curriculum CASCADE")
            self.db.execute('DROP SCHEMA IF EXISTS "Learner" CASCADE')
            self.db.execute('DROP SCHEMA IF EXISTS "MBA" CASCADE')

        def test_historical_bridge_still_provisions_on_pre_cutover_shape(self):
            self.db.execute(HISTORICAL_SCHEMA)
            self.db.execute(BRIDGE_SQL)
            self.db.execute(BRIDGE_SQL)
            functions = self.db.execute("""SELECT proname FROM pg_proc p
                JOIN pg_namespace n ON n.oid=p.pronamespace
                WHERE n.nspname='curriculum' AND proname LIKE '%free_course%'
                ORDER BY proname""").fetchall()
            triggers = self.db.execute("""SELECT count(*) AS count FROM pg_trigger t
                JOIN pg_class c ON c.oid=t.tgrelid
                JOIN pg_namespace n ON n.oid=c.relnamespace
                WHERE n.nspname='curriculum' AND NOT t.tgisinternal
                  AND t.tgname LIKE 'free_course_%'""").fetchone()["count"]
            self.assertEqual(
                [row["proname"] for row in functions],
                [
                    "archive_free_course_storage",
                    "check_free_course_storage_owner",
                    "refresh_free_course",
                    "refresh_free_course_component",
                    "refresh_free_course_week",
                    "sync_free_course_price",
                    "sync_free_course_storage",
                ],
            )
            self.assertEqual(triggers, 9)

        def test_normalized_schema_is_refused_before_any_bridge_ddl(self):
            self.db.execute(NORMALIZED_SCHEMA)
            before = self.db.execute("""SELECT table_name,column_name
                FROM information_schema.columns WHERE table_schema='curriculum'
                ORDER BY table_name,column_name""").fetchall()
            with self.assertRaises(psycopg.errors.ObjectNotInPrerequisiteState) as raised:
                self.db.execute(BRIDGE_SQL)
            self.assertIn("Historical free-course bridge refused", str(raised.exception))
            after = self.db.execute("""SELECT table_name,column_name
                FROM information_schema.columns WHERE table_schema='curriculum'
                ORDER BY table_name,column_name""").fetchall()
            functions = self.db.execute("""SELECT count(*) AS count FROM pg_proc p
                JOIN pg_namespace n ON n.oid=p.pronamespace
                WHERE n.nspname='curriculum' AND
                      (p.proname LIKE 'refresh_free_course%' OR
                       p.proname LIKE '%free_course_storage%')""").fetchone()["count"]
            triggers = self.db.execute("""SELECT count(*) AS count FROM pg_trigger t
                JOIN pg_class c ON c.oid=t.tgrelid
                JOIN pg_namespace n ON n.oid=c.relnamespace
                WHERE n.nspname='curriculum' AND NOT t.tgisinternal
                  AND t.tgname LIKE 'free_course_%'""").fetchone()["count"]
            self.assertEqual(after, before)
            self.assertEqual((functions, triggers), (0, 0))

        def test_retained_auditor_queries_only_normalized_status_columns(self):
            self.db.execute(NORMALIZED_SCHEMA)
            self.db.execute("""INSERT INTO curriculum.modules VALUES
                ('ACTIVE','Active','active'),('INACTIVE','Inactive','inactive'),
                ('UNSET','Unset',NULL);
                INSERT INTO curriculum.weeks VALUES ('W1','ACTIVE','active');
                INSERT INTO curriculum.components VALUES
                ('C1','ACTIVE','W1','Current','reading','active','{}'),
                ('C2','ACTIVE','W1','Hidden','reading','inactive','{}'),
                ('C3','UNSET','W1','Unset','reading',NULL,'{}');
                INSERT INTO curriculum.quiz_component_links VALUES (1,'C1',42);""")
            modules = self.db.execute(MODULE_SNAPSHOT_SQL + " ORDER BY id").fetchall()
            components = self.db.execute(COMPONENT_SNAPSHOT_SQL + " ORDER BY c.id").fetchall()
            self.assertEqual(
                [(row["id"], row["is_current"]) for row in modules],
                [("ACTIVE", True), ("INACTIVE", False), ("UNSET", True)],
            )
            self.assertEqual(
                [(row["id"], row["is_current"], row["quiz_id"]) for row in components],
                [("C1", True, "42"), ("C2", False, None), ("C3", True, None)],
            )
            self.assertNotIn("deleted_at", MODULE_SNAPSHOT_SQL + COMPONENT_SNAPSHOT_SQL)
            self.assertNotIn("deleted_via_parent", MODULE_SNAPSHOT_SQL + COMPONENT_SNAPSHOT_SQL)

        def test_retained_auditor_rejects_stale_legacy_cache_shape(self):
            with patch.object(progress_audit, "load", return_value=[{"id": "A", "is_current": True}]):
                self.assertEqual(progress_audit.current_catalogue_rows("native-modules"), [
                    {"id": "A", "is_current": True}
                ])
            with patch.object(progress_audit, "load", return_value=[{"id": "OLD", "deleted_at": None}]):
                with self.assertRaisesRegex(ValueError, "rerun --database"):
                    progress_audit.current_catalogue_rows("native-modules")

        def test_recovery_cli_preview_apply_and_rollback_use_normalized_schema(self):
            self.db.execute(RECOVERY_SCHEMA)
            dsn = psycopg.conninfo.make_conninfo(**config)
            inventory = {
                'course_id': 1, 'title': 'Synthetic course',
                'verified_source_accounts': 1,
                'fetched_at': datetime.now(timezone.utc).isoformat(),
                'facts': {'material:10': {
                    'component_id': 10, 'component_kind': 'lesson',
                    'post_type': 'stm-lessons', 'material_type': 'video',
                    'section_id': 7, 'section_order': 1,
                    'section_title': 'Week one', 'component_order': 1,
                    'configured_duration_seconds': 1800, 'title': 'Recovered lesson',
                }},
            }
            material = {
                'material_id': 10, 'material_title': 'Recovered lesson',
                'content_type': 'video', 'iframe_url': 'https://video.invalid/10',
                'source': {'provider': 'synthetic'}, 'content_duration': {'seconds': 1800},
            }

            def invoke(directory, *arguments):
                argv = ['restore_legacy_course_components.py', '--snapshot-dir', str(directory),
                        '--module-id', 'MOD-1', *arguments]
                with patch.object(component_recovery, 'database_url', return_value=dsn), \
                     patch.object(component_recovery, 'env_values', return_value={}), \
                     patch.object(sys, 'argv', argv):
                    component_recovery.main()

            with tempfile.TemporaryDirectory(prefix='lms-recovery-pg-') as raw:
                directory = Path(raw)
                (directory / 'live-inventory.json').write_text(json.dumps(inventory), encoding='utf-8')
                (directory / 'material-10.json').write_text(json.dumps(material), encoding='utf-8')

                before = self.db.execute('''SELECT
                    (SELECT count(*) FROM curriculum.weeks),
                    (SELECT count(*) FROM curriculum.components),
                    (SELECT count(*) FROM curriculum.source_materials)''').fetchone()
                invoke(directory)
                preview = json.loads((directory / 'preview.json').read_text(encoding='utf-8'))
                self.assertFalse(preview['applied'])
                self.assertEqual((preview['new_weeks'], preview['new_components'], preview['new_materials']), (1, 1, 1))
                self.assertEqual(self.db.execute('''SELECT
                    (SELECT count(*) FROM curriculum.weeks),
                    (SELECT count(*) FROM curriculum.components),
                    (SELECT count(*) FROM curriculum.source_materials)''').fetchone(), before)

                self.db.execute('''ALTER TABLE "Learner".activity_sync_runs
                    ADD CONSTRAINT synthetic_audit_failure CHECK (status='never')''')
                with self.assertRaises(psycopg.errors.CheckViolation):
                    invoke(directory, '--apply', '--expected-target', preview['target'],
                           '--expected-fingerprint', preview['fingerprint'])
                self.assertEqual(self.db.execute('''SELECT
                    (SELECT count(*) FROM curriculum.weeks),
                    (SELECT count(*) FROM curriculum.components),
                    (SELECT count(*) FROM curriculum.source_materials)''').fetchone(), before)

                self.db.execute('''ALTER TABLE "Learner".activity_sync_runs
                    DROP CONSTRAINT synthetic_audit_failure''')
                invoke(directory, '--apply', '--expected-target', preview['target'],
                       '--expected-fingerprint', preview['fingerprint'])
                applied = json.loads((directory / 'applied.json').read_text(encoding='utf-8'))
                self.assertTrue(applied['applied'])
                self.assertTrue(applied['idempotent'])
                self.assertTrue(applied['learner_records_preserved'])
                self.assertEqual(applied['active_weeks_after'], 1)
                counts = self.db.execute('''SELECT
                    (SELECT count(*) FROM curriculum.weeks) AS weeks,
                    (SELECT count(*) FROM curriculum.components) AS components,
                    (SELECT count(*) FROM curriculum.source_materials) AS materials,
                    (SELECT count(*) FROM "Learner".activity_sync_runs) AS audit_runs''').fetchone()
                self.assertEqual(dict(counts), {
                    'weeks': 1, 'components': 1, 'materials': 1, 'audit_runs': 1,
                })
                columns = self.db.execute('''SELECT table_name,column_name FROM information_schema.columns
                    WHERE table_schema='curriculum' AND table_name IN ('modules','weeks','components')
                      AND column_name IN ('weeks_number','deleted_at','is_programme_deleted','ksb_mappings')''').fetchall()
                self.assertEqual(columns, [])

    return unittest.TextTestRunner(verbosity=2).run(
        unittest.defaultTestLoader.loadTestsFromTestCase(LegacyCleanupPostgresTests)
    ).wasSuccessful()


def main():
    if subprocess.run(
        ["docker", "version"], check=False, stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    ).returncode:
        raise RuntimeError("Docker is required for the disposable PostgreSQL regression.")
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    name = "lms-legacy-cleanup-" + uuid.uuid4().hex[:12]
    started = False
    try:
        subprocess.run([
            "docker", "run", "--detach", "--rm", "--name", name,
            "--publish", f"127.0.0.1:{port}:5432",
            "--env", "POSTGRES_HOST_AUTH_METHOD=trust",
            "--health-cmd", "pg_isready -U postgres -d postgres",
            "--health-interval", "1s", "--health-timeout", "3s",
            "--health-retries", "30", "postgres:16",
        ], check=True, capture_output=True, text=True, timeout=60)
        started = True
        published = subprocess.run(
            ["docker", "port", name, "5432/tcp"], check=True,
            capture_output=True, text=True, timeout=10,
        ).stdout.strip()
        if published != f"127.0.0.1:{port}":
            raise RuntimeError(f"Disposable PostgreSQL is not loopback-only: {published!r}")
        config = {"host": "127.0.0.1", "port": port, "user": "postgres",
                  "dbname": "postgres", "connect_timeout": 5}
        for _ in range(30):
            try:
                with psycopg.connect(**config) as db:
                    database, branch = db.execute(
                        "SELECT current_database(),current_setting('neon.branch_id',true)"
                    ).fetchone()
                    if database == "postgres" and branch is None:
                        break
            except psycopg.Error:
                pass
            time.sleep(1)
        else:
            raise RuntimeError("Disposable PostgreSQL did not become ready.")
        return int(not regression_suite(config))
    finally:
        if started:
            subprocess.run(
                ["docker", "rm", "--force", name], check=False,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )


if __name__ == "__main__":
    raise SystemExit(main())
