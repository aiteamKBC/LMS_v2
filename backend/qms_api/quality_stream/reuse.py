"""Resolve exact whole assets and keep external references. No media transfer between libraries."""
from hashlib import sha256
import unicodedata
from . import source_schema
from .service import Delivery
from .intake import metadata
import base64
import binascii
from dataclasses import dataclass
import os
import re
import time
from uuid import UUID

from django.conf import settings
import requests

from .client import StreamError, QUALITY_HUB_LIBRARY_ID as HUB, _guid
from .intake import check

PREFIX='QUALITY_HUB_BUNNY_'
MAX_PAGES=100
CURRICULUM=798153
COACHES=822010
DEFAULT_SOURCES=f'Curriculum={CURRICULUM},Coaches={COACHES}'


@dataclass(frozen=True)
class Library:
    name: str
    number: int

    def setting(self,key):
        return os.environ.get(f'{PREFIX}SRC_{self.number}_{key}','')

    def read_key(self):
        key=self.setting('READ_KEY')
        check(re.fullmatch(r'[!-~]+',key) and key!=os.getenv(PREFIX+'API_KEY'),
              'dedicated_source_read_key_required')
        return key

    def signing_key(self):
        key=self.setting('EMBED_TOKEN_KEY')
        check(self.setting('PRIVATE_CONFIRMED')=='true' and len(key)>=16 and key.strip()==key
              and key not in (self.read_key(),os.getenv(PREFIX+'API_KEY'),os.getenv(PREFIX+'EMBED_TOKEN_KEY')),
              'source_private_player_required')
        return key

    def playable(self):
        try:
            self.signing_key()
            return not getattr(settings,'INTEGRATIONS_TEST_MODE',True)
        except StreamError:
            return False

    def read(self,video=None,params=None):
        return self._get('videos',video,params)

    def collections(self,collection_id=None,params=None):
        return self._get('collections',collection_id,params)

    def _get(self,resource,uid,params):
        check(resource in ('videos','collections'),'invalid_source_resource')
        suffix=f'/{_guid(uid)}' if uid else ''
        url=f'https://video.bunnycdn.com/library/{self.number}/{resource}{suffix}'
        result=transport('GET',url,headers={'AccessKey':self.read_key()},params=params)
        check(isinstance(result,dict),'invalid_source_response')
        return result


def transport(method,url,**kwargs):
    check(not getattr(settings,'INTEGRATIONS_TEST_MODE',True),'external_stream_disabled')
    check(method=='GET','read_only')
    try:
        with requests.Session() as session:
            session.trust_env=False
            with session.request(method,url,timeout=(4,18),allow_redirects=False,**kwargs) as response:
                if response.status_code==200:
                    return response.json()
    except (requests.RequestException,OSError,ValueError,TypeError,OverflowError):
        pass
    raise StreamError('source_read_unavailable')


def libraries(route):
    """Server-configured priority. Never accept a host or an unlisted ID from a client."""
    config=os.getenv(PREFIX+'SOURCES',DEFAULT_SOURCES).strip()
    check(config and config!='off','source_libraries_not_configured')
    result=[]
    for entry in config.split(','):
        pair=re.fullmatch(r'([A-Za-z][A-Za-z0-9_-]{0,35})=([1-9][0-9]{0,14})',entry.strip())
        check(pair,'invalid_library_list')
        lib=Library(pair[1],int(pair[2]))
        check(lib.number!=HUB and not any(x.number==lib.number or
             x.name.lower()==lib.name.lower() for x in result),'duplicate_or_destination_library')
        result.append(lib)
    check(len(result)<=24,'too_many_libraries')
    preferred={'coaching':COACHES,'live':CURRICULUM}.get(route)
    aliases={'coaching':('coaches',),'live':('curriculum','livesessions')}.get(route,())
    return sorted(result,key=lambda lib:(lib.number!=preferred,lib.name.lower() not in aliases))


def checksum(value):
    if not isinstance(value,str):
        return None
    if re.fullmatch('[0-9a-fA-F]{64}',value):
        return value.lower()
    if re.fullmatch(r'[a-zA-Z0-9+/_-]{43}=?',value):
        try:
            raw=base64.b64decode(value[:43]+'=',altchars=b'-_',validate=True)
            if len(raw)==32:
                return raw.hex()
        except (ValueError,binascii.Error):
            pass
    return None


