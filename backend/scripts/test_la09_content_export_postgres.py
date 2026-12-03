"""Execute every database-backed Content Export route on disposable PostgreSQL.

The fixture tables reproduce the installed canonical Curriculum columns used by
the readers.  Removed Curriculum columns and KSB relations are intentionally
never created, so this is a SQL compilation and contract test rather than a SQL
mock.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import socket
import subprocess
import sys
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import psycopg
from psycopg.adapt import AdaptersMap
from psycopg.rows import dict_row
from psycopg.types.json import JsonbLoader, JsonLoader

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
sys.path.insert(0, str(BACKEND))

FORBIDDEN_SQL = (
    "curriculum.ksb_mappings",
    "curriculum.ksb_profiles",
    "curriculum.standard_ksbs",
    ".deleted_at",
    ".is_programme_deleted",
    ".library_state",
    ".ksb_mappings",
    ".ksb_profile_source_id",
    "m.programme_name",
    "m.cohort_name",
    "m.group_name",
    "m.tutor_name",
    "m.calendar_policy",
    "m.module_overview",
)


DDL = r"""
CREATE SCHEMA curriculum;
CREATE TABLE curriculum.programmes (
  programme_id varchar PRIMARY KEY,name varchar,level varchar,status varchar,
  standard_ref text,standard_version text,updated_at timestamptz);
CREATE TABLE curriculum.cohorts (
  cohort_id varchar PRIMARY KEY,cohort_name varchar,programme_id varchar,status varchar,
  calendar_country_code varchar,observe_public_holidays boolean,
  weekend_days_mode varchar,weekend_days text[]);
CREATE TABLE curriculum.groups (
  group_id varchar PRIMARY KEY,group_name varchar,cohort_id varchar,programme_id varchar,status varchar);
CREATE TABLE curriculum.tutors (id varchar PRIMARY KEY,name varchar,status varchar);
CREATE TABLE curriculum.modules (
  module_catalogue_id varchar PRIMARY KEY,programme_id varchar,cohort_id varchar,group_id varchar,
  tutor_id varchar,title text,description text,status varchar,source_type varchar,source_id varchar,
  start_date date,end_date date,schedule_mode varchar,cover_image_url text,
  teams_shared_source_module_id varchar,is_for_sale boolean,price numeric,currency varchar,
  updated_at timestamp,calendar_country_code varchar,observe_public_holidays boolean,
  weekend_days_mode varchar,weekend_days text[]);
CREATE TABLE curriculum.weeks (
  id varchar PRIMARY KEY,module_catalogue_id varchar,week_number integer,title text,summary text,
  learning_outcomes jsonb,display_order integer,holiday_note_enabled boolean,holiday_note text,status varchar);
CREATE TABLE curriculum.components (
  id varchar PRIMARY KEY,module_catalogue_id varchar,week_id varchar,type varchar,title text,
  description text,display_order integer,reflection_required boolean,"Reflection_Question" text,
  workplace_evidence_required boolean,tutor_validation_required boolean,
  coach_validation_required boolean,expected_otjh numeric,settings_json jsonb,
  updated_at timestamp,status varchar);
CREATE TABLE curriculum.ksb_standard_definitions (
  id bigint PRIMARY KEY,standard_ref text,standard_version text,standard_title text,
  ksb_code text,ksb_type text,ksb_description text,status text);
CREATE TABLE curriculum.ksb_component_mappings (
  id varchar PRIMARY KEY,component_id varchar,standard_ksb_id bigint,classification varchar,
  weight numeric,weight_class varchar,source_type varchar,source_id varchar,status varchar);
CREATE TABLE curriculum.quizzes (
  id bigint PRIMARY KEY,title varchar,status varchar,duration integer,time_unit varchar,
  passing_grade integer,randomize_questions boolean,randomize_answers boolean,
  show_correct_answer boolean,retake_after_pass boolean,limit_attempts boolean,retake_points_cut integer);
CREATE TABLE curriculum.quiz_questions (
  id bigint PRIMARY KEY,quiz_id bigint,question_text text,question_type varchar,points integer,
  sort_order integer,explanation text,image_url text,is_archived boolean);
