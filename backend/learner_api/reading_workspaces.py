"""Private reading notebook for one learner account and one reading version.

    GET /learner_api/reading-workspaces/<kind>/<pk>/<component_id>/
    PUT /learner_api/reading-workspaces/<kind>/<pk>/<component_id>/
        body: {"documentVersion": "<64 hex>", "revision": <int>, "notes": [...]}

Maps the externally provisioned ``"Learner".reading_workspaces`` table:
``(account_id, component_ref, document_version)`` primary key, ``notes`` JSON
array, ``preferences`` JSON object and a positive ``revision``. This module
never issues DDL and never writes ``preferences``: reading display preferences
remain the device-local contract shared with Tab View.

Ownership is the signed-in learner account. ``learner_self_only`` refuses
staff and administrators, so a preview can neither read nor change a learner's
private notes. The reading itself is authorised by the same canonical rule the
learner reading endpoint uses (assigned module, visible week, live component).

``documentVersion`` is derived on the server from canonical reading text or
verified PDF bytes. A document query selector is validated against authorised
embeds; multiple PDFs use a path-and-content version in the existing table.
Notes written against one verified version never appear on another. Writes
use optimistic concurrency: the caller names the revision it edited and a
stale revision is refused with the current workspace instead of overwriting it.
"""
import hashlib
import json
import logging
import re
from datetime import datetime, timezone

from django.db import DatabaseError, connections
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt

from login.permissions import learner_self_only

from .components import _component_meta
from .learner_detail import _reading_content, _component_resource_url, _component_files
from .models import CommercialUser, EnrolmentUser
from .presentation_json import presentation_object
from .reading_document_identity import verified_pdf_version

logger = logging.getLogger(__name__)

SOURCE_MODELS = {"commercial": CommercialUser, "apprenticeship": EnrolmentUser}
TABLE = '"Learner".reading_workspaces'
MAX_NOTES = 100
MAX_NOTE_TEXT = 500
MAX_PASSAGE_TEXT = 1000
_NOTE_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_VERSION = re.compile(r"^[0-9a-f]{64}$")
UNAVAILABLE = "Your reading notebook is unavailable right now. Your notes have not been changed. Please try again."


class NotebookValidationError(ValueError):
    pass


def _error(message, status, **extra):
    response = JsonResponse({"error": message, **extra}, status=status)
    response["Cache-Control"] = "private, no-store"
    return response


def _ok(payload, status=200):
    response = JsonResponse(payload, status=status)
    response["Cache-Control"] = "private, no-store"
    return response


def document_version(content_html):
    """A stable 64-character hash of the canonical authored reading."""
    canonical = str(content_html or "").replace("\r\n", "\n").strip()
    return hashlib.sha256(f"reading-workspace:v1\n{canonical}".encode("utf-8")).hexdigest()


def reading_document_version(reading, document=None):
    """Keep existing authored-text versions; refuse unverifiable file contents.

    Verify embedded PDFs through the same environment-local storage reader as
    the file server, checking associated metadata when present. Multiple PDFs
    require an explicit authorised document selector; video/slides alongside a
    PDF do not become that document's identity. Historical keys are untouched.
    """
    content = str(reading.get("contentHtml") or "")
    if reading.get("files") or reading.get("resourceUrl") or re.search(
            r'<(?:iframe|embed|object)\b|\b(?:href|src)\s*=\s*[\'\"][^\'\"]*\.pdf(?:[?#\'\"])',
            content, re.IGNORECASE):
        return verified_pdf_version(reading, document)
    if document:
        return None
    if not content.strip():
        return None
    return document_version(content)


def _iso(value):
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    return value or None


def _json(value, fallback):
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (TypeError, ValueError):
            return fallback
    return value if isinstance(value, type(fallback)) else fallback


def _workspace(component_id, version, row=None):
    if row is None:
        return {"componentId": component_id, "documentVersion": version, "revision": 0,
                "notes": [], "updatedAt": None}
    notes, revision, updated_at = row
    return {"componentId": component_id, "documentVersion": version, "revision": int(revision),
            "notes": _json(notes, []), "updatedAt": _iso(updated_at)}