def identify(item,library):
    check(isinstance(item,dict) and type(item.get('videoLibraryId')) is int
          and item['videoLibraryId']==library,'wrong_library')
    return _guid(item.get('guid'))


def listed(library,reader,search=None,collection_id=None):
    """Every advertised page must be consistent before an absence is usable."""
    seen=set()
    total=None
    for page in range(1,MAX_PAGES+1):
        params={'page':page,'itemsPerPage':1000}
        if search is not None:
            params['search']=search
        if collection_id is not None:
            params['collection']=str(_guid(collection_id))
        data=reader(params=params)
        rows,count=data.get('items'),data.get('totalItems')
        check(type(data.get('currentPage')) is int and data['currentPage']==page
              and type(count) is int and 0<=count<=100000 and (total is None or count==total)
              and isinstance(rows,list) and len(rows)<=1000 and len(seen)+len(rows)<=count,
              'inconsistent_video_pages')
        total=count
        for row in rows:
            guid=identify(row,library)
            check(guid not in seen,'duplicate_page_record')
            seen.add(guid)
            yield row
        if total==len(seen):
            return
        check(rows,'incomplete_video_pages')
    raise StreamError('video_page_limit')


def matches(library,reader,sha):
    hits=[]
    unknown=0
    for row in listed(library,reader):
        value=checksum(row.get('originalHash'))
        if not value:
            unknown+=1
        elif value==sha:
            hits.append(row)
    return hits,unknown


def source_for(number,name=None):
    src=next((lib for lib in libraries('') if lib.number==number),None)
    check(src and (not name or src.name==name),'source_not_allowed')
    return src


def verified_source(lib,video,sha=None):
    # Playback needs a ready encoded video, not a downloadable original file.
    item=lib.read(video)
    check(identify(item,lib.number)==video,'source_video_mismatch')
    value=checksum(item.get('originalHash'))
    check(value and (sha is None or value==sha),'source_hash_missing_or_changed')
    check(item.get('status')==4,'source_unavailable')
    return item


def collection(item):
    value=item.get('collectionId')
    return _guid(value) if value else None



def label(value,limit):
    """Only human-readable provider labels. Never persist a URL or terminal control sequence."""
    if not isinstance(value,str) or len(value)>limit or '://' in value:
        return None
    value=''.join(c if not unicodedata.category(c).startswith('C') else ' ' for c in value)
    return ' '.join(value.split()) or None


def session_number(title):
    # Dates, material numbers, upload position and week labels are not session numbers.
    if not title:
        return None
    matches=re.findall(r'(?<![^\W_])(?:session|جلسة|الجلسة)[\s._:#-]*(?:no\.?\s*)?([0-9٠-٩]{1,3})(?![^\W_]|[.][0-9]|\s*[-/&]\s*[0-9])',title,re.I)
    if len(matches)==1 and int(matches[0]) and len(re.findall(
            r'(?<![^\W_])(?:session|جلسة|الجلسة)(?![^\W_\d])',title,re.I))==1:
        return int(matches[0])
    return None


def subject(lib,uid):
    data=lib.collections(uid)
    check(identify(data,lib.number)==uid,'wrong_source_collection')
    name=label(data.get('name'),512)
    check(name,'missing_collection_name')
    return name


def describe(lib,item):
    """Resolve remote metadata before opening any write transaction."""
    coll=collection(item)
    return (coll,subject(lib,coll) if coll else None,label(item.get('title'),1024))


def browse_subjects(lib):
    for row in listed(lib.number,lib.collections):
        name=label(row.get('name'),512)
        if name:
            yield name,_guid(row['guid'])


def browse_sessions(lib,uid):
    rows=[]
    for row in listed(lib.number,lib.read,collection_id=uid):
        check(collection(row)==uid,'wrong_source_collection')
        title=label(row.get('title'),1024)
        number=session_number(title)
        rows.append((number,title,_guid(row['guid']),row.get('status')==4))
    return sorted(rows,key=lambda row:(row[0] is None, row[0] or 0, (row[1] or '').casefold(),row[2]))


def find_source(route,sha):
    unknown=0
    for lib in libraries(route):
        hits,missing=matches(lib.number,lib.read,sha)
        unknown+=missing
        check(len(hits)<=1,'ambiguous_source_use_guid')
        if hits:
            video=_guid(hits[0]['guid'])
            return lib,video,verified_source(lib,video,sha)
    check(not unknown,'source_hashes_incomplete')
    return None