CREATE TABLE curriculum.quiz_answers (
  id bigint PRIMARY KEY,question_id bigint,answer_text text,is_correct boolean,sort_order integer);
CREATE TABLE curriculum.live_sessions (
  id varchar PRIMARY KEY,module_catalogue_id varchar,start_datetime timestamp,timezone varchar,
  duration_minutes integer,status varchar,join_url text);
CREATE TABLE curriculum.live_session_occurrences (
  id varchar PRIMARY KEY,live_session_id varchar,session_number integer,scheduled_start timestamp,
  scheduled_end timestamp,status varchar,join_url text);
CREATE TABLE curriculum.live_session_artifacts (
  id varchar PRIMARY KEY,occurrence_id varchar,artifact_type varchar,metadata jsonb,
  created_datetime timestamp,end_datetime timestamp);
CREATE TABLE curriculum.session_result_archive (
  artifact_id text,occurrence_id text,status text,container text,blob_name text);
CREATE TABLE curriculum.calendar_countries (
  country_code varchar PRIMARY KEY,country_name varchar,is_supported boolean,
  default_weekend_days text[]);
CREATE TABLE curriculum.free_course_modules (
  id varchar PRIMARY KEY,title text,private_payload text);
"""


FIXTURE = r"""
INSERT INTO curriculum.calendar_countries VALUES
 ('GB','United Kingdom',true,ARRAY['Saturday','Sunday']),
 ('US','United States',true,ARRAY['Saturday','Sunday']);
INSERT INTO curriculum.programmes VALUES
 ('p1','Canonical programme','4','active','ST123','1.0',now()),
 ('p2','Inactive programme','4','inactive','ST123','1.0',now());
INSERT INTO curriculum.cohorts VALUES
 ('co1','Canonical cohort','p1','active','GB',true,'inherit',ARRAY[]::text[]);
INSERT INTO curriculum.groups VALUES ('g1','Canonical group','co1','p1','active');
INSERT INTO curriculum.tutors VALUES ('t1','Canonical tutor','active');
INSERT INTO curriculum.modules VALUES
 ('m1','p1','co1','g1','t1','Canonical module','Current content','active','programme','source-1',
  '2026-01-01','2026-12-31','weekly','https://kentbusinesscollege.org/wp-content/uploads/cover.jpg',
  NULL,false,0,'GBP',now(),NULL,NULL,'inherit',ARRAY[]::text[]),
 ('m2','p2','co1','g1','t1','Inactive module','Hidden content','active','programme','source-2',
  '2026-01-01','2026-12-31','weekly','',NULL,false,0,'GBP',now(),NULL,NULL,'inherit',ARRAY[]::text[]);
INSERT INTO curriculum.weeks VALUES
 ('w1','m1',1,'Week one','Summary','["Outcome"]',1,false,'','active'),
 ('w-hidden','m1',2,'Hidden week','Hidden','[]',2,false,'','inactive');
INSERT INTO curriculum.components VALUES
 ('c-assignment','m1','w1','assignment','Assignment','Assignment brief',1,false,'',true,true,false,2.5,
  '{"assignmentFileUrl":"https://kentbusinesscollege.org/wp-content/uploads/brief.pdf","assignmentTopics":[{"id":"topic-1","name":"Topic","question":"Explain"}]}',now(),'active'),
 ('c-reflection','m1','w1','reflection','Reflection','Reflect',2,true,'What changed?',true,true,true,1.0,
  '{}',now(),'active'),
 ('c-quiz','m1','w1','quiz','Quiz','Knowledge check',3,false,'',false,false,false,0.5,
  '{"linkedQuizId":"1"}',now(),'active'),
 ('c-live','m1','w1','live_session','Live session','Join',4,false,'',false,false,false,1.0,
  '{"teamsOccurrenceId":"o1","teamsLiveSessionId":"s1","teamsSessionNumber":"1"}',now(),'active'),
 ('c-hidden','m1','w-hidden','reading','Hidden','Must not export',1,false,'',false,false,false,1.0,
  '{}',now(),'inactive');
