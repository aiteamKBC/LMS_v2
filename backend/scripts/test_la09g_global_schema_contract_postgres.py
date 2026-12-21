"""Execute repaired cross-domain SQL on disposable canonical PostgreSQL.

The fixture deliberately omits every removed Curriculum relation and copied
authoring column. This is a SQL compilation/behaviour gate: it imports the
statements used by routed readers and the transcript recovery command, executes
them unchanged, and includes negative controls that must raise PostgreSQL
undefined-object errors.
"""
from __future__ import annotations

import os
import re
import shutil
import socket
import subprocess
import sys
import uuid
from datetime import date, datetime, timezone
from pathlib import Path

import psycopg

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
sys.path.insert(0, str(BACKEND))

DDL = r"""
CREATE SCHEMA curriculum;
CREATE TABLE curriculum.programmes (
  programme_id text PRIMARY KEY,name text,status text,standard_ref text,standard_version text);
CREATE TABLE curriculum.cohorts (
  cohort_id text PRIMARY KEY,cohort_name text,programme_id text,status text);
CREATE TABLE curriculum.groups (
  group_id text PRIMARY KEY,group_name text,cohort_id text,programme_id text,status text);
CREATE TABLE curriculum.modules (
  module_catalogue_id text PRIMARY KEY,programme_id text,cohort_id text,group_id text,tutor_id text,
  title text,start_date date,end_date date,status text,updated_at timestamptz,created_at timestamptz);
CREATE TABLE curriculum.weeks (
  id text PRIMARY KEY,module_catalogue_id text,week_number integer,title text,status text);
CREATE TABLE curriculum.components (
  id text PRIMARY KEY,module_catalogue_id text,week_id text,type text,title text,
  settings_json jsonb,display_order integer,status text);
CREATE TABLE curriculum.live_sessions (
  id text PRIMARY KEY,module_catalogue_id text,status text,join_url text,start_datetime timestamptz);
CREATE TABLE curriculum.live_session_occurrences (
  id text PRIMARY KEY,live_session_id text,scheduled_start timestamptz,scheduled_end timestamptz,
  session_number integer,status text,join_url text,online_meeting_id text);
CREATE TABLE curriculum.live_session_artifacts (
  id text PRIMARY KEY,occurrence_id text,artifact_type text,graph_artifact_id text,
  created_datetime timestamptz,end_datetime timestamptz);
CREATE TABLE curriculum.session_result_archive (
  artifact_id text,occurrence_id text,status text,transcript_text text,container text,blob_name text);
CREATE TABLE curriculum.quizzes (id bigint PRIMARY KEY,week_id text);
CREATE TABLE curriculum.quiz_component_links (quiz_id bigint,component_id text);
CREATE TABLE curriculum.quiz_course_links (quiz_id bigint,module_catalogue_id text);
CREATE TABLE curriculum.week_template_components (settings_json jsonb);
CREATE TABLE curriculum.ksb_standard_definitions (
  id bigint PRIMARY KEY,standard_ref text,standard_version text,ksb_code text,ksb_description text,status text);
CREATE TABLE curriculum.ksb_component_mappings (
  id text PRIMARY KEY,component_id text,standard_ksb_id bigint,status text);
"""