def hub_matches(client,sha):
    def reader(params):
        return client._request('GET','videos',params=params)
    rows,unknown=matches(HUB,reader,sha)
    check(not unknown or rows,'quality_hub_hashes_incomplete')
    return rows


def require_map(db):
    with db.transaction():
        db.execute('SET LOCAL search_path=pg_catalog')
        check(source_schema.inspect(db)=='installed','source_map_migration_pending')


def save(db,asset,actor,login_id,sha,ms,route,lib,video,item,location):
    """Called inside a transaction. Never overwrite conflicting ownership or routing."""
    check(db.info.transaction_status.name=='INTRANS','map_transaction_required')
    check(identify(item,lib.number)==video and checksum(item.get('originalHash'))==sha
          and item.get('status')==4 and lib.number!=HUB,'source_changed')
    check(location[0]==collection(item),'source_changed')
    current,revision,duration=metadata(db,asset,actor)
    check(current==route and (duration is None or abs(duration-ms)<=250),'source_changed')
    check(not db.execute("""SELECT 1 FROM quality_hub.quality_streamvideo
        WHERE source_id=%s OR media_sha256=%s""",(asset.source_id,sha)).fetchone(),
        'already_managed_in_quality_hub')
    values=(asset.source_id,asset.kind,route,lib.number,lib.name,video,sha,revision,actor,login_id)
    inserted=db.execute("""INSERT INTO quality_hub.quality_video_source_map
        (source_id,source_kind,category,library_id,library_name,video_id,media_sha256,source_revision,
         requested_by_id,login_id,duration_ms,collection_id,collection_name,video_title)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING source_id""",
        (*values,ms,*location)).fetchone()
    if not inserted:
        found=db.execute("""SELECT source_id,source_kind,category,library_id,library_name,video_id,
            media_sha256,source_revision,requested_by_id,login_id FROM quality_hub.quality_video_source_map
            WHERE source_id=%s AND state<>'revoked' FOR UPDATE""",(asset.source_id,)).fetchone()
        check(found==values,'existing_or_revoked_mapping_requires_review')
        db.execute("""UPDATE quality_hub.quality_video_source_map SET state='verified',
           checked_at=clock_timestamp(),collection_id=%s,collection_name=%s,video_title=%s
           WHERE source_id=%s""", (*location,asset.source_id))
    return Delivery(asset.source_id,route,collection(item),video,'linked')


def publish(service,grant):
    asset,actor=grant.asset,UUID(grant.actor)
    route=service._route(actor,asset)
    if service._existing(asset):
        return service._read(asset,route)
    require_map(service.db)
    db=service.db
    existing=db.execute("""SELECT source_id,library_id,library_name,video_id,requested_by_id,login_id,
        category,media_sha256,state FROM quality_hub.quality_video_source_map
        WHERE source_id=%s OR media_sha256=%s""",(asset.source_id,grant.digest)).fetchall()
    if existing:
        check(len(existing)==1,'mapping_conflict')
        uid,number,label,video,owner,login,category,sha,state=existing[0]
        check((uid,owner,login,category,sha)==(asset.source_id,actor,grant.login_id,route,grant.digest)
              and state!='revoked','mapping_conflict')
        lib=source_for(number,label)
        item=verified_source(lib,video,grant.digest)
    else:
        hit=find_source(route,grant.digest)
        if hit is None:
            # Local uploads of full coaching and live recordings are never allowed.
            check(asset.kind=='general' and route=='general','no_match_session_not_uploaded')
            from .studio_views import can_send
            check(can_send(),'uploads_disabled')
            check(not hub_matches(service.client,grant.digest),'quality_hub_match_requires_review')
            return service.submit(actor,asset,verified_digest=grant.digest)
        lib,video,item=hit
    location=describe(lib,item)
    check(service._route(actor,asset)==route,'source_changed')
    with db.transaction():
        db.execute("SET LOCAL lock_timeout='2s'")
        return save(db,asset,actor,grant.login_id,grant.digest,grant.duration_ms,route,lib,video,item,location)


