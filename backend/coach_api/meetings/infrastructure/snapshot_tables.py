"""Whether the manually applied Teams snapshot tables exist on a database: the artifact,
attendance-report and attendance tables, the transcript columns on the artifact table,
and the meeting summaries table. Each check answers False when the database cannot be
asked.
"""

from coach_api.meetings.infrastructure.graph_records import (
    COACH_MEETING_ARTIFACTS_RELATION,
    COACH_MEETING_ATTENDANCE_RELATION,
    COACH_MEETING_ATTENDANCE_REPORTS_RELATION,
    COACH_MEETING_SUMMARIES_RELATION,
)
from django.db import connections


def coach_meeting_snapshot_tables_ready(database: str) -> bool:
    try:
        connection = connections[database]
        with connection.cursor() as cursor:
            cursor.execute(
                "select to_regclass(%s), to_regclass(%s), to_regclass(%s)",
                [
                    COACH_MEETING_ARTIFACTS_RELATION,
                    COACH_MEETING_ATTENDANCE_REPORTS_RELATION,
                    COACH_MEETING_ATTENDANCE_RELATION,
                ],
            )
            result = cursor.fetchone()
        return bool(result and all(result))
    except Exception:
        return False


def coach_meeting_artifact_transcript_columns_ready(database: str) -> bool:
    try:
        connection = connections[database]
        with connection.cursor() as cursor:
            cursor.execute(
                """
                select count(*)
                from information_schema.columns
                where table_schema = 'Coach'
                  and table_name = 'coach_meeting_artifacts'
                  and column_name in (
                    'transcript_vtt',
                    'transcript_text',
                    'transcript_content_type',
                    'transcript_fetched_at',
                    'transcript_fetch_error'
                  )
                """
            )
            result = cursor.fetchone()
        return bool(result and result[0] == 5)
    except Exception:
        return False


def coach_meeting_summaries_table_ready(database: str) -> bool:
    try:
        connection = connections[database]
        with connection.cursor() as cursor:
            cursor.execute("select to_regclass(%s)", [COACH_MEETING_SUMMARIES_RELATION])
            result = cursor.fetchone()
        return bool(result and result[0])
    except Exception:
        return False
