"""Resolve an authorised legacy attachment through existing, read-only storage."""

import json
import mimetypes
import re
from itertools import islice
from urllib.parse import parse_qs, unquote, urlsplit

import httpx
from azure.core.exceptions import AzureError

from .contract import ExportError

COLLEGE_HOSTS = {"kentbusinesscollege.org", "www.kentbusinesscollege.org"}


def legacy_reference(value):
    """Return only the stable material/attachment identity of the trusted player."""
    try:
        parts = urlsplit(value)
        if (
            parts.scheme != "https"
            or parts.username
            or parts.password
            or parts.port not in (None, 443)
        ):
            return None
        if parts.hostname == "view.officeapps.live.com":
            nested = parse_qs(parts.query).get("src", [""])[0]
            parts = urlsplit(nested)
            if (
                parts.scheme != "https"
                or parts.username
                or parts.password
                or parts.port not in (None, 443)
            ):
                return None
        if parts.hostname not in COLLEGE_HOSTS:
            return None
        match = re.fullmatch(
            r"/wp-json/kbc-lms/v1/material/([0-9]{1,20})/(?:embed|view)", parts.path
        )
        attachments = parse_qs(parts.query).get("attachment_id", [])
        if (
            not match
            or len(attachments) != 1
            or not re.fullmatch(r"[0-9]{1,20}", attachments[0])
        ):
            return None
        return match[1], attachments[0]
    except (TypeError, ValueError):
        return None


def stored_attachment(attachment_id):
    """Look only in this attachment's existing prefix; never create/upload anything."""
    from curriculum_api import upload_storage
    from learner_api.evidence_storage import _service_client, get_read_sas

    if not upload_storage.azure_enabled():
        raise ExportError("asset_unavailable", 503)
    prefix = f"_legacy_files/{attachment_id}/"
    container = _service_client(retry_total=1).get_container_client(
        upload_storage.container_name()
    )
    matches = list(islice(container.list_blobs(name_starts_with=prefix), 3))
    # Ambiguous companions must be resolved explicitly rather than choosing a file.
    files = [
        item
        for item in matches
        if getattr(item, "size", 0) > 0 and item.name.startswith(prefix)
    ]
    if len(files) != 1 or len(matches) >= 3:
        raise ExportError("asset_unavailable", 503)
    item = files[0]
    mime = mimetypes.guess_type(item.name)[0] or "application/octet-stream"
    suffix = item.name.rsplit(".", 1)[-1].lower()
    kind = (
        "powerpoint"
        if suffix in {"ppt", "pptx"}
        else "document"
        if suffix in {"doc", "docx"}
        else "video"
        if mime.startswith("video/")
        else "podcast"
        if mime.startswith("audio/")
        else "reading"
    )
    return {
        "url": get_read_sas(upload_storage.container_name(), item.name, ttl_minutes=5),
        "kind": kind,
    }


def grant(uri):
    identity = legacy_reference(uri)
    if identity is None:
        raise ExportError("invalid_asset", 400)
    try:
        return stored_attachment(identity[1])
    except AzureError:
        return public_attachment(identity[1])
    except ExportError as error:
        if error.code != "asset_unavailable":
            raise
        return public_attachment(identity[1])


def public_attachment(attachment_id):
    """The original public file, looked up by the exact already-authorised ID."""
    endpoint = "https://kentbusinesscollege.org/wp-json/wp/v2/media/" + attachment_id
    try:
        with httpx.Client(
            timeout=httpx.Timeout(15, connect=5),
            trust_env=False,
            follow_redirects=False,
        ) as client:
            with client.stream(
                "GET", endpoint, params={"_fields": "id,source_url,mime_type"}
            ) as response:
                if response.status_code != 200:
                    raise ValueError()
                data = bytearray()
                for chunk in response.iter_bytes(chunk_size=8192):
                    if len(data) + len(chunk) > 65536:
                        raise ValueError()
                    data.extend(chunk)
        payload = json.loads(data)
        uri = payload.get("source_url", "")
        parts = urlsplit(uri)
        if (
            str(payload.get("id")) != attachment_id
            or parts.scheme not in {"http", "https"}
            or parts.hostname not in COLLEGE_HOSTS
            or parts.username
            or parts.password
            or parts.port not in {None, 80, 443}
            or not parts.path.startswith("/wp-content/uploads/")
            or parts.query
            or parts.fragment
            or any(part in {".", ".."} for part in unquote(parts.path).split("/"))
            or "\\" in unquote(parts.path)
        ):
            raise ValueError()
        # Existing college media are public; use HTTPS even for old WP metadata.
        uri = "https://" + parts.hostname + parts.path
        mime = str(payload.get("mime_type") or "")
        suffix = parts.path.rsplit(".", 1)[-1].lower()
        kind = (
            "powerpoint"
            if suffix in {"ppt", "pptx"}
            else "document"
            if suffix in {"doc", "docx"}
            else "video"
            if mime.startswith("video/")
            else "podcast"
            if mime.startswith("audio/")
            else "reading"
        )
        return {"url": uri, "kind": kind}
    except (httpx.HTTPError, ValueError, TypeError, AttributeError):
        raise ExportError("asset_unavailable", 503) from None
