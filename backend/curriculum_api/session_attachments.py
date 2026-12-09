"""Compatibility export: moved to curriculum_api.meetings.api.session_attachments (2026-12-08).

Remove once nothing imports curriculum_api.session_attachments."""
from .meetings.api.session_attachments import (
    hashlib, json, logging, tempfile, PurePosixPath, connections, transaction,
    JsonResponse, timezone, csrf_protect, require_POST, require_role, AttachmentError,
    MAX_FILE_BYTES, artifact_id, content_type, filename, settings_payload, log,
    prepare_file, save_file, upload_attachment,
)
