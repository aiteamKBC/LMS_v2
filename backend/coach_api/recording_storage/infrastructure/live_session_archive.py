"""Curriculum live-session recordings and transcripts in Azure Blob, keyed by occurrence:
whether the live-session artifact table has its blob columns, what is still waiting to
be archived, archiving a recording or transcript, and reading either back.
"""
from io import BytesIO

from coach_api.models import CoachCalendarEvent
from coach_api.recording_storage.domain.blob_names import (
    LIVE_SESSION_ARTIFACTS_RELATION,
    LIVE_SESSION_KEY_COLUMN,
    LIVE_SESSION_TYPE,
    UPLOAD_BLOCK_BYTES,
    UPLOAD_MAX_CONCURRENCY,
    build_blob_name,
    build_transcript_blob_name,
)
from coach_api.recording_storage.infrastructure.archive_settings import (
    archive_configured,
    logger,
    recordings_container,
    transcripts_container,
)
from django.db import connections, router
from learner_api.evidence_storage import delete_blob, download_blob_bytes, get_read_sas, upload_blob


# ---------------------------------------------------------------------------
# Curriculum live sessions
#
# Same archive, different table: live_session_artifacts is keyed by
# occurrence_id and every live session is a taught class, so they all share one
# container rather than being split by meeting type.
# ---------------------------------------------------------------------------


def live_session_blob_columns_ready(database: str) -> bool:
    try:
        with connections[database].cursor() as cursor:
            cursor.execute(
                """
                select count(*)
                from information_schema.columns
                where table_schema = 'curriculum'
                  and table_name = 'live_session_artifacts'
                  and column_name in (
                    'blob_container', 'blob_name', 'blob_size_bytes',
                    'blob_content_type', 'blob_uploaded_at', 'blob_upload_error',
                    'transcript_text', 'transcript_blob_container',
                    'transcript_blob_name', 'transcript_blob_size_bytes',
                    'transcript_blob_uploaded_at', 'transcript_blob_error'
                  )
                """
            )
            row = cursor.fetchone()
        return bool(row and row[0] == 12)
    except Exception:
        return False


def pending_live_session_recordings(database: str, limit: int = 50) -> list[dict]:
    """Historical Azure work only; new lectures are handled by the Bunny worker."""
    from curriculum_api.session_bunny_policy import CUTOVER
    if not live_session_blob_columns_ready(database):
        return []
    with connections[database].cursor() as cursor:
        cursor.execute(
            f"""
            select a.occurrence_id, a.graph_artifact_id
            from {LIVE_SESSION_ARTIFACTS_RELATION} a
            join curriculum.live_session_occurrences o on o.id=a.occurrence_id
            where a.artifact_type = 'recording'
              and o.scheduled_start < %s
              and coalesce(a.blob_name, '') = ''
              and coalesce(a.blob_upload_error, '') = ''
            order by a.created_datetime desc nulls last
            limit %s
            """,
            [CUTOVER.replace(tzinfo=None), limit],
        )
        return [{"occurrence_id": row[0], "graph_artifact_id": row[1]} for row in cursor.fetchall()]


def archive_live_session_recording(occurrence_id: str, graph_artifact_id: str,
                                   content_bytes: bytes, content_type: str = "",
                                   database: str | None = None) -> dict:
    """Upload one live-session recording and record where it landed."""
    from django.utils import timezone

    database = database or router.db_for_write(CoachCalendarEvent) or "default"
    if not archive_configured():
        return {"archived": False, "blob_name": "", "error": "Azure storage is not configured."}
    if not content_bytes:
        return {"archived": False, "blob_name": "", "error": "Recording content was empty."}
    if not live_session_blob_columns_ready(database):
        return {"archived": False, "blob_name": "", "error": "Archive columns are not present yet."}

    container = recordings_container(LIVE_SESSION_TYPE)
    blob_name = build_blob_name(occurrence_id, graph_artifact_id, content_type)
    try:
        upload_blob(
            BytesIO(content_bytes), container, blob_name, content_type or "video/mp4",
            upload_block_bytes=UPLOAD_BLOCK_BYTES, max_concurrency=UPLOAD_MAX_CONCURRENCY,
        )
    except Exception as exc:
        logger.warning("Live session recording upload failed for %s: %s", occurrence_id, exc)
        return {"archived": False, "blob_name": "", "error": str(exc)[:300]}

    try:
        with connections[database].cursor() as cursor:
            cursor.execute(
                f"""
                update {LIVE_SESSION_ARTIFACTS_RELATION}
                   set blob_container = %s, blob_name = %s, blob_size_bytes = %s,
                       blob_content_type = %s, blob_uploaded_at = %s,
                       blob_upload_error = '', updated_at = %s
                 where {LIVE_SESSION_KEY_COLUMN} = %s and artifact_type = 'recording'
                   and graph_artifact_id = %s
                """,
                [container, blob_name, len(content_bytes), content_type or "video/mp4",
                 timezone.now(), timezone.now(), occurrence_id, graph_artifact_id],
            )
    except Exception as exc:
        logger.warning("Could not persist live session recording for %s: %s", occurrence_id, exc)
        try:
            delete_blob(container, blob_name)
        except Exception:
            logger.warning("Orphaned live session blob: %s/%s", container, blob_name)
        return {"archived": False, "blob_name": "", "error": str(exc)[:300]}

    return {"archived": True, "blob_name": blob_name, "error": ""}