FIXTURE = r"""
INSERT INTO curriculum.programmes VALUES
 ('p1','Canonical programme','active','ST1','1.0'),('p2','Inactive programme','inactive','ST1','1.0');
INSERT INTO curriculum.cohorts VALUES
 ('co1','Canonical cohort','p1','active'),('co2','Inactive cohort','p2','inactive');
INSERT INTO curriculum.groups VALUES
 ('g1','Canonical group','co1','p1','active'),('g2','Inactive group','co2','p2','inactive');
INSERT INTO curriculum.modules VALUES
 ('m1','p1','co1','g1','t1','Canonical module','2026-01-01','2026-12-31','active',now(),now()),
 ('m2','p2','co2','g2','t2','Inactive module','2026-01-01','2026-12-31','inactive',now(),now());
INSERT INTO curriculum.weeks VALUES ('w1','m1',1,'Week one','active'),('w2','m1',2,'Hidden','inactive');
INSERT INTO curriculum.components VALUES
 ('c1','m1','w1','live_session','Live','{"linkedQuizId":"1"}',1,'active'),
 ('c2','m1','w2','live_session','Hidden','{"linkedQuizId":"99"}',2,'inactive');
INSERT INTO curriculum.live_sessions VALUES
 ('s1','m1','active','https://teams.invalid/join','2026-10-01 09:00+00');
INSERT INTO curriculum.live_session_occurrences VALUES
 ('o1','s1','2026-10-01 09:00+00','2026-10-01 10:00+00',1,'active',
  'https://teams.invalid/join','meeting-1');
INSERT INTO curriculum.live_session_artifacts VALUES
 ('recording-1','o1','recording','graph-recording','2026-10-01 09:00+00','2026-10-01 10:00+00'),
 ('transcript-1','o1','transcript','graph-transcript','2026-10-01 09:00+00','2026-10-01 10:00+00');
INSERT INTO curriculum.session_result_archive VALUES
 ('transcript-1','o1','missing','','','');
INSERT INTO curriculum.quizzes VALUES (4,'w1');
INSERT INTO curriculum.quiz_component_links VALUES (2,'c1');
INSERT INTO curriculum.quiz_course_links VALUES (3,'m1');
INSERT INTO curriculum.week_template_components VALUES ('{"linkedQuizId":"5"}');
INSERT INTO curriculum.ksb_standard_definitions VALUES (1,'ST1','1.0','K1','Knowledge','active');
INSERT INTO curriculum.ksb_component_mappings VALUES ('map1','c1',1,'active');
"""

FORBIDDEN = (
    re.compile(r"curriculum\.(?:ksb_mappings|ksb_profiles|standard_ksbs)\b", re.I),
    # ``c`` is also the canonical cohorts alias in the Engagement statements,
    # where ``c.cohort_name`` is a real physical column.  The disposable schema
    # execution below remains authoritative for relation-specific omissions.
    re.compile(r"\b(?:m|w|mam)\.(?:deleted_at|is_programme_deleted|library_state|programme_name|cohort_name|group_name|tutor_name)\b", re.I),
    re.compile(r"\bc\.(?:deleted_at|is_programme_deleted|library_state|programme_name|group_name|tutor_name)\b", re.I),
)


