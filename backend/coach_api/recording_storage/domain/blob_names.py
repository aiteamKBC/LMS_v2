"""Where an archived meeting recording or transcript lives: the artifact relations and key
columns of coach meetings and curriculum live sessions, the upload block size and retry
limit, and the deterministic, URL-safe blob names built from an event key and Graph
artifact id.
"""
import hashlib
import re


ARTIFACTS_RELATION = '"Coach".coach_meeting_artifacts'
# Curriculum live sessions keep their artifacts in their own table, keyed by
# occurrence rather than by calendar event key. Everything else about archiving
# is identical, so the helpers below take the relation and key column as
# arguments instead of being duplicated per table.
LIVE_SESSION_ARTIFACTS_RELATION = '"curriculum"."live_session_artifacts"'
LIVE_SESSION_KEY_COLUMN = "occurrence_id"
COACH_KEY_COLUMN = "event_key"
# Recordings are large; stream them in blocks rather than buffering a whole
# file into one request body.
UPLOAD_BLOCK_BYTES = 8 * 1024 * 1024
UPLOAD_MAX_CONCURRENCY = 4
# A recording Graph reports but refuses to hand over should not be retried
# forever on every pass; the error is recorded and the row skipped.
MAX_UPLOAD_ATTEMPTS = 3
_UNSAFE_BLOB_CHARS = re.compile(r"[^A-Za-z0-9._-]+")


def meeting_type_from_event_key(event_key: str) -> str:
    """Event keys are '<type>:<learner>:<sequence>:<date>'."""
    return str(event_key or "").split(":", 1)[0].strip().lower()


def _slug(value: str, fallback: str) -> str:
    cleaned = _UNSAFE_BLOB_CHARS.sub("-", str(value or "")).strip("-")
    return cleaned[:120] or fallback


def build_blob_name(event_key: str, graph_artifact_id: str, content_type: str = "") -> str:
    """Stable, collision-free path for one recording.

    Keyed by event and Graph artifact id so re-archiving the same recording
    overwrites in place instead of growing a second copy, and so the container
    stays browsable per meeting.
    """
    extension = "mp4"
    if content_type and "/" in content_type:
        candidate = content_type.split("/", 1)[1].split(";", 1)[0].strip().lower()
        if candidate in {"mp4", "webm", "ogg", "mpeg"}:
            extension = "mp4" if candidate == "mpeg" else candidate
    # Graph recording ids run past 200 characters and share a long common
    # prefix (the base64 meeting thread), so truncating them collides: two
    # different recordings of one meeting produced the same name and the
    # second silently overwrote the first. Hash instead -- short, unique, and
    # stable, so re-archiving the same recording still overwrites in place.
    digest = hashlib.sha256(str(graph_artifact_id or "").encode("utf-8")).hexdigest()[:32]
    return f"{_slug(event_key, 'event')}/{digest}.{extension}"


def build_transcript_blob_name(event_key: str, graph_artifact_id: str) -> str:
    """Same hashed scheme as recordings -- Graph ids are too long to truncate."""
    digest = hashlib.sha256(str(graph_artifact_id or "").encode("utf-8")).hexdigest()[:32]
    return f"{_slug(event_key, 'event')}/{digest}.vtt"


LIVE_SESSION_TYPE = "live-session"
