"""An operator authorizes exact media outside the web root. No request-supplied paths."""
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryFile
import json
import os
import stat
import time
from uuid import UUID, uuid5

from django.conf import settings

from . import schema
from .client import COLLECTIONS, StreamError
from .service import Asset

LIMIT = 12 * 1024**3
GENERAL = UUID("ea58d6fd-780d-4519-999b-604b65b2df9c")


def check(ok, code='permission_required'):
    if not ok:
        raise StreamError(code)


def private_root():
    path = Path(os.getenv('QUALITY_HUB_BUNNY_MEDIA_ROOT',''))
    check(path.is_absolute() and path.resolve(strict=True) == path and path.is_dir(),
          'private_media_root_required')
    check(path.parent != path, 'invalid_media_root')
    for key in ('BASE_DIR','MEDIA_ROOT','STATIC_ROOT'):
        configured = getattr(settings,key,None)
        if configured:
            forbidden = Path(configured).resolve()
            if key == 'BASE_DIR':
                forbidden = forbidden.parent
            check(path != forbidden and forbidden not in path.parents, 'private_media_root_required')
    if os.name != 'nt':
        check(not path.stat().st_mode & 0o077, 'private_media_permissions_required')
    return path


def safe_file(path, maximum):
    before = path.lstat()
    check(stat.S_ISREG(before.st_mode) and before.st_nlink == 1
          and 0 < before.st_size <= maximum and path.resolve(strict=True) == path, 'invalid_media')
    return before


def inspect_media(stream, size):
    # Check the MP4 movie header and declared duration. Export rights and cut
    # provenance still require an explicit operator review.
    def boxes(start, end):
        pos = start
        for _ in range(4096):
            if pos == end:
                return
            check(pos+8 <= end, 'invalid_mp4')
            stream.seek(pos)
            length = int.from_bytes(stream.read(4), 'big')
            kind = stream.read(4)
            header = 8
            if length == 1:
                length = int.from_bytes(stream.read(8), 'big')
                header = 16
            elif length == 0:
                length = end-pos
            check(header <= length <= end-pos, 'invalid_mp4')
            yield kind,pos+header,pos+length
            pos += length
        raise StreamError('invalid_mp4')
    top = list(boxes(0,size))
    check(top and top[0][0] == b'ftyp' and any(k==b'mdat' and b>a for k,a,b in top), 'invalid_mp4')
    movies = [(a,b) for k,a,b in top if k==b'moov']
    check(len(movies)==1,'invalid_mp4')
    headers = [(a,b) for k,a,b in boxes(*movies[0]) if k==b'mvhd']
    check(len(headers)==1,'invalid_mp4')
    start,end = headers[0]
    stream.seek(start)
    version=stream.read(1)
    check(version in (b'\x00',b'\x01'),'invalid_mp4')
    width = 4 if version==b'\x00' else 8
    check(start+8+3*width<=end,'invalid_mp4')
    stream.seek(start+4+2*width)
    scale = int.from_bytes(stream.read(4),'big')
    duration = int.from_bytes(stream.read(width),'big')
    check(scale > 0 and 0 < duration < 2**(8*width)-1,'invalid_mp4')
    return round(duration * 1000 / scale)


def content(filename, output=None):
    check(isinstance(filename,str) and filename and Path(filename).name==filename
          and not any(ch in filename for ch in ('/', chr(92), ':'))
          and filename.lower().endswith('.mp4'), 'invalid_file')
    path = private_root()/filename
    before = safe_file(path,LIMIT)
    h=sha256()
    with path.open('rb') as f:
        check(os.path.samestat(before,os.fstat(f.fileno())), 'source_changed')
        ms=inspect_media(f,before.st_size)
        f.seek(0)
        read=0
        while chunk:=f.read(1024*1024):
            read+=len(chunk)
            check(read <= before.st_size,'source_changed')
            h.update(chunk)
            if output is not None:
                output.write(chunk)
        check(read==before.st_size and before.st_mtime_ns==os.fstat(f.fileno()).st_mtime_ns,
              'source_changed')
    return h.hexdigest(),ms


