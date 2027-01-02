"""Opt-in, private Quality Hub clips. No human-review grants, full uploads or scores."""
from contextlib import contextmanager
from dataclasses import replace
from hashlib import sha256
import os
from pathlib import Path
import re
from tempfile import TemporaryFile
from uuid import UUID

from ...video.core import digest
from ..backend import delivery_service
from ..client import QUALITY_HUB_LIBRARY_ID, StreamError
from ..intake import LIMIT, check, inspect_media, metadata, safe_file, verify_database
from ..service import Asset
from ..studio_registry import SOURCE, ensure, register, stable, validate

MODEL = 'Qwen3-4B-Instruct-2507'
PROFILE = 'auto_private_v1'
HEX = re.compile('[a-f0-9]{64}')


def _can_send():
    # Use precisely the portal's private playback and upload switch.
    from ..studio_views import can_send
    return can_send()


def _owner(target):
    check(_can_send(), 'private_uploads_disabled')
    return bound_owner(target)


def bound_owner(target):
    # Identity only. All senders must additionally call _owner(), which enforces
    # the private upload feature gates. Receipt reconciliation uses no uploader.
    binding = os.environ.get('QUALITY_HUB_STUDIO_OWNER', '').split('|')
    check(len(binding) == 3 and target and binding[0] == target, 'owner_binding_required')
    try:
        login, actor = int(binding[1]), UUID(binding[2])
    except ValueError:
        raise StreamError('invalid_owner') from None
    check(actor.int and 0 < login < 2**63 and str(login) == binding[1], 'invalid_owner')
    return actor, login


def _active(db, target, owner):
    check(verify_database(db) == target and _owner(target) == owner, 'wrong_target_or_owner')
    check(db.execute("""SELECT 1 FROM quality_hub.quality_user
        WHERE id=%s AND is_active AND (is_staff OR is_superuser)""", (owner[0],)).fetchone(),
        'inactive_or_unknown_staff')


def _never(*args):
    raise StreamError('unexpected_media_access')


def check_ready(target: str) -> None:
    owner = _owner(target)
    with delivery_service(authorize=_never, open_media=_never) as service:
        _active(service.db, target, owner)
        check(service.client.library_id == QUALITY_HUB_LIBRARY_ID, 'wrong_video_library')
        # Read only. Abort before reserving evidence if destination names are ambiguous.
        service.client.collections()


def _fingerprint(tx, uid, polarity, owner, checksum, prompt, revision):
    return digest('automatic-v1', tx, uid, polarity, *owner, checksum, MODEL, prompt, revision)


def receipt_id(p):
    cut = p.cuts[0]
    return str(stable('clip', stable('recording', p.sha), cut.start, cut.end))


def _register(db, p, owner, checksum, version):
    cut = p.cuts[0]
    a, b = cut.start, cut.end
    sid, rec = stable('session', p.sha), stable('recording', p.sha)
    uid = UUID(receipt_id(p))
    with db.transaction():
        db.execute("SET LOCAL lock_timeout='2s'")
        db.execute("SET LOCAL statement_timeout='10s'")
        db.execute('SET LOCAL search_path=pg_catalog')
        # Reuse only Studio's source identity. The human-analysis path receives no cuts.
        register(db, replace(p, cuts=(), full=False), owner[0])
        check(db.execute("""SELECT id FROM quality_hub.quality_recording
            WHERE id=%s AND access_state='verified' FOR UPDATE""", (rec,)).fetchone(),
            'recording_unavailable')
        check(not db.execute("""SELECT 1 FROM quality_hub.quality_videoclip
            WHERE recording_id=%s AND start_ms<%s AND end_ms>%s AND id<>%s LIMIT 1""",
            (rec, b, a, uid)).fetchone(), 'clip_overlap')
        tx = ensure(db, 'transcript', stable('transcript', rec), interaction_id=sid, recording_id=rec,
                    source_system=SOURCE, source_key=p.sha, revision=1, fingerprint=p.transcript)
        seg = ensure(db, 'transcriptsegment', stable('segment', tx, a, b), transcript_id=tx,
                     ordinal=a, start_ms=a, end_ms=b, body=cut.text)
        fp = _fingerprint(tx, uid, cut.polarity, owner, checksum, version, p.transcript)
        analysis = ensure(db, 'analysis', stable('analysis', fp), interaction_id=sid, transcript_id=tx,
                          rubric_version=p.rubric, fingerprint=fp, model=MODEL, prompt_version=version)
        quote = ensure(db, 'evidencequote', stable('quote', analysis), analysis_id=analysis,
                       transcript_id=tx, segment_id=seg, start_ms=a, end_ms=b)
        ensure(db, 'videoclip', uid, recording_id=rec, interaction_id=sid, duration_ms=p.ms,
               start_ms=a, end_ms=b, profile_key=PROFILE, sentence_complete=True, automatic=True)
        ensure(db, 'moment', stable('moment', uid), analysis_id=analysis, moment_key=digest(uid),
               polarity=cut.polarity, transcript_id=tx, quote_id=quote, quote_start_ms=a, quote_end_ms=b,
               clip_id=uid, recording_id=rec, interaction_id=sid, clip_start_ms=a, clip_end_ms=b)
        _verify_clip(db, owner, Asset('clip', uid), cut.polarity, checksum, require_row=False)
    return Asset('clip', uid)


