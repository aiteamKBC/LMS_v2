"""Keep Teams meeting recordings in Azure Blob instead of only in Graph.

Graph is not a storage guarantee. It goes down, its token requests fail on a
DNS blip, an application access policy can be dropped, and Microsoft's own
retention eventually deletes the recording outright -- any one of those takes
every past recording with it, because Graph is the only copy. A coaching
session that a learner or an auditor may need a year from now cannot live
somewhere this fragile.

So each recording is downloaded once and archived to a private container. The
row in Coach.coach_meeting_artifacts then carries both references: the Graph
artifact id it came from, and the blob it now lives in. Reads prefer the blob
and fall back to Graph while a recording has not been archived yet.

Nothing here is on the request path for booking or joining a meeting. Archiving
is slow (recordings run to hundreds of megabytes) and is driven by the
archive_meeting_recordings management command, not by a user waiting on a page.

Config: AZURE_STORAGE_ACCOUNT / AZURE_STORAGE_KEY / AZURE_SAS_TTL_MINUTES and
AZURE_MEETING_RECORDINGS_CONTAINER, all read from backend/.env via settings.

The code now lives in ``coach_api/recording_storage/``: blob names and table
constants in ``domain/blob_names``, containers and configuration in
``infrastructure/archive_settings``, coach recordings in
``infrastructure/coach_recordings``, coach transcripts in
``infrastructure/coach_transcripts`` and curriculum live sessions in
``infrastructure/live_session_archive``. This module re-exports every name, keeps
its original imports, and stays the single patch point: tests replace names on
``coach_api.recording_archive`` (``connections``, ``blob_columns_ready``,
``upload_blob``...), and ``forward_attribute_writes`` makes each write (and its
restore) also land on every ``recording_storage`` module holding the same object.
"""
# The original imports stay: tests patch several of them on this module.
import hashlib  # noqa: F401 - compatibility exports
import logging  # noqa: F401 - compatibility exports
import re  # noqa: F401 - compatibility exports
from io import BytesIO  # noqa: F401 - compatibility exports

from django.conf import settings  # noqa: F401 - compatibility exports
from django.db import connections, router  # noqa: F401 - compatibility exports

from coach_api.models import CoachCalendarEvent  # noqa: F401 - compatibility exports

from learner_api.evidence_storage import (  # noqa: F401 - compatibility exports
    azure_configured,
    blob_exists,
    delete_blob,
    download_blob_bytes,
    get_read_sas,
    upload_blob,
)
from coach_api.recording_storage.domain.blob_names import (  # noqa: F401 - compatibility exports
    ARTIFACTS_RELATION,
    COACH_KEY_COLUMN,
    LIVE_SESSION_ARTIFACTS_RELATION,
    LIVE_SESSION_KEY_COLUMN,
    LIVE_SESSION_TYPE,
    MAX_UPLOAD_ATTEMPTS,
    UPLOAD_BLOCK_BYTES,
    UPLOAD_MAX_CONCURRENCY,
    _UNSAFE_BLOB_CHARS,
    _slug,
    build_blob_name,
    build_transcript_blob_name,
    meeting_type_from_event_key,
)
from coach_api.recording_storage.infrastructure.archive_settings import (  # noqa: F401 - compatibility exports
    archive_configured,
    logger,
    recordings_container,
    transcripts_container,
)
from coach_api.recording_storage.infrastructure.coach_recordings import (  # noqa: F401 - compatibility exports
    _imported_recording_retry_allowed,
    _record_upload,
    archive_recording,
    archived_recording_url,
    blob_columns_ready,
    download_recording_from_graph,
    pending_recordings,
    recording_is_archived,
    stored_recording_blob,
)
from coach_api.recording_storage.infrastructure.coach_transcripts import (  # noqa: F401 - compatibility exports
    archive_transcript_vtt,
    archived_transcript_vtt,
    download_transcript_from_graph,
    transcript_blob_columns_ready,
)
from coach_api.recording_storage.infrastructure.live_session_archive import (  # noqa: F401 - compatibility exports
    archive_live_session_recording,
    archive_live_session_transcript,
    archived_live_session_recording_url,
    archived_live_session_transcript,
    live_session_blob_columns_ready,
    pending_live_session_recordings,
    pending_live_session_transcripts,
)

from coach_api.ai_feedback.facade_forwarding import forward_attribute_writes  # noqa: E402 - must run after every re-export

forward_attribute_writes(__name__, contexts=("recording_storage",))
