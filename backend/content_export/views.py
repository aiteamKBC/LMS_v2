"""Default-off service credential; session/staff identities never grant access."""

import os

import psycopg
from django.core.cache import cache
from django.http import JsonResponse
from django.views.decorators.cache import never_cache
from redis.exceptions import RedisError

from . import selectors
from .content import content_page, media_grant, native_engine
from .contract import (
    MAX_MODULES,
    MAX_PAGE_SIZE,
    SCHEMA_VERSION,
    ExportConfig,
    ExportError,
    changes,
    decode_cursor,
    snapshot,
)


def response(payload, status=200):
    result = JsonResponse(payload, status=status)
    result["Cache-Control"] = "private, no-store"
    result["Vary"] = "Authorization"
    result["X-Content-Type-Options"] = "nosniff"
    if status == 401:
        result["WWW-Authenticate"] = "Bearer"
    if status in (429, 503):
        result["Retry-After"] = "1" if status == 429 else "60"
    return result


@never_cache
def export(request, operation, module_id=None):
    try:
        config = ExportConfig.from_env(os.environ)
        config.authenticate(request.headers.get("Authorization", ""))
        if request.method != "GET":
            raise ExportError("method_not_allowed", 405)
        allowed = {
            "snapshot": {"cursor", "page_size"},
            "changes": {"cursor"},
            "capabilities": set(),
            "content": {"cursor", "page_size"},
            "media": {"component_id", "asset_id"},
        }
        if operation not in allowed:
            raise ExportError("not_found", 404)
        if set(request.GET) - allowed[operation] or any(
            len(request.GET.getlist(k)) != 1 for k in request.GET
        ):
            raise ExportError("invalid_parameters")
        if operation == "capabilities":
            return response(
                {
                    "schema_version": SCHEMA_VERSION,
                    "source_id": config.source_id,
                    "contract": "curriculum_content",
                    "max_page_size": MAX_PAGE_SIZE,
                    "max_modules": MAX_MODULES,
                    "module_count": len(config.modules),
                    "native_engine": native_engine(),
                    "snapshot_consistency": "revision_bound_abort_on_change",
                    "capabilities": {
                        "inventory": True,
                        "content": True,
                        "quizzes": True,
                        "media": True,
                        "legacy": False,
                        "writes": False,
                    },
                }
            )
        try:
            page_size = int(request.GET.get("page_size", "100"))
        except ValueError:
            raise ExportError("invalid_page_size") from None
        cursor = request.GET.get("cursor", "")
        if len(cursor) > 16000:
            raise ExportError("invalid_cursor")
        # Authenticate/validate before opening a source database connection.
        if operation == "changes" and not cursor:
            raise ExportError("cursor_required")
        if not 1 <= page_size <= MAX_PAGE_SIZE:
            raise ExportError("invalid_page_size")
        if cursor:
            decode_cursor(config, cursor, operation)
        # Shared cache in deployed ECS, one bucket per credential/scope. Failure
        # of the limiter fails closed rather than opening unrestricted DB reads.
        try:
            admitted = cache.add("evidrise-export:" + config.scope, 1, timeout=1)
        except (RedisError, OSError, ValueError):
            raise ExportError("rate_limiter_unavailable", 503) from None
        if not admitted:
            raise ExportError("rate_limited", 429)
        if module_id is not None and module_id not in config.modules:
            raise ExportError("outside_scope", 403)
        if operation == "content":
            return response(content_page(config, module_id, page_size, cursor))
        if operation == "media":
            if not request.GET.get("component_id") or not request.GET.get("asset_id"):
                raise ExportError("invalid_parameters")
            try:
                return response(
                    media_grant(
                        config,
                        module_id,
                        request.GET["component_id"],
                        request.GET["asset_id"],
                    )
                )
            except (ValueError, OSError):
                raise ExportError("asset_unavailable", 503) from None
        items = selectors.inventory(config)
        return response(
            snapshot(config, items, page_size, cursor)
            if operation == "snapshot"
            else changes(config, items, cursor)
        )
    except ExportError as exc:
        return response({"error": {"code": exc.code}}, exc.status)
    except psycopg.Error:
        # SQL exceptions can contain row values, SQL text and connection details.
        return response({"error": {"code": "source_database_unavailable"}}, 503)