INSERT INTO curriculum.ksb_standard_definitions VALUES
 (1,'ST123','1.0','Standard','K1','knowledge','Mapped knowledge','active'),
 (2,'ST123','1.0','Standard','S1','skill','Version one skill','active'),
 (3,'ST123','2.0','Standard','K9','knowledge','Wrong version','active');
INSERT INTO curriculum.ksb_component_mappings VALUES
 ('map-1','c-assignment',1,'main',1,'primary','authoring','fixture','active');
INSERT INTO curriculum.quizzes VALUES
 (1,'Canonical quiz','active',15,'minutes',70,false,false,true,true,true,0);
INSERT INTO curriculum.quiz_questions VALUES
 (11,1,'Choose','single_choice',1,1,'Because','',false);
INSERT INTO curriculum.quiz_answers VALUES
 (111,11,'Correct',true,1),(112,11,'Wrong',false,2);
INSERT INTO curriculum.live_sessions VALUES
 ('s1','m1','2026-10-01 09:00:00','Europe/London',60,'active','https://teams.microsoft.com/l/meetup-join/series');
INSERT INTO curriculum.live_session_occurrences VALUES
 ('o1','s1',1,'2026-10-01 09:00:00','2026-10-01 10:00:00','active','https://teams.microsoft.com/l/meetup-join/occurrence');
INSERT INTO curriculum.live_session_artifacts VALUES
 ('a1','o1','recording','{"callId":"call","createdDateTime":"2026-10-01T09:00:00Z","endDateTime":"2026-10-01T10:00:00Z"}',
  '2026-10-01 09:00:00','2026-10-01 10:00:00');