def visible_links(db,login_id,only=None):
    if not source_schema.present(db):
        return {}
    rows=db.execute("""SELECT m.source_id,m.source_kind,m.category,m.library_id,m.library_name,
            m.video_id,m.collection_id,m.duration_ms,m.created_at,m.checked_at,m.state,m.media_sha256,
            m.requested_by_id,m.source_revision,i.starts_at,s.session_type,m.collection_name,m.video_title
        FROM quality_hub.quality_video_source_map m
        JOIN quality_hub.quality_user u ON u.id=m.requested_by_id
        LEFT JOIN quality_hub.quality_recording r ON r.id=m.recording_id
        LEFT JOIN quality_hub.quality_interaction i ON i.id=r.interaction_id
        LEFT JOIN quality_hub.quality_session s ON s.id=i.id
        WHERE m.login_id=%s AND m.state<>'revoked' AND u.is_active AND (u.is_staff OR u.is_superuser)
          AND (%s::uuid IS NULL OR m.source_id=%s)
          AND quality_hub.qh_stream_category(m.source_kind,m.source_id)=m.category
          AND NOT EXISTS (SELECT 1 FROM quality_hub.quality_streamvideo v
                          WHERE v.source_id=m.source_id OR v.media_sha256=m.media_sha256)
        ORDER BY m.created_at DESC LIMIT 2001""",(login_id,only,only)).fetchall()
    check(len(rows)<=2000,'narrow_library_scope')
    result={}
    for row in rows:
        uid,kind,route,number,name,video,coll,ms,created,checked,state,sha,actor,revision,when,session,subject_name,title=row
        try:
            src=source_for(number,name)
            src.read_key()
            playable=src.playable()
            enabled=True
        except StreamError:
            enabled=playable=False
        label={'live_session':'Live session','progress_review':'Progress review',
               'monthly_coaching':'Monthly coaching','coaching_session':'Coaching session'}.get(session)
        item=dict(id=str(uid),category=route,state='linked' if state=='verified' else 'unavailable',
            demo=False,duration=ms,offset=None,started=when.isoformat() if when else None,session=label,
            created=created.isoformat(),checkable=enabled,playable=playable,origin='external',
            library=name,libraryId=str(number),videoId=str(video),collectionId=str(coll) if coll else None,
            collectionName=subject_name,videoTitle=title,
            sessionNumber=session_number(title) if route=='live' else None,checked=checked.isoformat())
        result[uid]=(item,video,(actor,kind,sha,revision))
    return result


def recheck(db,login_id,uid,entry,play):
    """Refresh the actual collection, recheck access after the GET and sign only the mapped ID."""
    from .service import Asset
    item,video,(actor,kind,sha,revision)=entry
    lib=source_for(int(item['libraryId']),item['library'])
    if play:
        check(lib.playable(),'source_private_player_required')
    check(metadata(db,Asset(kind,uid),actor)[:2]==(item['category'],revision),'source_changed')
    try:
        data=verified_source(lib,video,sha)
        location=describe(lib,data)
    except StreamError:
        db.execute("""UPDATE quality_hub.quality_video_source_map SET state='unavailable',
            checked_at=clock_timestamp() WHERE source_id=%s AND login_id=%s AND state<>'revoked'
            AND video_id=%s AND library_id=%s""",(uid,login_id,video,lib.number))
        if play:
            raise StreamError('source_unavailable') from None
        return {'state':'unavailable'}
    with db.transaction():
        row=db.execute("""UPDATE quality_hub.quality_video_source_map SET collection_id=%s,collection_name=%s,video_title=%s,
            checked_at=clock_timestamp(),state='verified' WHERE source_id=%s AND login_id=%s
            AND state<>'revoked' AND media_sha256=%s AND video_id=%s AND library_id=%s
            AND requested_by_id=%s AND source_revision=%s RETURNING source_id""",
            (*location,uid,login_id,sha,video,lib.number,actor,revision)).fetchone()
        check(row)
        current=visible_links(db,login_id,uid).get(uid)
        check(current and current[1:]==entry[1:] and current[0]['library']==lib.name and
              current[0]['libraryId']==str(lib.number) and current[0]['category']==item['category'])
        check(metadata(db,Asset(kind,uid),actor)[:2]==(item['category'],revision),'source_changed')
        if not play:
            return {'state':'linked'}
        expires=int(time.time())+120
        token=sha256(f'{lib.signing_key()}{video}{expires}'.encode()).hexdigest()
        return {'url':f'https://player.mediadelivery.net/embed/{lib.number}/{video}?token={token}&expires={expires}'}