def _now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def normalise_notes(submitted, existing):
    """Validate the submitted notebook, keeping server-owned timestamps.

    A note keeps its original ``createdAt``; ``updatedAt`` moves only when its
    text, passage or annotation changed. Client-supplied timestamps are ignored.
    """
    if not isinstance(submitted, list):
        raise NotebookValidationError("Notes must be a list.")
    if len(submitted) > MAX_NOTES:
        raise NotebookValidationError(f"A reading notebook can hold up to {MAX_NOTES} notes.")
    previous = {note.get("id"): note for note in existing if isinstance(note, dict)}
    now = _now_iso()
    seen = set()
    result = []
    for item in submitted:
        if not isinstance(item, dict):
            raise NotebookValidationError("Each note must be an object.")
        note_id = str(item.get("id") or "")
        if not _NOTE_ID.match(note_id) or note_id in seen:
            raise NotebookValidationError("Each note needs a unique identifier.")
        seen.add(note_id)
        text = str(item.get("text") or "").strip()
        if not text:
            raise NotebookValidationError("A note cannot be empty.")
        if len(text) > MAX_NOTE_TEXT:
            raise NotebookValidationError(f"A note can be up to {MAX_NOTE_TEXT} characters.")
        passage = str(item.get("passage") or "").strip()
        if len(passage) > MAX_PASSAGE_TEXT:
            raise NotebookValidationError(f"A selected passage can be up to {MAX_PASSAGE_TEXT} characters.")
        earlier = previous.get(note_id) or {}
        # Older clients omit annotation fields: retain them when the quoted text
        # is unchanged, without adding annotations to historical plain notes.
        colour = item.get("colour", earlier.get("colour"))
        anchor = item.get("anchor", earlier.get("anchor") if (earlier.get("passage") or "") == passage else None)
        if colour is not None and colour not in ("yellow", "green", "pink"):
            raise NotebookValidationError("Choose a supported note colour.")
        if anchor is not None:
            if not isinstance(anchor, dict) or not passage:
                raise NotebookValidationError("A note highlight needs a selected passage and location.")
            start, end = anchor.get("start"), anchor.get("end")
            if (not re.fullmatch(r"(?:text:\d{1,4}|pdf:\d{1,4}:[1-9]\d{0,5})", str(anchor.get("surface") or ""))
                    or type(start) is not int or type(end) is not int
                    or not 0 <= start < end <= 10_000_000 or end - start > MAX_PASSAGE_TEXT * 2
                    or any(not isinstance(anchor.get(key), str) or len(anchor[key]) > 48 for key in ("prefix", "suffix"))):
                raise NotebookValidationError("The selected passage location is invalid.")
            anchor = {key: anchor[key] for key in ("surface", "start", "end", "prefix", "suffix")}
        unchanged = (earlier.get("text") == text and (earlier.get("passage") or "") == passage
                     and earlier.get("colour") == colour and earlier.get("anchor") == anchor)
        note = {
            "id": note_id,
            "text": text,
            "createdAt": earlier.get("createdAt") or now,
            "updatedAt": (earlier.get("updatedAt") or now) if unchanged and earlier else now,
        }
        if passage:
            note["passage"] = passage
        if colour is not None:
            note["colour"] = colour
        if anchor is not None:
            note["anchor"] = anchor
        result.append(note)
    return result


def _authorised_reading(kind, pk, component_id):
    """The canonical reading text, or None when this learner may not open it."""
    model = SOURCE_MODELS.get(kind)
    if model is None:
        return None
    source = model.all_learners.filter(pk=pk).first()
    if source is None:
        return None
    reading = _reading_content(source, component_id)
    if reading is None:
        return None
    component_type, _title = _component_meta(component_id)
    if str(component_type or "").strip().lower() != "reading":
        return None
    # Authorisation above is mandatory before looking up attachment metadata.
    # Keep this notebook-only read separate from the existing reading API.
    with connections["enrolment"].cursor() as cursor:
        cursor.execute("SELECT settings_json FROM curriculum.components WHERE id=%s", [component_id])
        row = cursor.fetchone()
    if not row:
        return None
    settings = _json(row[0], {})
    legacy = presentation_object(settings.get('legacySettings'), max_layers=2)
    resource = _component_resource_url(settings)
    reading = {**reading, "resourceUrl": resource,
               "notebookSourceFiles": settings.get('sourceFiles', legacy.get('sourceFiles')),
               "files": _component_files(settings, resource, settings.get("fileName"))}
    return reading


