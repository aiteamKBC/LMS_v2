"""Coach meeting recordings in Azure Blob: whether the artifact table has its blob columns,
the stored blob for one Graph artifact and its read URL, the download from Graph, the
archive upload with its recorded outcome, and the recordings still waiting to be
archived.
"""
from io import BytesIO

from coach_api.models import CoachCalendarEvent
from coach_api.recording_storage.domain.blob_names import (
    ARTIFACTS_RELATION,
    UPLOAD_BLOCK_BYTES,
    UPLOAD_MAX_CONCURRENCY,
    build_blob_name,
    meeting_type_from_event_key,
)
from coach_api.recording_storage.infrastructure.archive_settings import (
    archive_configured,
    logger,
    recordings_container,
)
from django.db import connections, router
from learner_api.evidence_storage import blob_exists, delete_blob, get_read_sas, upload_blob


def blob_columns_ready(database: str) -> bool:
    """Whether the archive columns exist yet.

    Mirrors coach_meeting_artifact_transcript_columns_ready: a deployment that
    has not run the column migration keeps serving recordings from Graph rather
    than erroring on a missing column.
    """
    try:
        with connections[database].cursor() as cursor:
            cursor.execute(
                """
                select count(*)
                from information_schema.columns
                where table_schema = 'Coach'
                  and table_name = 'coach_meeting_artifacts'
                  and column_name in (
                    'blob_container',
                    'blob_name',
                    'blob_size_bytes',
                    'blob_content_type',
                    'blob_uploaded_at',
                    'blob_upload_error'
                  )
                """
            )
            row = cursor.fetchone()
        return bool(row and row[0] == 6)
    except Exception:
        return False


def stored_recording_blob(event_key: str, graph_artifact_id: str, database: str | None = None) -> dict | None:
    """The archived blob for one recording, or None if it is not archived yet."""
    database = database or router.db_for_read(CoachCalendarEvent) or "default"
    if not blob_columns_ready(database):
        return None
    try:
        with connections[database].cursor() as cursor:
            cursor.execute(
                f"""
                select blob_container, blob_name, blob_size_bytes, blob_content_type
                from {ARTIFACTS_RELATION}
                where event_key = %s
                  and artifact_type = 'recording'
                  and graph_artifact_id = %s
                  and blob_name is not null
                  and blob_name <> ''
                limit 1
                """,
                [event_key, graph_artifact_id],
            )
            row = cursor.fetchone()
    except Exception:
        logger.warning("Could not read archived recording for %s", event_key, exc_info=True)
        return None
    if not row:
        return None
    container, blob_name, size_bytes, content_type = row
    return {
        "container": container,
        "blob_name": blob_name,
        "size_bytes": size_bytes,
        "content_type": content_type,
    }


def archived_recording_url(event_key: str, graph_artifact_id: str, database: str | None = None) -> str:
    """Short-lived read URL for an archived recording, or '' to fall back to Graph.

    The container is private: this SAS is the only way to read a recording, and
    it expires with AZURE_SAS_TTL_MINUTES.
    """
    if not archive_configured():
        return ""
    stored = stored_recording_blob(event_key, graph_artifact_id, database)
    if not stored:
        return ""
    try:
        return get_read_sas(stored["container"], stored["blob_name"])
    except Exception:
        logger.warning("Could not sign archived recording %s", stored.get("blob_name"), exc_info=True)
        return ""


def _record_upload(database, event_key, graph_artifact_id, *, container="", blob_name="",
                   size_bytes=None, content_type="", error="", only_unarchived=False):
    """Persist the outcome of one archive attempt onto the artifact row."""
    from django.utils import timezone

    with connections[database].cursor() as cursor:
        cursor.execute(
            f"""
            update {ARTIFACTS_RELATION}
               set blob_container = %s,
                   blob_name = %s,
                   blob_size_bytes = %s,
                   blob_content_type = %s,
                   blob_uploaded_at = %s,
                   blob_upload_error = %s,
                   updated_at = %s
             where event_key = %s
               and artifact_type = 'recording'
               and graph_artifact_id = %s
               {"and coalesce(blob_name, '') = ''" if only_unarchived else ""}
            """,
            [
                container or None,
                blob_name or None,
                size_bytes,
                content_type or None,
                timezone.now() if blob_name else None,
                error or "",
                timezone.now(),
                event_key,
                graph_artifact_id,
            ],
        )
        return cursor.rowcount


