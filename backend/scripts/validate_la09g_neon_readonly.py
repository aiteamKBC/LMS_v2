"""Compile repaired LA-09G SELECTs on the allowlisted read-only Neon branch."""
from __future__ import annotations

import os
import sys
from datetime import date, datetime, timezone
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))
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
from verify_inclusion_canonical_targets import connect_development

EXPECTED = ("neondb", "green-term-97168878", "br-raspy-sky-abvs8lq9", "on")


def main() -> int:
    checks = (
        (HISTORICAL_FUTURE_SQL, [["__la09g__"], datetime(2026, 1, 1, tzinfo=timezone.utc),
                                 "Europe/London", [date(2026, 1, 1)]]),
        (PAGE_COMPONENTS_SQL, [["__la09g__"]]),
        (CURRICULUM_SCOPE_SQL, []),
        (ACTIVE_MODULES_SQL, []),
        (TRAINING_PLAN_OPTIONS_SQL, []),
        (LINKED_QUIZ_IDS_SQL, []),
        (CURRENT_RECORDING_SQL, ["__la09g__"] * 7),
        (TRANSCRIPT_CANDIDATES_SQL + " ORDER BY a.created_datetime,a.id LIMIT %s", [1]),
    )
    with connect_development() as connection:
        identity = connection.execute(
            "SELECT current_database(),current_setting('neon.project_id'),"
            "current_setting('neon.branch_id'),current_setting('transaction_read_only')"
        ).fetchone()
        if identity != EXPECTED:
            raise RuntimeError("The verified read-only Development branch is not selected.")
        for statement, params in checks:
            connection.execute("EXPLAIN (FORMAT JSON) " + statement, params).fetchone()
        connection.rollback()
    print(f"PASS: {len(checks)}/{len(checks)} runtime statements compiled on verified read-only Neon {identity[2]}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