def _read_row(cursor, account_id, component_id, version):
    cursor.execute(
        f"SELECT notes, revision, updated_at FROM {TABLE} "
        "WHERE account_id=%s AND component_ref=%s AND document_version=%s",
        [account_id, component_id, version],
    )
    return cursor.fetchone()


def _save(cursor, account_id, component_id, version, expected_revision, submitted):
    """Return (row, conflict_row). Exactly one is set."""
    if expected_revision == 0:
        notes = normalise_notes(submitted, [])
        cursor.execute(
            f"INSERT INTO {TABLE} (account_id, component_ref, document_version, notes, revision, created_at, updated_at) "
            "VALUES (%s,%s,%s,%s::jsonb,1,now(),now()) "
            "ON CONFLICT (account_id, component_ref, document_version) DO NOTHING "
            "RETURNING notes, revision, updated_at",
            [account_id, component_id, version, json.dumps(notes)],
        )
        row = cursor.fetchone()
        return (row, None) if row else (None, _read_row(cursor, account_id, component_id, version))
    current = _read_row(cursor, account_id, component_id, version)
    if current is None or int(current[1]) != expected_revision:
        return None, current
    notes = normalise_notes(submitted, _json(current[0], []))
    cursor.execute(
        f"UPDATE {TABLE} SET notes=%s::jsonb, revision=revision+1, updated_at=now() "
        "WHERE account_id=%s AND component_ref=%s AND document_version=%s AND revision=%s "
        "RETURNING notes, revision, updated_at",
        [json.dumps(notes), account_id, component_id, version, expected_revision],
    )
    row = cursor.fetchone()
    return (row, None) if row else (None, _read_row(cursor, account_id, component_id, version))


@csrf_exempt
@learner_self_only(kwarg="pk")
def reading_workspace(request, kind, pk, component_id):
    if request.method not in {"GET", "PUT"}:
        return _error("Method not allowed.", 405)
    account = getattr(request, "login_account", None)
    account_id = getattr(account, "id", None)
    if not account_id:
        return _error("Sign in to use your reading notebook.", 401)
    if request.method == "PUT" and request.headers.get("X-Requested-With") != "XMLHttpRequest":
        return _error("This request must come from the learning page.", 403)
    try:
        reading = _authorised_reading(kind, pk, component_id)
    except DatabaseError:
        logger.warning("Reading workspace authorisation unavailable", extra={"kind": kind, "learner_id": pk})
        return _error(UNAVAILABLE, 503)
    if reading is None:
        return _error("This reading is not available in your plan.", 404)
    version = reading_document_version(reading, request.GET.get('document'))
    if version is None:
        return _error("Notebook unavailable for this document: its file version cannot be verified. "
                      "Existing notes are preserved. You can still read and complete this activity.",
                      409, code="document_version_unsupported")

    if request.method == "GET":
        try:
            with connections["enrolment"].cursor() as cursor:
                row = _read_row(cursor, account_id, component_id, version)
        except DatabaseError:
            logger.warning("Reading workspace read unavailable", extra={"kind": kind, "learner_id": pk})
            return _error(UNAVAILABLE, 503)
        return _ok(_workspace(component_id, version, row))

    try:
        payload = json.loads(request.body or b"{}")
    except (TypeError, ValueError, UnicodeDecodeError):
        return _error("The notebook could not be read.", 400)
    if not isinstance(payload, dict):
        return _error("The notebook could not be read.", 400)
    submitted_version = str(payload.get("documentVersion") or "")
    if not _VERSION.match(submitted_version):
        return _error("The reading version is missing.", 400)
    if submitted_version != version:
        return _error("This reading has been updated since you opened it. Reload it before saving notes.",
                      409, code="document_version_changed", documentVersion=version)
    revision = payload.get("revision")
    if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
        return _error("The notebook revision is missing.", 400)
    try:
        with connections["enrolment"].cursor() as cursor:
            row, conflict = _save(cursor, account_id, component_id, version, revision, payload.get("notes"))
    except NotebookValidationError as exc:
        return _error(str(exc), 400)
    except DatabaseError:
        logger.warning("Reading workspace save unavailable", extra={"kind": kind, "learner_id": pk})
        return _error(UNAVAILABLE, 503)
    if row is None:
        return _error("Your notebook changed in another window. Review the latest notes and save again.",
                      409, code="revision_conflict", workspace=_workspace(component_id, version, conflict))
    return _ok(_workspace(component_id, version, row))
