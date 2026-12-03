"""Aggregate catalogue facts only. No learner identity or learning plan leaves LMS.

Reuse the Module Builder's placement and active-teaching rules inside an
explicit READ ONLY transaction. No roster/bootstrap/repair mutation is possible.
"""

import hashlib
import json
from collections import defaultdict

from django.core.cache import cache
from django.db import DatabaseError, connection, transaction

from .contract import ExportError
from .meetings import UNAVAILABLE, artifact_state, recording_identity
from .selectors import source_connection


def recording_totals(conn, module_ids):
    rows = list(
        conn.execute(
            """
        SELECT s.module_catalogue_id, o.id AS occurrence_id, o.scheduled_end,
            a.id, a.metadata, a.created_datetime, a.end_datetime, o.scheduled_start,
            r.status AS archive_status
        FROM curriculum.live_sessions s
        JOIN curriculum.live_session_occurrences o ON o.live_session_id=s.id
        LEFT JOIN curriculum.live_session_artifacts a ON a.occurrence_id=o.id AND a.artifact_type='recording'
        LEFT JOIN curriculum.session_result_archive r ON r.artifact_id=a.id AND r.occurrence_id=o.id
        WHERE s.module_catalogue_id=ANY(%s) AND o.scheduled_end<CURRENT_TIMESTAMP
            AND lower(coalesce(s.status,'')) <> ALL(%s)
            AND lower(coalesce(o.status,'')) <> ALL(%s)
        ORDER BY s.module_catalogue_id, o.id, a.id LIMIT 100001
    """,
            [module_ids, sorted(UNAVAILABLE), sorted(UNAVAILABLE)],
        )
    )
    if len(rows) > 100000:
        raise ExportError("catalogue_summary_budget_exceeded", 413)
    occurrences = defaultdict(lambda: defaultdict(list))
    for row in rows:
        occurrences[row["module_catalogue_id"]][row["occurrence_id"]].append(row)
    result = {}
    for module_id, meetings in occurrences.items():
        ready, unready = 0, 0
        for artifacts in meetings.values():
            groups = defaultdict(list)
            for row in artifacts:
                if row["id"]:
                    groups[recording_identity(row)].append(row)
            if not groups:
                unready += 1
            for aliases in groups.values():
                if any(artifact_state(row) == "ready" for row in aliases):
                    ready += 1
                else:
                    unready += 1
        result[module_id] = {
            "ready_recording_count": ready,
            "unready_recording_count": unready,
        }
    return result


def enrich(rows):
    modules = [
        row
        for row in rows
        if not str(row["id"]).startswith("legacy-course:") and row.get("source_present")
    ]
    if not modules:
        return rows
    ids = sorted(row["id"] for row in modules)
    key = (
        "evidrise-catalogue-summary-v1:"
        + hashlib.sha256(json.dumps(ids).encode()).hexdigest()
    )
    facts = cache.get(key)
    if facts is None:
        from curriculum_api.catalogue_activity import read_catalogue_facts
        from curriculum_api.learner_status_counts import status_counts

        # These existing selectors share Source UI semantics. Force READ ONLY
        # even if a future helper accidentally attempts schema/data repair.
        try:
            with transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute("SET TRANSACTION READ ONLY")
                    cursor.execute("SET LOCAL statement_timeout = '10000ms'")
                activity = read_catalogue_facts()
                counts = {}
                for offset in range(0, len(ids), 100):
                    counts.update(status_counts("module", ids[offset : offset + 100]))
        except DatabaseError:
            raise ExportError("catalogue_summary_unavailable", 503) from None
        owners = sorted(
            {
                str(row.get("teams_shared_source_module_id") or row["id"])
                for row in modules
            }
        )
        with source_connection() as conn:
            recordings = recording_totals(conn, owners) if owners else {}
        facts = {
            row["id"]: {
                "last_live_date": (activity.get(row["id"]) or {}).get(
                    "lastLiveDate", ""
                ),
                "teaching_start_date": (activity.get(row["id"]) or {}).get(
                    "startDate", ""
                ),
                "learner_count": (counts.get(row["id"]) or {}).get("total"),
                **recordings.get(
                    str(row.get("teams_shared_source_module_id") or row["id"]),
                    {"ready_recording_count": 0, "unready_recording_count": 0},
                ),
            }
            for row in modules
        }
        cache.set(key, facts, timeout=30)
    return [{**row, **facts.get(row["id"], {})} for row in rows]