def archive_recording(event_key: str, graph_artifact_id: str, content_bytes: bytes,
                      content_type: str = "", database: str | None = None, *, imported_attempt=None) -> dict:
    """Upload one already-downloaded recording and record where it landed.

    Returns ``{"archived": bool, "blob_name": str, "error": str}`` and never
    raises: a failure here must not lose the Graph copy the caller still has,
    and the next pass retries the row.
    """
    database = database or router.db_for_write(CoachCalendarEvent) or "default"
    if not archive_configured():
        return {"archived": False, "blob_name": "", "error": "Azure storage is not configured."}
    if not content_bytes:
        return {"archived": False, "blob_name": "", "error": "Recording content was empty."}
    if not blob_columns_ready(database):
        return {"archived": False, "blob_name": "", "error": "Archive columns are not present yet."}

    if imported_attempt is not None:
        if (event_key, graph_artifact_id) != (imported_attempt.event_key, imported_attempt.artifact_id):
            return {"archived": False, "blob_name": "", "error": "Imported recording identity mismatch."}
        from coach_api.imported_recording_archive import archive_imported_recording
        return archive_imported_recording(imported_attempt, content_bytes, content_type, database)

    container = recordings_container(meeting_type_from_event_key(event_key))
    blob_name = build_blob_name(event_key, graph_artifact_id, content_type)
    try:
        upload_blob(
            BytesIO(content_bytes),
            container,
            blob_name,
            content_type or "video/mp4",
            upload_block_bytes=UPLOAD_BLOCK_BYTES,
            max_concurrency=UPLOAD_MAX_CONCURRENCY,
        )
    except Exception as exc:
        logger.warning("Recording upload failed for %s: %s", event_key, exc)
        try:
            _record_upload(database, event_key, graph_artifact_id, error=str(exc)[:500])
        except Exception:
            logger.warning("Could not record the failed upload for %s", event_key, exc_info=True)
        return {"archived": False, "blob_name": "", "error": str(exc)}

    try:
        _record_upload(
            database, event_key, graph_artifact_id,
            container=container, blob_name=blob_name,
            size_bytes=len(content_bytes), content_type=content_type or "video/mp4",
        )
    except Exception as exc:
        # The bytes are in the container but nothing points at them. Drop the
        # orphan rather than leave a recording nobody can find or delete.
        logger.warning("Could not persist the archived recording for %s: %s", event_key, exc)
        try:
            delete_blob(container, blob_name)
        except Exception:
            logger.warning("Orphaned recording blob left behind: %s/%s", container, blob_name)
        return {"archived": False, "blob_name": "", "error": str(exc)}

    return {"archived": True, "blob_name": blob_name, "error": ""}


def download_recording_from_graph(base: str, artifact_id: str) -> tuple[bytes, str, str]:
    """Pull one recording's bytes out of Graph.

    Returns ``(content, content_type, error)``. Mirrors the transcript fetcher
    in views.py, with a longer timeout: recordings are large and Graph streams
    them slowly. Never raises -- an unreachable Graph is the whole reason this
    archive exists, so it is reported, not thrown.
    """
    import urllib.error as urllib_error
    import urllib.parse as urllib_parse
    import urllib.request as urllib_request

    from coach_api.shared.domain.values import clean_text
    from coach_api.shared.infrastructure.graph_client import get_graph_settings, microsoft_graph_token

    graph_settings = get_graph_settings()
    path = f"{base}/recordings/{urllib_parse.quote(clean_text(artifact_id), safe='')}/content"
    url = f'{graph_settings["base_url"].rstrip("/")}/{path}'
    try:
        request = urllib_request.Request(
            url,
            headers={
                "Authorization": f"Bearer {microsoft_graph_token()}",
                "Accept": "video/mp4",
            },
            method="GET",
        )
        with urllib_request.urlopen(request, timeout=300) as response:
            content_type = response.headers.get("Content-Type") or "video/mp4"
            return response.read(), content_type, ""
    except urllib_error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="ignore")[:300]
        logger.warning("Graph refused recording %s: %s %s", artifact_id, exc.code, detail)
        return b"", "", f"Graph returned {exc.code} for the recording content."
    except Exception as exc:
        logger.warning("Could not download recording %s: %s", artifact_id, exc)
        return b"", "", str(exc)[:300]