def verify_database(db):
    with db.transaction():
        db.execute('SET TRANSACTION READ ONLY')
        db.execute('SET LOCAL search_path=pg_catalog')
        ident=schema.target(db)
        check(schema.inspect(db)=='installed','quality_hub_stream_schema_missing')
    return ident


def metadata(db, asset, actor):
    active=db.execute("""SELECT 1 FROM quality_hub.quality_user
        WHERE id=%s AND is_active AND (is_staff OR is_superuser)""",(actor,)).fetchone()
    check(active)
    route=db.execute('SELECT quality_hub.qh_stream_category(%s,%s)',
                     (asset.kind,asset.source_id)).fetchone()[0]
    check(route in COLLECTIONS,'source_requires_review')
    if asset.kind=='general':
        return route,'general',None
    if asset.kind=='clip':
        row=db.execute("""SELECT c.end_ms-c.start_ms,c.start_ms,c.end_ms,c.profile_key,
            r.id,r.provider,r.object_key,r.source_version,r.duration_ms
            FROM quality_hub.quality_videoclip c JOIN quality_hub.quality_recording r
            ON c.recording_id=r.id WHERE c.id=%s AND r.access_state='verified'""",
            (asset.source_id,)).fetchone()
    else:
        row=db.execute("""SELECT r.duration_ms,r.provider,r.object_key,r.source_version,r.interaction_id
            FROM quality_hub.quality_recording r WHERE r.id=%s AND r.access_state='verified'""",
            (asset.source_id,)).fetchone()
    check(row,'source_requires_review')
    return route,sha256(repr(row).encode()).hexdigest(),row[0]


@dataclass(frozen=True)
class Approval:
    target: str
    asset_id: str
    kind: str
    actor: str
    login_id: int
    route: str
    revision: str
    filename: str
    digest: str
    duration_ms: int
    expires: int

    @property
    def asset(self):
        return Asset(self.kind,UUID(self.asset_id))

    @contextmanager
    def media(self,asset):
        check(asset==self.asset)
        # Keep only the verified bytes open. A replacement on disk must never
        # alter a request in flight. Automatically removed even on exceptions.
        with TemporaryFile(dir=private_root()) as f:
            check(content(self.filename,f)==(self.digest,self.duration_ms),'source_changed')
            f.seek(0)
            yield f


def approve(db, *, target, kind, source_id, filename, actor, login_id, hours):
    check(verify_database(db)==target,'target_mismatch')
    check(login_id>0 and 1<=hours<=168 and actor.int, 'invalid_approval')
    check((source_id is None)==(kind=='general'), 'source_id_mismatch')
    digest,ms=content(filename)
    asset=Asset(kind, source_id if source_id is not None else uuid5(GENERAL,digest))
    route,revision,expected=metadata(db,asset,actor)
    check(expected is None or abs(expected-ms)<=250,'duration_mismatch')
    existing=db.execute("""SELECT requested_by_id,category,media_sha256,source_id,source_kind
        FROM quality_hub.quality_streamvideo
        WHERE (source_id=%s AND source_kind=%s) OR media_sha256=%s""",
        (asset.source_id,asset.kind,digest)).fetchone()
    check(not existing or existing==(actor,route,digest,asset.source_id,asset.kind), 'reservation_changed')
    grant=Approval(target,str(asset.source_id),kind,str(actor),login_id,route,revision,filename,
                   digest,ms,int(time.time())+hours*3600)
    path=private_root()/f'{asset.source_id}.json'
    try:
        fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    except FileExistsError:
        raise StreamError('approval_already_exists') from None
    with os.fdopen(fd,'w',encoding='utf-8') as f:
        json.dump(asdict(grant),f,sort_keys=True)
    return grant


def load(asset_id,login_id):
    path=private_root()/f'{asset_id}.json'
    try:
        safe_file(path,8192)
        grant=Approval(**json.loads(path.read_text(encoding='utf-8')))
        check(grant.asset_id==str(asset_id) and grant.login_id==login_id
              and time.time()<grant.expires and grant.route in COLLECTIONS
              and UUID(grant.actor).int and grant.asset.source_id==asset_id)
        return grant
    except (ValueError,TypeError,AttributeError,OSError):
        raise StreamError('permission_required') from None