def _verify_clip(db, owner, asset, category, checksum, *, require_row):
    """Fail closed on a different owner, media, model, source, or concurrent decision."""
    check(category in ('positive', 'negative') and asset.kind == 'clip', 'unexpected_collection')
    route, _, _ = metadata(db, asset, owner[0])
    check(route == category, 'route_changed')
    rows = db.execute("""SELECT t.id, t.fingerprint, a.model, a.prompt_version, a.fingerprint,
                               c.recording_id, c.start_ms, c.end_ms, r.source_version, m.polarity
        FROM quality_hub.quality_videoclip c
        JOIN quality_hub.quality_recording r ON r.id=c.recording_id
        JOIN quality_hub.quality_moment m ON m.clip_id=c.id
        JOIN quality_hub.quality_analysis a ON a.id=m.analysis_id
        JOIN quality_hub.quality_transcript t ON t.id=m.transcript_id
        WHERE c.id=%s AND c.profile_key=%s AND c.automatic AND c.sentence_complete
          AND r.provider=%s AND r.access_state='verified'
          AND NOT EXISTS (SELECT 1 FROM quality_hub.quality_videoclip other
              WHERE other.recording_id=c.recording_id AND other.id<>c.id
                AND other.start_ms<c.end_ms AND other.end_ms>c.start_ms)
        LIMIT 2""", (asset.source_id, PROFILE, SOURCE)).fetchall()
    check(len(rows) == 1, 'ambiguous_clip')
    tx, revision, model, version, fp, rec, a, b, source, polarity = rows[0]
    check(rec == stable('recording', source) and tx == stable('transcript', rec)
          and asset.source_id == stable('clip', rec, a, b)
          and model == MODEL and category == polarity
          and fp == _fingerprint(tx, asset.source_id, category, owner, checksum, version, revision),
          'source_changed')
    found = db.execute("""SELECT source_kind,source_id,requested_by_id,category,media_sha256,library_id
        FROM quality_hub.quality_streamvideo WHERE media_sha256=%s OR (source_kind='clip' AND source_id=%s)
        """, (checksum, asset.source_id)).fetchall()
    check((not found and not require_row) or
          found == [('clip', asset.source_id, owner[0], category, checksum, QUALITY_HUB_LIBRARY_ID)],
          'conflicting_reservation')


@contextmanager
def _snapshot(media, checksum, duration):
    st = safe_file(media, LIMIT)
    h = sha256()
    with TemporaryFile(dir=media.parent) as copy, media.open('rb') as src:
        check(os.path.samestat(st, os.fstat(src.fileno())), 'source_changed')
        while block := src.read(1024 * 1024):
            check(copy.tell() + len(block) <= st.st_size, 'source_changed')
            h.update(block)
            copy.write(block)
        check(copy.tell() == st.st_size and h.hexdigest() == checksum, 'clip_digest_mismatch')
        check(abs(inspect_media(copy, st.st_size) - duration) <= 250, 'duration_mismatch')
        copy.seek(0)
        yield copy


def send(target: str, p, media: Path, checksum: str, prompt: str, preflight):
    check(not p.full and p.session == 'coaching_session' and p.rubric == 'session-v1'
          and len(p.cuts) == 1 and p.started and p.started.tzinfo is not None, 'clip_only')
    cut = p.cuts[0]
    check(all(isinstance(h, str) and HEX.fullmatch(h) for h in (checksum, prompt, p.transcript, p.sha))
          and p.sha != checksum and cut.polarity in ('positive', 'negative')
          and 0 <= cut.start < cut.end <= p.ms and 1000 <= cut.end-cut.start <= 45000
          and cut.end-cut.start < p.ms and 0 < len(cut.text.strip()) <= 12000
          and '\x00' not in cut.text, 'invalid_auto_clip')
    owner = _owner(target)
    preflight()
    with _snapshot(media, checksum, cut.end-cut.start) as stream:
        def authorize(actor, requested, category):
            preflight()
            check(_owner(target) == owner and actor == owner[0] and requested == asset
                  and category == cut.polarity, 'policy_changed')
            _verify_clip(service.db, owner, asset, category, checksum, require_row=False)
            return True

        @contextmanager
        def open_media(requested):
            check(requested == asset, 'unexpected_media_access')
            stream.seek(0)
            yield stream

        with delivery_service(authorize=authorize, open_media=open_media) as service:
            validate(service.db, p, target, *owner)
            preflight()
            check(_owner(target) == owner, 'policy_changed')
            # The schema limits prompt_version to forty characters.
            asset = _register(service.db, p, owner, checksum, prompt[:40])
            result = service.submit(owner[0], asset, verified_digest=checksum)
            _verify_clip(service.db, owner, asset, cut.polarity, checksum, require_row=True)
            return str(asset.source_id), result.state


def refresh(target: str, uid: str, preflight):
    owner = _owner(target)
    asset = Asset('clip', UUID(uid))
    preflight()

    def authorize(actor, requested, category):
        preflight()
        check(_owner(target) == owner and actor == owner[0] and requested == asset, 'policy_changed')
        _verify_clip(service.db, owner, asset, category, checksum, require_row=True)
        return True

    with delivery_service(authorize=authorize, open_media=_never) as service:
        _active(service.db, target, owner)
        row = service.db.execute("""SELECT media_sha256 FROM quality_hub.quality_streamvideo
            WHERE clip_id=%s AND requested_by_id=%s""", (asset.source_id, owner[0])).fetchone()
        check(row, 'missing_automatic_clip')
        checksum = row[0]
        return service.refresh(owner[0], asset).state
