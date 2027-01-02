"""Private Quality Hub Bunny Stream transport. The caller owns access and retry policy."""
from __future__ import annotations

import os
import re
from typing import BinaryIO
from uuid import UUID

import requests
from django.conf import settings

QUALITY_HUB_LIBRARY_ID = 857938

COLLECTIONS = {
    "positive": "Positive Moments",
    "negative": "Negative Moments",
    "general": "General Videos",
    "live": "Live sessions",
    "coaching": "Coaching Sessions",
}


class StreamError(Exception):
    """Safe error code. Never include headers, access keys, response bodies or URLs."""


def _guid(value: object) -> UUID:
    if isinstance(value, UUID) and value.int:
        return value
    if isinstance(value, str) and re.fullmatch(
        r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", value
    ):
        result = UUID(value)
        if result.int:
            return result
    raise StreamError("invalid_guid")


def _name_key(name: str) -> str:
    # Used to spot lookalikes, never to select a destination.
    return " ".join(name.split()).casefold()


class BunnyClient:
    def __init__(self, library_id: int, api_key: str, *, session=None):
        if type(library_id) is not int or library_id != QUALITY_HUB_LIBRARY_ID:
            raise StreamError("invalid_library_id")
        if not isinstance(api_key, str) or not re.fullmatch(r"[!-~]+", api_key):
            raise StreamError("invalid_stream_key")
        self._network_transport = session is None
        self._library_id = library_id
        self._api_key = api_key
        if session is None:
            # A new requests Session does not retry. Ignore proxy and .netrc credentials.
            session = requests.Session()
            session.trust_env = False
        self._session = session

    def close(self):
        if self._network_transport:
            self._session.close()

    @property
    def library_id(self) -> int:
        return self._library_id

    @classmethod
    def from_env(cls) -> BunnyClient:
        raw = os.environ.get("QUALITY_HUB_BUNNY_LIBRARY_ID", str(QUALITY_HUB_LIBRARY_ID))
        if raw != str(QUALITY_HUB_LIBRARY_ID):
            raise StreamError("invalid_library_id")
        return cls(int(raw), os.environ.get("QUALITY_HUB_BUNNY_API_KEY", ""))

    def _request(self, method: str, path: str, **kwargs) -> dict:
        if self._network_transport and (
            not settings.configured or getattr(settings, "INTEGRATIONS_TEST_MODE", True)
        ):
            raise StreamError("external_stream_disabled")
        if method != "GET" and os.environ.get("QUALITY_HUB_BUNNY_UPLOADS_ENABLED") != "true":
            raise StreamError("uploads_disabled")
        headers = {"AccessKey": self._api_key, "Accept": "application/json"}
        if method == "PUT":
            headers["Content-Type"] = "application/octet-stream"
        url = f"https://video.bunnycdn.com/library/{self.library_id}/{path}"
        try:
            response = self._session.request(
                method, url, headers=headers, allow_redirects=False,
                timeout=(5, 120 if method == "PUT" else 30), **kwargs
            )
            if not 200 <= response.status_code < 300:
                raise StreamError("stream_http_error")
            data = response.json()
            if not isinstance(data, dict):
                raise StreamError("invalid_stream_response")
            return data
        except (requests.RequestException, OSError, ValueError, TypeError, OverflowError):
            # Do not propagate a requests exception, which can retain the full request.
            pass
        raise StreamError("stream_transport_or_json_error")

    def _identity(self, item: dict) -> UUID:
        if (not isinstance(item, dict) or type(item.get("videoLibraryId")) is not int
                or item["videoLibraryId"] != self.library_id):
            raise StreamError("wrong_video_library")
        return _guid(item.get("guid"))

    def collections(self) -> dict[str, UUID]:
        """Inspect the entire library, including later pages that could contain duplicates."""
        targets = {_name_key(v): k for k, v in COLLECTIONS.items()}
        found, seen = {}, set()
        total = None
        for page in range(1, 1001):
            data = self._request("GET", "collections", params={"page": page, "itemsPerPage": 100})
            count, items = data.get("totalItems"), data.get("items")
            if (type(data.get("currentPage")) is not int or data["currentPage"] != page
                    or type(count) is not int or not 0 <= count <= 100000
                    or (total is not None and total != count)
                    or not isinstance(items, list) or len(items) > 100
                    or len(seen) + len(items) > count):
                raise StreamError("inconsistent_collection_pages")
            total = count
            for item in items:
                guid = self._identity(item)
                if guid in seen:
                    raise StreamError("duplicate_collection_guid")
                seen.add(guid)
                name = item.get("name")
                if not isinstance(name, str) or not name.strip():
                    raise StreamError("invalid_collection_name")
                route = targets.get(_name_key(name))
                if route is None:
                    continue
                if route in found or name != COLLECTIONS[route]:
                    raise StreamError("ambiguous_collection_" + route)
                found[route] = guid
            if len(seen) == total:
                break
            if not items:
                raise StreamError("incomplete_collection_pages")
        else:
            raise StreamError("too_many_collection_pages")
        for route in COLLECTIONS:
            if route not in found:
                raise StreamError("missing_collection_" + route)
        return {route: found[route] for route in COLLECTIONS}

    def create(self, collection_id: UUID, title: str) -> UUID:
        collection = _guid(collection_id)
        if not isinstance(title, str) or not title.strip() or not title.isprintable():
            raise StreamError("invalid_video_title")
        item = self._request("POST", "videos", json={"title": title, "collectionId": str(collection)})
        guid = self._identity(item)
        if _guid(item.get("collectionId")) != collection:
            raise StreamError("wrong_video_collection")
        return guid

    def put(self, video_id: UUID, stream: BinaryIO) -> None:
        video = _guid(video_id)
        try:
            if not isinstance(stream.read(0), bytes):
                raise StreamError("binary_stream_required")
        except (AttributeError, TypeError, OSError, ValueError):
            pass
        else:
            result = self._request("PUT", f"videos/{video}", data=stream)
            if result.get("success") is not True:
                raise StreamError("upload_not_confirmed")
            return
        raise StreamError("binary_stream_required")

    def status(self, video_id: UUID, collection_id: UUID) -> int:
        video, collection = _guid(video_id), _guid(collection_id)
        item = self._request("GET", f"videos/{video}")
        if self._identity(item) != video:
            raise StreamError("wrong_video_guid")
        if _guid(item.get("collectionId")) != collection:
            raise StreamError("wrong_video_collection")
        status = item.get("status")
        if type(status) is not int or status < 0:
            raise StreamError("invalid_video_status")
        return status
