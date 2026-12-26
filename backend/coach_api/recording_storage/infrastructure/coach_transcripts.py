"""Coach meeting transcripts in Azure Blob: whether the artifact table has its transcript
blob columns, archiving one VTT transcript, reading an archived transcript back, and
downloading a transcript from Graph.
"""
from io import BytesIO

from coach_api.models import CoachCalendarEvent
from coach_api.recording_storage.domain.blob_names import (
    ARTIFACTS_RELATION,
    build_transcript_blob_name,
)
from coach_api.recording_storage.infrastructure.archive_settings import (
    archive_configured,
    logger,
    transcripts_container,
)
from django.db import connections, router
from learner_api.evidence_storage import delete_blob, download_blob_bytes, upload_blob


def transcript_blob_columns_ready(database: str) -> bool:
    try:
        with connections[database].cursor() as cursor:
            cursor.execute(
                """
                select count(*)
                from information_schema.columns
                where table_schema = 'Coach'
                  and table_name = 'coach_meeting_artifacts'
                  and column_name in (
                    'transcript_blob_container',
                    'transcript_blob_name',
                    'transcript_blob_size_bytes',
                    'transcript_blob_uploaded_at',
                    'transcript_blob_error'
                  )
                """
            )
            row = cursor.fetchone()
        return bool(row and row[0] == 5)
    except Exception:
        return False


def archive_transcript_vtt(event_key: str, graph_artifact_id: str, vtt: str,
                           database: str | None = None) -> dict:
    """Move one transcript's WebVTT body into blob storage.

    The readable transcript_text column is deliberately left in place: it is
    what SQL search runs against. Only the cue-heavy VTT is offloaded, and the
    column is cleared afterwards so the row stops carrying it.
    """
    database = database or router.db_for_write(CoachCalendarEvent) or "default"
    if not archive_configured():
        return {"archived": False, "error": "Azure storage is not configured."}
    if not vtt:
        return {"archived": False, "error": "Transcript was empty."}
    if not transcript_blob_columns_ready(database):
        return {"archived": False, "error": "Transcript archive columns are not present yet."}

    from django.utils import timezone

    container = transcripts_container()
    blob_name = build_transcript_blob_name(event_key, graph_artifact_id)
    payload = vtt.encode("utf-8")
    try:
        upload_blob(BytesIO(payload), container, blob_name, "text/vtt")
    except Exception as exc:
        logger.warning("Transcript upload failed for %s: %s", event_key, exc)
        return {"archived": False, "error": str(exc)[:300]}

    try:
        with connections[database].cursor() as cursor:
            cursor.execute(
                f"""
                update {ARTIFACTS_RELATION}
                   set transcript_blob_container = %s,
                       transcript_blob_name = %s,
                       transcript_blob_size_bytes = %s,
                       transcript_blob_uploaded_at = %s,
                       transcript_blob_error = '',
                       transcript_vtt = '',
                       updated_at = %s
                 where event_key = %s
                   and artifact_type = 'transcript'
                   and graph_artifact_id = %s
                """,
                [container, blob_name, len(payload), timezone.now(), timezone.now(),
                 event_key, graph_artifact_id],
            )
    except Exception as exc:
        # Nothing points at the blob, and the column still holds the only copy.
        # Drop the orphan rather than leave an unreferenced transcript behind.
        logger.warning("Could not persist archived transcript for %s: %s", event_key, exc)
        try:
            delete_blob(container, blob_name)
        except Exception:
            logger.warning("Orphaned transcript blob: %s/%s", container, blob_name)
        return {"archived": False, "error": str(exc)[:300]}

    return {"archived": True, "blob_name": blob_name, "error": ""}


def archived_transcript_vtt(event_key: str, graph_artifact_id: str,
                            database: str | None = None) -> str:
    """Read an offloaded transcript back, or '' when it is not archived."""
    database = database or router.db_for_read(CoachCalendarEvent) or "default"
    if not transcript_blob_columns_ready(database):
        return ""
    try:
        with connections[database].cursor() as cursor:
            cursor.execute(
                f"""
                select transcript_blob_container, transcript_blob_name
                from {ARTIFACTS_RELATION}
                where event_key = %s
                  and artifact_type = 'transcript'
                  and graph_artifact_id = %s
                  and coalesce(transcript_blob_name, '') <> ''
                limit 1
                """,
                [event_key, graph_artifact_id],
            )
            row = cursor.fetchone()
        if not row:
            return ""
        return download_blob_bytes(row[0], row[1]).decode("utf-8", errors="replace")
    except Exception:
        logger.warning("Could not read archived transcript for %s", event_key, exc_info=True)
        return ""


def download_transcript_from_graph(base: str, artifact_id: str) -> tuple[str, str]:
    """Pull one transcript's WebVTT body out of Graph.

    Returns ``(vtt, error)``. Never raises, for the same reason as the recording
    fetcher: Graph being unreachable is the condition this archive exists for.
    """
    import urllib.error as urllib_error
    import urllib.parse as urllib_parse
    import urllib.request as urllib_request

    from coach_api.shared.domain.values import clean_text
    from coach_api.shared.infrastructure.graph_client import get_graph_settings, microsoft_graph_token

    graph_settings = get_graph_settings()
    path = f"{base}/transcripts/{urllib_parse.quote(clean_text(artifact_id), safe='')}/content"
    url = f'{graph_settings["base_url"].rstrip("/")}/{path}'
    try:
        request = urllib_request.Request(
            url,
            headers={"Authorization": f"Bearer {microsoft_graph_token()}", "Accept": "text/vtt"},
            method="GET",
        )
        from curriculum_api.transcript_transport import open_transcript
        with open_transcript(urllib_request.urlopen, request, timeout=90) as response:
            return response.read().decode("utf-8", errors="replace"), ""
    except urllib_error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="ignore")[:300]
        logger.warning("Graph refused transcript %s: %s %s", artifact_id, exc.code, detail)
        return "", f"Graph returned {exc.code} for the transcript content."
    except Exception as exc:
        logger.warning("Could not download transcript %s: %s", artifact_id, exc)
        return "", str(exc)[:300]