def pending_recordings(database: str | None = None, limit: int = 50, *, event_key: str = '') -> list[dict]:
    """Recordings Graph has handed us that are not archived yet.

    Preserve the existing fresh-candidate selection. Spare capacity can retry
    failed APTEM uploads, after source and stored session qualification. There
    is no persisted attempt counter; an error alone is not retry exhaustion.
    """
    database = database or router.db_for_read(CoachCalendarEvent) or "default"
    if not blob_columns_ready(database):
        return []
    with connections[database].cursor() as cursor:
        cursor.execute(
            f"""
            select artifacts.event_key, artifacts.graph_artifact_id,
                   coaches.email as owner_email, artifacts.graph_organizer_email,
                   artifacts.graph_event_id
            from {ARTIFACTS_RELATION} as artifacts
            join curriculum.coaches as coaches on coaches.id = artifacts.coach_id
            where artifacts.artifact_type = 'recording'
              and artifacts.event_key not like 'coach-calendar:%%'
              and (artifacts.blob_name is null or artifacts.blob_name = '')
              and coalesce(artifacts.blob_upload_error, '') = ''
              {"and artifacts.event_key = %s" if event_key else ""}
            order by artifacts.created_datetime desc nulls last
            limit %s
            """,
            [event_key, limit] if event_key else [limit],
        )
        columns = [column[0] for column in cursor.description]
        pending = [dict(zip(columns, row)) for row in cursor.fetchall()]
        remaining = limit - len(pending)
        if remaining <= 0:
            return pending
        cursor.execute(
            f"""
            select artifacts.event_key, artifacts.graph_artifact_id,
                   coaches.email as owner_email, artifacts.graph_organizer_email,
                   artifacts.graph_event_id
            from {ARTIFACTS_RELATION} as artifacts
            join curriculum.coaches as coaches on coaches.id = artifacts.coach_id
            where artifacts.artifact_type = 'recording'
              and (artifacts.blob_name is null or artifacts.blob_name = '')
              and coalesce(artifacts.blob_upload_error, '') <> ''
              {"and artifacts.event_key = %s" if event_key else ""}
            order by artifacts.updated_at asc nulls first,
                     artifacts.created_datetime asc nulls first
            limit %s
            """,
            [event_key, limit] if event_key else [limit],
        )
        failed = [dict(zip(columns, row)) for row in cursor.fetchall()]
    for row in failed:
        if _imported_recording_retry_allowed(row, database):
            pending.append(row)
            if len(pending) == limit:
                break
    return pending


def _imported_recording_retry_allowed(row, database):
    """Reuse APTEM identity/session guards; never initialize or start a Review."""
    from coach_api.background_meeting_sync import imported_context
    from coach_api.migrated_session_scope import select_artifacts
    from coach_api.meetings.infrastructure.stored_snapshots import stored_coach_meeting_snapshot

    try:
        record = CoachCalendarEvent.objects.using(database).filter(event_key=row['event_key']).first()
        context = imported_context(record) if record is not None else None
        if record is None or not context:
            return False
        for field in ('owner_email', 'graph_organizer_email', 'graph_event_id'):
            saved, current = str(row.get(field) or '').strip(), str(getattr(record, field, '') or '').strip()
            if field != 'graph_event_id':
                saved, current = saved.casefold(), current.casefold()
            if not saved or saved != current:
                return False
        snapshot = stored_coach_meeting_snapshot(record, database=database, safe_diagnostics=True)
        if snapshot.get('partial') or not (snapshot.get('storage') or {}).get('stored'):
            return False
        from coach_api.migrated_session_scope import has_verified_meeting_evidence
        meeting_scoped = has_verified_meeting_evidence(snapshot)
        from coach_api.bound_actual_session import bound_session
        from coach_api.models import ImportedReviewInstance
        overlay = (ImportedReviewInstance.objects.using(database).filter(pk=context['overlayId']).first()
                   if context.get('overlayId') else None)
        bound = bound_session(record, overlay=overlay) if not meeting_scoped and overlay and context['family'] in {
            'MCM', 'PR', 'PR_SKILLS_RADAR'} else None
        if meeting_scoped:
            from coach_api.migrated_session_scope import scope_snapshot
            scoped = scope_snapshot(record, snapshot, meeting_scoped=True)
            selected, error = scoped['artifacts'], scoped['selectionError']
        else:
            selected, error = select_artifacts(record, snapshot, session=bound.context if bound else None)
        return (not error or meeting_scoped) and any(
            artifact.get('artifact_type') == 'recording'
            and artifact.get('graph_artifact_id') == row['graph_artifact_id']
            for artifact in selected
        )
    except Exception:
        # Do not print provider paths, identities or stored metadata on failure.
        logger.warning('Imported recording retry qualification unavailable; candidate skipped.')
        return False


def recording_is_archived(event_key: str, graph_artifact_id: str, database: str | None = None) -> bool:
    """True when the blob is both recorded in the database and present in the container."""
    stored = stored_recording_blob(event_key, graph_artifact_id, database)
    if not stored:
        return False
    try:
        return bool(blob_exists(stored["container"], stored["blob_name"]))
    except Exception:
        # Assume present: a storage blip should not trigger a re-upload of
        # hundreds of megabytes.
        return True
