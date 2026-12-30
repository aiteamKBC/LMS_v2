"""Compatibility export: moved to curriculum_api.meetings.api.session_attachments (2026-12-08).

Remove once nothing imports curriculum_api.session_attachments."""
from .meetings.api.session_attachments import (
    logging, JsonResponse, csrf_protect, require_POST, require_role, AttachmentError,
    settings_payload, log, prepare_file, save_file, upload_attachment,
)
from .meetings.infrastructure.session_attachment_files import (
    hashlib, json, tempfile, PurePosixPath, connections, transaction, timezone,
    MAX_FILE_BYTES, artifact_id, content_type, filename,
)
