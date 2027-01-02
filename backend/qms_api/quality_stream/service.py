"""On-demand, backend-only delivery. No scheduler or browser-facing credentials."""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import os
from typing import BinaryIO, Callable, ContextManager
from uuid import UUID

import psycopg
from psycopg.pq import TransactionStatus

from .client import BunnyClient, COLLECTIONS, QUALITY_HUB_LIBRARY_ID, StreamError


@dataclass(frozen=True)
class Asset:
    kind: str  # clip, recording, or an approved standalone general asset
    source_id: UUID  # stable server-side ID of the exact media revision

    def __post_init__(self):
        if self.kind not in ('clip', 'recording', 'general') or not isinstance(
            self.source_id, UUID
        ) or not self.source_id.int:
            raise StreamError("invalid_asset")


@dataclass(frozen=True)
class Delivery:
    id: UUID
    category: str
    collection_id: UUID
    video_id: UUID | None
    state: str


class StreamService:
    def __init__(self, connection: psycopg.Connection, *,
                 authorize: Callable[[UUID, Asset, str], bool],
                 open_media: Callable[[Asset], ContextManager[BinaryIO]],
                 client: BunnyClient | None = None):
        self.db = connection
        self.client = client if client is not None else BunnyClient.from_env()
        self.authorize = authorize
        self.open_media = open_media

    def _check_connection(self):
        # Save the reservation durably before any remote write, outside request transactions.
        if not self.db.autocommit or self.db.info.transaction_status != TransactionStatus.IDLE:
            raise StreamError('dedicated_autocommit_connection_required')

    def _route(self, actor: UUID, asset: Asset) -> str:
        if self.client.library_id != QUALITY_HUB_LIBRARY_ID:
            raise StreamError("wrong_video_library")
        if not isinstance(actor, UUID) or not actor.int:
            raise StreamError("invalid_actor")
        value = self.db.execute(
            "SELECT quality_hub.qh_stream_category(%s, %s)",
            (asset.kind, asset.source_id)
        ).fetchone()[0]
        if value not in COLLECTIONS:
            raise StreamError('source_requires_review')
        if self.authorize(actor, asset, value) is not True:
            raise StreamError('permission_required')
        return value

    def _existing(self, asset: Asset) -> Delivery | None:
        row = self.db.execute("""
            SELECT id, category, collection_id, video_id, state
            FROM quality_hub.quality_streamvideo WHERE source_kind=%s AND source_id=%s
            """, (asset.kind, asset.source_id)).fetchone()
        return Delivery(*row) if row else None

    def _read(self, asset: Asset, category: str) -> Delivery:
        delivery = self._existing(asset)
        if delivery is None or delivery.category != category:
            raise StreamError('missing_or_changed_route')
        return delivery

    def _check_enabled(self):
        if os.environ.get('QUALITY_HUB_BUNNY_UPLOADS_ENABLED') != 'true':
            raise StreamError('uploads_disabled')

    def submit(self, actor: UUID, asset: Asset, *, verified_digest: str | None = None) -> Delivery:
        """The authenticated backend resolves the source, never a browser-supplied file path."""
        self._check_enabled()
        self._check_connection()
        category = self._route(actor, asset)
        if self._existing(asset) is not None:
            return self._read(asset, category)
        if asset.kind == 'clip' and self.db.execute(
            "SELECT video_key FROM quality_hub.quality_videoclip WHERE id=%s",
            (asset.source_id,)
        ).fetchone()[0] is not None:
            raise StreamError('existing_provider_reference')
        destination = self.client.collections()[category]
        with self.open_media(asset) as stream:
            if not stream.seekable() or stream.seek(0, 2) <= 0:
                raise StreamError('empty_or_unseekable_source')
            stream.seek(0)
            if not isinstance(stream.read(0), bytes):
                raise StreamError('binary_source_required')
            # An approved media resolver returns only bytes it has checked against
            # the server-side digest. Other internal clients must hash their stream.
            if verified_digest is None:
                digest = sha256()
                while chunk := stream.read(1024*1024):
                    digest.update(chunk)
                stream.seek(0)
                verified_digest = digest.hexdigest()
            self._check_connection()
            row = self.db.execute("""
                INSERT INTO quality_hub.quality_streamvideo
                    (source_kind,source_id,category,library_id,collection_id,requested_by_id,media_sha256)
                VALUES (%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT DO NOTHING RETURNING id
                """, (asset.kind, asset.source_id, category, self.client.library_id,
                      destination, actor, verified_digest)).fetchone()
            if not row:
                return self._read(asset, category)
            reservation = row[0]
            try:
                self._check_enabled()
                if self._route(actor, asset) != category:
                    raise StreamError("source_changed")
                # Stable, non-personal title supports reconciliation after an uncertain POST.
                video = self.client.create(destination, f'QH-{category}-{reservation}')
                saved = self.db.execute("""
                    UPDATE quality_hub.quality_streamvideo SET video_id=%s,state='reserved'
                    WHERE id=%s AND state='creating' RETURNING id
                    """, (video, reservation)).fetchone()
                if not saved:
                    raise StreamError('reservation_changed')
                self._check_enabled()
                if self._route(actor, asset) != category:
                    raise StreamError("source_changed")
                self._check_connection()
                self.client.put(video, stream)
                saved = self.db.execute("""
                    UPDATE quality_hub.quality_streamvideo SET state='processing'
                    WHERE id=%s AND state='reserved' AND video_id=%s RETURNING id
                    """, (reservation, video)).fetchone()
                if not saved:
                    raise StreamError('reservation_changed')
            except Exception:
                # No second POST or PUT on uncertain outcomes. Keep the stored GUID if known.
                self.db.execute("""
                    UPDATE quality_hub.quality_streamvideo SET state='review'
                    WHERE id=%s AND state IN ('creating','reserved')
                    """, (reservation,))
                raise
        return self._read(asset, category)

    def refresh(self, actor: UUID, asset: Asset) -> Delivery:
        """At most one status GET per requested check. Never creates or uploads a video."""
        self._check_connection()
        category = self._route(actor, asset)
        delivery = self._read(asset, category)
        if delivery.state not in ('processing', 'ready'):
            return delivery
        # These are Get Video model statuses, not webhook event numbers.
        status = self.client.status(delivery.video_id, delivery.collection_id)
        if self._route(actor, asset) != category:
            raise StreamError('source_changed')
        if delivery.state == 'ready':
            if status != 4:
                raise StreamError('provider_not_ready')
            return delivery
        if status not in (4, 5, 6):
            return delivery
        state = 'ready' if status == 4 else 'failed'
        with self.db.transaction():
            changed = self.db.execute("""
                UPDATE quality_hub.quality_streamvideo SET state=%s
                WHERE id=%s AND state='processing' RETURNING id
                """, (state, delivery.id)).fetchone()
            if changed and state == 'ready' and asset.kind == 'clip':
                updated = self.db.execute("""
                    UPDATE quality_hub.quality_videoclip
                       SET library_key=%s,video_key=%s,state='ready'
                     WHERE id=%s AND state='planned' AND video_key IS NULL RETURNING id
                    """, (str(self.client.library_id), str(delivery.video_id), asset.source_id)).fetchone()
                if not updated:
                    raise StreamError('clip_changed')
        return self._read(asset, category)
