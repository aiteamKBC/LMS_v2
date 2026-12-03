"""Read-only cover grants for the exact image attached to a Source module."""

from urllib.parse import urlsplit

from .content import canonical_url, sign_asset
from .contract import ExportError
from .selectors import source_connection


def cover(config, module_id):
    from .live import allowed, module_row

    allowed(config, module_id)
    with source_connection() as conn:
        module_row(conn, module_id)
        row = conn.execute(
            "SELECT cover_image_url FROM curriculum.modules WHERE module_catalogue_id=%s", [module_id]
        ).fetchone()
    uri = canonical_url((row or {}).get("cover_image_url"))
    if not uri:
        raise ExportError("cover_unavailable", 404)
    parsed = urlsplit(uri)
    if (parsed.hostname or "").endswith(".blob.core.windows.net") and parsed.path.strip("/").split("/", 1)[
        0
    ] != "course-cover-images":
        raise ExportError("cover_unavailable", 422)
    result = sign_asset(config, {"uri": uri, "kind": "image"})
    return {**result, "schema_version": "2", "module_id": module_id}
