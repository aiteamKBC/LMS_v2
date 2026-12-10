"""Compile LA-08 historical period reads on disposable loopback PostgreSQL."""
from __future__ import annotations

import ast
import os
import re
import shutil
import socket
import subprocess
import uuid
from datetime import date
from pathlib import Path

import psycopg

ROOT = Path(__file__).resolve().parents[2]
SCRIPT_DIR = Path(__file__).resolve().parent
TARGETS = (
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


def period_query(path: Path) -> str:
    queries = [
        node.value
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8-sig")))
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and re.match(r"\s*SELECT\b", node.value, re.IGNORECASE)
        and "learner_start_date AS start_date" in node.value
        and "learner_end_date AS end_date" in node.value
    ]
    if len(queries) != 1:
        raise AssertionError(f"{path.name}: expected one canonical period query, found {len(queries)}")
    query = queries[0]
    if '"Learner"."Aptem_users"' in query:
        raise AssertionError(f"{path.name}: removed learner mirror remains referenced")
    return query


def main() -> int:
    binaries = Path(os.environ.get("POSTGRES_BIN", ""))
    required = (binaries / "initdb.exe", binaries / "pg_ctl.exe")
    if not all(path.is_file() for path in required):
        raise RuntimeError("POSTGRES_BIN must contain local initdb.exe and pg_ctl.exe")

    qa_root = (ROOT / ".qa-tmp").resolve()
    run_root = (qa_root / f"la08-period-sql-{uuid.uuid4().hex[:8]}").resolve()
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
                [str(executable), *arguments],
                stdin=subprocess.DEVNULL,
                check=False,
                stdout=output,
                stderr=output,
                timeout=45,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        if result.returncode:
            raise RuntimeError(f"{executable.stem} failed; inspect its private QA log")

    started = False
    try:
        control(required[0], [
            "-D", str(data), "-U", "postgres", "--auth=trust",
            "--encoding=UTF8", "--locale=C",
        ])
        control(required[1], [
            "-D", str(data), "-l", str(run_root / "server.log"),
            "-w", "-t", "20", "-o", f"-h 127.0.0.1 -p {port}", "start",
        ])
        started = True
        with psycopg.connect(
            host="127.0.0.1", port=port, dbname="postgres", user="postgres",
            connect_timeout=5, autocommit=True,
        ) as db:
            identity = db.execute(
                "SELECT host(inet_server_addr()),inet_server_port(),"
                "current_database(),current_setting('data_directory'),"
                "current_setting('neon.branch_id',true)"
            ).fetchone()
            if (
                identity[:3] != ("127.0.0.1", port, "postgres")
                or Path(identity[3]).resolve() != data
                or identity[4] is not None
            ):
                raise RuntimeError("Disposable PostgreSQL identity verification failed")
            db.execute('CREATE SCHEMA "Learner"')
            db.execute('''CREATE TABLE "Learner".learners (
                id bigint PRIMARY KEY,
                aptem_id bigint UNIQUE,
                learner_start_date date,
                learner_end_date date
            )''')
            db.execute('''INSERT INTO "Learner".learners VALUES
                (1,70001,'2026-01-01','2026-12-31'),
                (2,70002,'2026-02-01','2026-11-30')''')
            for name in TARGETS:
                query = period_query(SCRIPT_DIR / name)
                params = [[70001]] if "ANY(%s)" in query else [70001]
                row = db.execute(query, params).fetchone()
                if row[-2:] != (date(2026, 1, 1), date(2026, 12, 31)):
                    raise AssertionError(f"{name}: canonical learner period changed")
            print(
                f"PASS: {len(TARGETS)}/{len(TARGETS)} canonical period queries; "
                "loopback PostgreSQL, temporary data directory, neon branch absent."
            )
        return 0
    finally:
        if started:
            control(required[1], ["-D", str(data), "-m", "fast", "-w", "-t", "20", "stop"])
        resolved = run_root.resolve()
        if resolved.is_relative_to(qa_root) and resolved.name.startswith("la08-period-sql-"):
            shutil.rmtree(resolved, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