def main() -> int:
    binaries = Path(os.environ.get("LMS_TEST_PG_BIN") or os.environ.get("POSTGRES_BIN") or
                    "C:/Program Files/PostgreSQL/18/bin")
    initdb, pg_ctl = binaries / "initdb.exe", binaries / "pg_ctl.exe"
    if not initdb.is_file() or not pg_ctl.is_file():
        raise RuntimeError("Set LMS_TEST_PG_BIN to a local PostgreSQL bin directory")

    qa_root = (ROOT / ".qa-tmp").resolve()
    run_root = (qa_root / f"la09g-schema-{uuid.uuid4().hex[:8]}").resolve()
    if not run_root.is_relative_to(qa_root):
        raise RuntimeError("Disposable cluster escaped the workspace QA directory")
    data = run_root / "data"
    run_root.mkdir(parents=True)
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]

    def control(executable: Path, arguments: list[str]) -> None:
        with (run_root / f"{executable.stem}.log").open("ab") as output:
            result = subprocess.run(
                [str(executable), *arguments], stdin=subprocess.DEVNULL, stdout=output, stderr=output,
                check=False, timeout=45, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        if result.returncode:
            raise RuntimeError(f"{executable.stem} failed; inspect its private QA log")

    started = False
    try:
        control(initdb, ["-D", str(data), "-U", "postgres", "--auth=trust", "--encoding=UTF8", "--locale=C"])
        control(pg_ctl, ["-D", str(data), "-l", str(run_root / "server.log"), "-w", "-t", "20",
                         "-o", f"-h 127.0.0.1 -p {port}", "start"])
        started = True
        config = dict(host="127.0.0.1", port=port, dbname="postgres", user="postgres")
        with psycopg.connect(**config, autocommit=True) as db:
            identity = db.execute(
                "SELECT host(inet_server_addr()),inet_server_port(),current_database(),"
                "current_setting('data_directory'),current_setting('neon.branch_id',true)"
            ).fetchone()
            if identity[:3] != ("127.0.0.1", port, "postgres") or Path(identity[3]).resolve() != data or identity[4]:
                raise RuntimeError("Disposable PostgreSQL identity verification failed")
            db.execute(DDL)
            db.execute(FIXTURE)

            os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings_sqlite_test")
            import django
            django.setup()
            from coach_api.attendance_detail import HISTORICAL_FUTURE_SQL, PAGE_COMPONENTS_SQL
            from curriculum_api.management.commands.repair_session_transcripts import TRANSCRIPT_CANDIDATES_SQL
            from curriculum_api.tutor_video_evidence import CURRENT_RECORDING_SQL
            from engagement_api.feedback import CURRICULUM_SCOPE_SQL
            from engagement_api.module_feedback import ACTIVE_MODULES_SQL
            from engagement_api.training_plan_options import TRAINING_PLAN_OPTIONS_SQL
            from quiz_api.key_readiness import LINKED_QUIZ_IDS_SQL

            statements = (
                HISTORICAL_FUTURE_SQL, PAGE_COMPONENTS_SQL, CURRICULUM_SCOPE_SQL,
                ACTIVE_MODULES_SQL, TRAINING_PLAN_OPTIONS_SQL, LINKED_QUIZ_IDS_SQL, CURRENT_RECORDING_SQL,
                TRANSCRIPT_CANDIDATES_SQL + " ORDER BY a.created_datetime,a.id LIMIT %s",
            )
            for statement in statements:
                for forbidden in FORBIDDEN:
                    if forbidden.search(statement):
                        raise AssertionError(f"Runtime SQL retained removed schema syntax: {forbidden.pattern}")

            future = db.execute(HISTORICAL_FUTURE_SQL, [["m1"], datetime(2026, 9, 1, tzinfo=timezone.utc),
                                                        "Europe/London", [date(2026, 10, 1)]]).fetchall()
            page = db.execute(PAGE_COMPONENTS_SQL, [["m1"]]).fetchall()
            scope = db.execute(CURRICULUM_SCOPE_SQL).fetchall()
            active = db.execute(ACTIVE_MODULES_SQL).fetchall()
            plan_options = db.execute(TRAINING_PLAN_OPTIONS_SQL).fetchall()
            linked = {int(row[0]) for row in db.execute(LINKED_QUIZ_IDS_SQL).fetchall()}
            recording = db.execute(CURRENT_RECORDING_SQL,
                ["recording-1", "o1", "s1", "m1", "p1", "co1", "g1"]).fetchall()
            transcripts = db.execute(TRANSCRIPT_CANDIDATES_SQL +
                                     " ORDER BY a.created_datetime,a.id LIMIT %s", [100]).fetchall()
            if not (len(future) == len(page) == len(scope) == len(active) == len(plan_options) ==
                    len(recording) == len(transcripts) == 1):
                raise AssertionError("Canonical lifecycle/ownership fixture returned an unexpected row count")
            if linked != {1, 2, 3, 4, 5}:
                raise AssertionError(f"Quiz ownership routes changed: {linked}")

            negative_controls = (
                "SELECT deleted_at FROM curriculum.modules",
                "SELECT is_programme_deleted FROM curriculum.components",
                "SELECT programme_name FROM curriculum.modules",
                "SELECT 1 FROM curriculum.ksb_mappings",
                "SELECT 1 FROM curriculum.ksb_profiles",
                "SELECT 1 FROM curriculum.standard_ksbs",
            )
            failures = 0
            for statement in negative_controls:
                try:
                    db.execute(statement).fetchall()
                except (psycopg.errors.UndefinedColumn, psycopg.errors.UndefinedTable):
                    failures += 1
            if failures != len(negative_controls):
                raise AssertionError("A removed-object negative control unexpectedly compiled")

        print("PASS: 8/8 repaired SQL contracts; 6/6 removed-object negative controls; canonical lifecycle, "
              "quiz identity, media ownership and transcript association verified on disposable PostgreSQL.")
        return 0
    finally:
        if started:
            control(pg_ctl, ["-D", str(data), "-m", "fast", "-w", "-t", "20", "stop"])
        if run_root.is_relative_to(qa_root) and run_root.name.startswith("la09g-schema-"):
            shutil.rmtree(run_root, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