def archived_live_session_recording_url(occurrence_id: str, graph_artifact_id: str,
                                        database: str | None = None) -> str:
    """Short-lived read URL for an archived live-session recording, or ''."""
    if not archive_configured():
        return ""
    database = database or router.db_for_read(CoachCalendarEvent) or "default"
    if not live_session_blob_columns_ready(database):
        return ""
    try:
        with connections[database].cursor() as cursor:
            cursor.execute(
                f"""
                select blob_container, blob_name
                from {LIVE_SESSION_ARTIFACTS_RELATION}
                where {LIVE_SESSION_KEY_COLUMN} = %s and artifact_type = 'recording'
                  and graph_artifact_id = %s and coalesce(blob_name, '') <> ''
                limit 1
                """,
                [occurrence_id, graph_artifact_id],
            )
            row = cursor.fetchone()
        if not row:
            return ""
        return get_read_sas(row[0], row[1])
    except Exception:
        logger.warning("Could not sign live session recording for %s", occurrence_id, exc_info=True)
        return ""


def pending_live_session_transcripts(database: str, limit: int = 50) -> list[dict]:
    """Live-session transcripts Graph has exposed that are not archived yet."""
    if not live_session_blob_columns_ready(database):
        return []
    with connections[database].cursor() as cursor:
        cursor.execute(
            f"""
            select occurrence_id, graph_artifact_id
            from {LIVE_SESSION_ARTIFACTS_RELATION}
            where artifact_type = 'transcript'
              and coalesce(transcript_blob_name, '') = ''
              and coalesce(transcript_blob_error, '') = ''
            order by created_datetime desc nulls last
            limit %s
            """,
            [limit],
        )
        return [{"occurrence_id": row[0], "graph_artifact_id": row[1]} for row in cursor.fetchall()]


def archive_live_session_transcript(occurrence_id: str, graph_artifact_id: str, vtt: str,
                                    database: str | None = None) -> dict:
    """Store one live-session transcript: VTT to blob, readable text to the row.

    Same split as coach transcripts -- the cue file is what grows the table, the
    plain text is what SQL search needs.
    """
    from django.utils import timezone

    from coach_api.meetings.domain.transcripts import coach_meeting_transcript_text

    database = database or router.db_for_write(CoachCalendarEvent) or "default"
    if not archive_configured():
        return {"archived": False, "error": "Azure storage is not configured."}
    if not vtt:
        return {"archived": False, "error": "Transcript was empty."}
    if not live_session_blob_columns_ready(database):
        return {"archived": False, "error": "Archive columns are not present yet."}

    container = transcripts_container()
    blob_name = build_transcript_blob_name(occurrence_id, graph_artifact_id)
    payload = vtt.encode("utf-8")
    try:
        upload_blob(BytesIO(payload), container, blob_name, "text/vtt")
    except Exception as exc:
        logger.warning("Live session transcript upload failed for %s: %s", occurrence_id, exc)
        return {"archived": False, "error": str(exc)[:300]}

    try:
        with connections[database].cursor() as cursor:
            cursor.execute(
                f"""
                update {LIVE_SESSION_ARTIFACTS_RELATION}
                   set transcript_blob_container = %s,
                       transcript_blob_name = %s,
                       transcript_blob_size_bytes = %s,
                       transcript_blob_uploaded_at = %s,
                       transcript_blob_error = '',
                       transcript_text = %s,
                       updated_at = %s
                 where {LIVE_SESSION_KEY_COLUMN} = %s and artifact_type = 'transcript'
                   and graph_artifact_id = %s
                """,
                [container, blob_name, len(payload), timezone.now(),
                 coach_meeting_transcript_text(vtt), timezone.now(),
                 occurrence_id, graph_artifact_id],
            )
    except Exception as exc:
        logger.warning("Could not persist live session transcript for %s: %s", occurrence_id, exc)
        try:
            delete_blob(container, blob_name)
        except Exception:
            logger.warning("Orphaned live session transcript blob: %s/%s", container, blob_name)
        return {"archived": False, "error": str(exc)[:300]}

    return {"archived": True, "blob_name": blob_name, "error": ""}


def archived_live_session_transcript(occurrence_id: str, graph_artifact_id: str,
                                     database: str | None = None) -> str:
    """Read an archived live-session transcript back, or '' when not archived."""
    database = database or router.db_for_read(CoachCalendarEvent) or "default"
    if not live_session_blob_columns_ready(database):
        return ""
    try:
        with connections[database].cursor() as cursor:
            cursor.execute(
                f"""
                select transcript_blob_container, transcript_blob_name
                from {LIVE_SESSION_ARTIFACTS_RELATION}
                where {LIVE_SESSION_KEY_COLUMN} = %s and artifact_type = 'transcript'
                  and graph_artifact_id = %s
                  and coalesce(transcript_blob_name, '') <> ''
                limit 1
                """,
                [occurrence_id, graph_artifact_id],
            )
            row = cursor.fetchone()
        if not row:
            return ""
        return download_blob_bytes(row[0], row[1]).decode("utf-8", errors="replace")
    except Exception:
        logger.warning("Could not read archived live transcript for %s", occurrence_id, exc_info=True)
        return ""