INSERT INTO curriculum.session_result_archive VALUES ('a1','o1','ready','recordings','a1.mp4');
INSERT INTO curriculum.free_course_modules VALUES ('free-private','Private free course','DO-NOT-EXPORT');
"""


def body(response):
    return json.loads(response.content)


def main() -> int:
    binaries = Path(os.environ.get("LMS_TEST_PG_BIN") or os.environ.get("POSTGRES_BIN") or
                    "C:/Program Files/PostgreSQL/18/bin")
    initdb, pg_ctl = binaries / "initdb.exe", binaries / "pg_ctl.exe"
    if not initdb.is_file() or not pg_ctl.is_file():
        raise RuntimeError("Set LMS_TEST_PG_BIN to a local PostgreSQL bin directory")

    qa_root = (ROOT / ".qa-tmp").resolve()
    run_root = (qa_root / f"la09-content-export-{uuid.uuid4().hex[:8]}").resolve()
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
                [str(executable), *arguments], stdin=subprocess.DEVNULL,
                stdout=output, stderr=output, check=False, timeout=45,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        if result.returncode:
            raise RuntimeError(f"{executable.stem} failed; inspect its private QA log")

    started = False
    statements: list[str] = []
    try:
        control(initdb, ["-D", str(data), "-U", "postgres", "--auth=trust", "--encoding=UTF8", "--locale=C"])
        control(pg_ctl, ["-D", str(data), "-l", str(run_root / "server.log"), "-w", "-t", "20",
                         "-o", f"-h 127.0.0.1 -p {port}", "start"])
        started = True
        with psycopg.connect(host="127.0.0.1", port=port, dbname="postgres", user="postgres", autocommit=True) as db:
            identity = db.execute(
                "SELECT host(inet_server_addr()),inet_server_port(),current_database(),"
                "current_setting('data_directory'),current_setting('neon.branch_id',true)"
            ).fetchone()
            if identity[:3] != ("127.0.0.1", port, "postgres") or Path(identity[3]).resolve() != data or identity[4]:
                raise RuntimeError("Disposable PostgreSQL identity verification failed")
            db.execute(DDL)
            db.execute(FIXTURE)
            absent = db.execute(
                """SELECT to_regclass('curriculum.ksb_mappings'),to_regclass('curriculum.ksb_profiles'),
                to_regclass('curriculum.standard_ksbs'),
                EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema='curriculum'
                  AND table_name IN ('modules','weeks','components')
                  AND column_name IN ('deleted_at','is_programme_deleted','library_state','ksb_mappings',
                    'programme_name','cohort_name','group_name','tutor_name','calendar_policy','module_overview'))"""
            ).fetchone()
            if absent != (None, None, None, False):
                raise AssertionError("Disposable schema accidentally contains a removed object")

        os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings_sqlite_test")
        import django
        django.setup()
        from content_export import content, live, meetings, selectors, views
        from django.test import RequestFactory

        @contextmanager
        def source_connection():
            context = AdaptersMap(psycopg.adapters)
            context.register_loader("json", JsonLoader)
            context.register_loader("jsonb", JsonbLoader)
            with psycopg.connect(host="127.0.0.1", port=port, dbname="postgres", user="postgres",
                                 row_factory=dict_row, context=context) as conn:
                conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
                if conn.execute("SHOW transaction_read_only").fetchone()["transaction_read_only"] != "on":
                    raise AssertionError("Application SQL connection is not read-only")

                class Reader:
                    def execute(self, sql, params=None):
                        statements.append(str(sql))
                        return conn.execute(sql, params or ())

                yield Reader()

        token = "synthetic-content-export-token-000000000000000000000000"
        env = {
            "EVIDRISE_EXPORT_ENABLED": "1",
            "EVIDRISE_EXPORT_SOURCE_ID": "la09-local",
            "EVIDRISE_EXPORT_TOKEN_SHA256": hashlib.sha256(token.encode()).hexdigest(),
            "EVIDRISE_EXPORT_MODULE_IDS": "m1,m2,m-missing",
            "EVIDRISE_EXPORT_EXPIRES_AT": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
            "EVIDRISE_EXPORT_ALL_MODULES": "0",
        }
        factory = RequestFactory()

        def get(path, *, token_value=token):
            return factory.get(path, HTTP_AUTHORIZATION="Bearer " + token_value)

        asset = content.assets_for(
            {"assignmentFileUrl": "https://kentbusinesscollege.org/wp-content/uploads/brief.pdf"},
            "assignment",
        )[0]
        with patch.dict(os.environ, env, clear=False), \
             patch.object(selectors, "source_connection", source_connection), \
             patch.object(content, "source_connection", source_connection), \
             patch.object(live, "source_connection", source_connection), \
             patch.object(meetings, "source_connection", source_connection), \
             patch.object(views, "cache", SimpleNamespace(add=lambda *args, **kwargs: True)), \
             patch.object(live, "cache", SimpleNamespace(add=lambda *args, **kwargs: True)), \
             patch("learner_api.evidence_storage.get_read_sas", return_value="https://signed.invalid/a1"):
            # V1 routed database consumers: inventory snapshot/changes, content, media.
            v1_snapshot = views.export(get("/v1/snapshot"), "snapshot")
            assert v1_snapshot.status_code == 200, body(v1_snapshot)
            snapshot_body = body(v1_snapshot)
            operations = {row["external_id"]: row["op"] for row in snapshot_body["items"]}
            assert operations == {"m-missing": "delete", "m1": "upsert", "m2": "delete"}
            v1_changes = views.export(get("/v1/changes?cursor=" + snapshot_body["changes_cursor"]), "changes")
            assert v1_changes.status_code == 200 and body(v1_changes)["items"] == []
            v1_content = views.export(get("/v1/modules/m1/content"), "content", "m1")
            assert v1_content.status_code == 200, body(v1_content)
            assert "Hidden week" not in json.dumps(body(v1_content))
            v1_media = views.export(
                get(f"/v1/modules/m1/media?component_id=c-assignment&asset_id={asset['id']}"),
                "media", "m1",
            )
            assert v1_media.status_code == 200, body(v1_media)

            # V2 routed database consumers: catalogue, outline, typed activity,
            # media ownership, delivery and recording association/grant.
            v2_catalogue = live.export(get("/v2/catalogue"), "catalogue")
            assert v2_catalogue.status_code == 200, body(v2_catalogue)
            catalogue_items = {row["id"]: row for row in body(v2_catalogue)["items"]}
            assert catalogue_items["m1"]["source_present"] is True
            assert catalogue_items["m2"]["source_present"] is False
            assert catalogue_items["m1"]["programme_name"] == "Canonical programme"
            v2_outline = live.export(get("/v2/modules/m1/outline"), "outline", "m1")
            assert v2_outline.status_code == 200, body(v2_outline)
            outline = body(v2_outline)["payload"]
            assert outline["module"]["calendar_policy"]["country"] == "GB"
            assert {row["id"] for row in outline["components"]} == {
                "c-assignment", "c-reflection", "c-quiz", "c-live"
            }
            assignment = live.export(
                get("/v2/modules/m1/components/c-assignment"), "activity", "m1", "c-assignment"
            )
            assert assignment.status_code == 200, body(assignment)
            codes = {row["code"] for row in body(assignment)["payload"]["work_requirements"]["ksbs"]}
            assert codes == {"K1", "S1"} and "K9" not in codes
            reflection = live.export(
                get("/v2/modules/m1/components/c-reflection"), "activity", "m1", "c-reflection"
            )
            assert reflection.status_code == 200 and body(reflection)["payload"]["reflection_requirements"]
            quiz = live.export(get("/v2/modules/m1/components/c-quiz"), "activity", "m1", "c-quiz")
            assert quiz.status_code == 200 and body(quiz)["payload"]["quiz"]["id"] == 1
            v2_media = live.export(
                get(f"/v2/modules/m1/media?component_id=c-assignment&asset_id={asset['id']}"),
                "media", "m1",
            )
            assert v2_media.status_code == 200, body(v2_media)
            wrong_owner = live.export(
                get(f"/v2/modules/m1/media?component_id=c-reflection&asset_id={asset['id']}"),
                "media", "m1",
            )
            assert wrong_owner.status_code == 404
            delivery = live.export(get("/v2/modules/m1/delivery"), "delivery", "m1")
            assert delivery.status_code == 200 and body(delivery)["payload"]["occurrences"][0]["recordings"][0]["id"] == "a1"
            recording = live.export(
                get("/v2/modules/m1/recording?occurrence_id=o1&artifact_id=a1"), "recording", "m1"
            )
            assert recording.status_code == 200 and body(recording)["payload"]["url"] == "https://signed.invalid/a1"
            wrong_recording = live.export(
                get("/v2/modules/m1/recording?occurrence_id=o1&artifact_id=not-a1"), "recording", "m1"
            )
            assert wrong_recording.status_code == 404

            # Negative auth, inactive owner, and configured-but-missing records.
            assert views.export(get("/v1/snapshot", token_value="x" * 40), "snapshot").status_code == 401
            assert live.export(get("/v2/catalogue", token_value="x" * 40), "catalogue").status_code == 401
            assert views.export(get("/v1/modules/m2/content"), "content", "m2").status_code == 404
            assert live.export(get("/v2/modules/m-missing/outline"), "outline", "m-missing").status_code == 404

        lowered = "\n".join(statements).lower()
        present = [token for token in FORBIDDEN_SQL if token.lower() in lowered]
        if present:
            raise AssertionError(f"Executed SQL contains removed dependencies: {present}")
        if "do-not-export" in json.dumps([snapshot_body, outline]).lower():
            raise AssertionError("Free Course fixture leaked into Content Export")
        print(
            "PASS: 14/14 routed database cases plus negative authorization, lifecycle, missing-record, "
            f"KSB-version, ownership and recording cases; {len(statements)} actual SELECT statements; "
            "read-only loopback PostgreSQL; removed schema objects absent."
        )
        return 0
    finally:
        if started:
            control(pg_ctl, ["-D", str(data), "-m", "fast", "-w", "-t", "20", "stop"])
        resolved = run_root.resolve()
        if resolved.is_relative_to(qa_root) and resolved.name.startswith("la09-content-export-"):
            shutil.rmtree(resolved, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
