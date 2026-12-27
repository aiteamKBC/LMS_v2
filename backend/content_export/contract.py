"""Small inventory protocol. No learner accounts, storage URLs or answer keys."""

from __future__ import annotations

import hashlib
import hmac
import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime

from django.core import signing

SCHEMA_VERSION = "1"
MAX_MODULES = 10
MAX_PAGE_SIZE = 100
CURSOR_SECONDS = 900
SALT = "evidrise.content-export.inventory.v1"


class ExportError(Exception):
    def __init__(self, code, status=400):
        self.code = code
        self.status = status
        super().__init__(code)


@dataclass(frozen=True)
class ExportConfig:
    source_id: str
    token_hash: str
    modules: tuple[str, ...]
    expires_at: datetime

    @classmethod
    def from_env(cls, env):
        if env.get("EVIDRISE_EXPORT_ENABLED") != "1":
            raise ExportError("export_disabled", 503)
        source = env.get("EVIDRISE_EXPORT_SOURCE_ID", "")
        digest = env.get("EVIDRISE_EXPORT_TOKEN_SHA256", "")
        modules = tuple(
            sorted(
                {
                    x.strip()
                    for x in env.get("EVIDRISE_EXPORT_MODULE_IDS", "").split(",")
                    if x.strip()
                }
            )
        )
        try:
            expires = datetime.fromisoformat(env.get("EVIDRISE_EXPORT_EXPIRES_AT", ""))
        except ValueError:
            raise ExportError("export_misconfigured", 503) from None
        if (
            not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", source)
            or not re.fullmatch(r"[a-f0-9]{64}", digest)
            or not 1 <= len(modules) <= MAX_MODULES
            or any(not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", x) for x in modules)
            or expires.tzinfo is None
        ):
            raise ExportError("export_misconfigured", 503)
        return cls(source, digest, modules, expires)

    @property
    def scope(self):
        # Rotating credentials or changing the allowlist invalidates old cursors.
        return hashlib.sha256(
            json.dumps([self.source_id, self.token_hash, self.modules]).encode()
        ).hexdigest()

    def authenticate(self, authorization, now=None):
        scheme, _, token = authorization.partition(" ")
        digest = hashlib.sha256(token.encode()).hexdigest()
        if (
            scheme != "Bearer"
            or not 32 <= len(token) <= 512
            or not hmac.compare_digest(digest, self.token_hash)
            or (now or datetime.now(UTC)) >= self.expires_at
        ):
            raise ExportError("unauthorised", 401)


def revision(items):
    canonical = json.dumps(
        items, sort_keys=True, separators=(",", ":"), ensure_ascii=True
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


def encode_cursor(config, payload, kind):
    return signing.dumps(
        {"scope": config.scope, "kind": kind, **payload},
        salt=SALT,
        compress=True,
    )


def decode_cursor(config, token, kind):
    if len(token) > 16000:
        raise ExportError("invalid_cursor")
    try:
        payload = signing.loads(token, salt=SALT, max_age=CURSOR_SECONDS)
    except signing.SignatureExpired:
        raise ExportError("cursor_expired", 410) from None
    except (signing.BadSignature, ValueError, TypeError):
        raise ExportError("invalid_cursor") from None
    if (
        not isinstance(payload, dict)
        or payload.get("scope") != config.scope
        or payload.get("kind") != kind
    ):
        raise ExportError("invalid_cursor")
    return payload


def snapshot(config, items, page_size, cursor=""):
    """An edit between pages aborts this snapshot; clients may never commit it."""
    if not 1 <= page_size <= MAX_PAGE_SIZE:
        raise ExportError("invalid_page_size")
    fingerprint = revision(items)
    after = ""
    as_of = datetime.now(UTC).isoformat()
    if cursor:
        state = decode_cursor(config, cursor, "snapshot")
        if state.get("revision") != fingerprint:
            raise ExportError("snapshot_changed", 409)
        after, as_of = state["after"], state["as_of"]
    remaining = [item for item in items if item["external_id"] > after]
    page = remaining[:page_size]
    complete = len(remaining) <= page_size
    checkpoint = {"revisions": {x["external_id"]: x["revision"] for x in items}}
    next_cursor = (
        None
        if complete
        else encode_cursor(
            config,
            {"revision": fingerprint, "after": page[-1]["external_id"], "as_of": as_of},
            "snapshot",
        )
    )
    return {
        "schema_version": SCHEMA_VERSION,
        "source_id": config.source_id,
        "snapshot_id": fingerprint,
        "source_as_of": as_of,
        "items": page,
        "complete": complete,
        "next_cursor": next_cursor,
        "changes_cursor": encode_cursor(config, checkpoint, "changes")
        if complete
        else None,
    }


def changes(config, items, cursor):
    state = decode_cursor(config, cursor, "changes")
    previous = state.get("revisions")
    if not isinstance(previous, dict) or set(previous) - set(config.modules):
        raise ExportError("invalid_cursor")
    current = {x["external_id"]: x["revision"] for x in items}
    changed = [x for x in items if previous.get(x["external_id"]) != x["revision"]]
    # A physical removal is explicit. Missing pages/timeouts can never produce this.
    removed = [
        {
            "external_id": key,
            "entity_type": "module",
            "op": "delete",
            "revision": "missing",
        }
        for key in sorted(set(previous) - set(current))
    ]
    return {
        "schema_version": SCHEMA_VERSION,
        "source_id": config.source_id,
        "source_as_of": datetime.now(UTC).isoformat(),
        "items": changed + removed,
        "complete": True,
        "next_cursor": None,
        "changes_cursor": encode_cursor(config, {"revisions": current}, "changes"),
    }
