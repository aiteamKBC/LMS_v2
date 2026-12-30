"""Only serve verified bytes. Never forward upstream headers or redirects to the browser."""
from dataclasses import replace
from hashlib import file_digest, sha256
import re
import time
from urllib.parse import quote, urlsplit

from django.http import HttpResponse, StreamingHttpResponse
import requests

from .core import Blocked, digest, require

LIMIT = 12 * 1024**3
GRAPH = 'https://graph.microsoft.com/v1.0/'


def checksum(path):
    with path.open('rb') as f:
        return file_digest(f,'sha256').hexdigest()


def interval(header,size):
    if not header:
        return 0,size-1
    match = re.fullmatch(r'bytes=(\d{0,18})-(\d{0,18})',header)
    require(match and any(match.groups()),'range',416)
    a,b = match.groups()
    start = int(a) if a else max(0,size-int(b))
    end = min(size-1,int(b)) if a and b else size-1
    require(0<=start<=end<size,'range',416)
    return start,end


def private(header,size,read,mime='video/mp4'):
    try:
        start,end = interval(header,size)
    except Blocked:
        return HttpResponse(status=416,headers={'Content-Range':f'bytes */{size}'})
    response = StreamingHttpResponse(read(start,end), status=206 if header else 200, content_type=mime)
    response['Content-Length'] = end-start+1
    response['Accept-Ranges'] = 'bytes'
    if header:
        response['Content-Range'] = f'bytes {start}-{end}/{size}'
    response['Cache-Control'] = 'private, no-store'
    response['X-Content-Type-Options'] = 'nosniff'
    return response


def local(path,header,expected,mime='video/mp4'):
    require(path.is_file() and not path.is_symlink(),'missing',404)
    require(checksum(path)==expected,'integrity_failed')
    def read(start,end):
        with path.open('rb') as f:
            f.seek(start)
            while start<=end:
                data = f.read(min(262144,end-start+1))
                require(data,'missing')
                yield data
                start += len(data)
    return private(header,path.stat().st_size,read,mime)


def endpoint(media):
    kind,*ids = media
    require(all(x and str(x) not in ('.','..') for x in ids))
    ids = [quote(str(x),safe='') for x in ids]
    if kind=='drive':
        return GRAPH+'drives/{}/items/{}'.format(*ids)
    require(kind=='meeting')
    return GRAPH+'users/{}/onlineMeetings/{}/recordings/{}'.format(*ids)


def fetch(url,byte_range=None):
    from coach_api.views import microsoft_graph_token
    headers = {'Accept-Encoding':'identity'}
    if byte_range:
        headers['Range'] = byte_range
    def get(uri,extra):
        return requests.get(uri,headers={**headers,**extra},stream=True,timeout=(8,40),allow_redirects=False)
    res = get(url,{'Authorization':'Bearer '+microsoft_graph_token()})
    if res.is_redirect:
        res.close()
        uri = res.headers['Location']
        dest = urlsplit(uri)
        require(dest.scheme=='https' and not dest.username and dest.port in (None,443) and
                dest.hostname in ('kentbusinesscollege-my.sharepoint.com','kentbusinesscollege.sharepoint.com'),
                'inaccessible',403)
        res = get(uri,{})
    if res.status_code not in (200,206):
        res.close()
        if res.status_code in (401,403):
            raise Blocked('inaccessible',403)
        if res.status_code==404:
            raise Blocked('missing',404)
        raise Blocked('source_unavailable',503)
    return res


def remote(part,start,end):
    res = fetch(endpoint(part.media)+'/content',f'bytes={start}-{end}')
    if not (res.status_code==206 and res.headers.get('Content-Range')==f'bytes {start}-{end}/{part.size}'
            and res.headers.get('Content-Encoding','identity')=='identity'
            and (not part.etag or res.headers.get('ETag')==part.etag)):
        res.close()
        raise Blocked('range_unverified')
    return res


def verify(part):
    if part.media[0]=='archive':
        from .site import object_bytes
        return replace(part,size=len(object_bytes(part.media)))
    url = endpoint(part.media)
    duration = part.duration
    tag = ''
    if part.media[0]=='drive':
        with fetch(url+'?$select=id,eTag,size,video') as res:
            meta = res.json()
        require(meta.get('id')==part.media[-1] and meta.get('eTag'))
        actual = (meta.get('video') or {}).get('duration')
        require(type(actual) is int and actual>0 and (not duration or abs(duration-actual)<=2000),'invalid_timing')
        duration = actual
        tag = meta['eTag']
    with fetch(url+'/content','bytes=0-4095') as res:
        match = re.fullmatch(r'bytes 0-4095/(\d+)',res.headers.get('Content-Range',''))
        require(res.status_code==206 and match and 4096<=int(match[1])<=LIMIT,'range_unverified')
        size = int(match[1])
        sample = res.raw.read(4096)
        require(len(sample)==4096 and b'ftyp' in sample[:64],'invalid_media')
        etag = res.headers.get('ETag','')
        require(tag or etag,'unverified_revision')
        if tag:
            require(size==meta['size'],'source_changed')
    return replace(part,size=size,duration=duration,etag=etag,
                   revision=digest(part.revision,tag,etag,size,sha256(sample).hexdigest()))


def stream(part,header):
    if part.media[0]=='archive':
        from .site import object_bytes
        data = object_bytes(part.media)
        return private(header,len(data),lambda a,b:[data[a:b+1]])
    def read(a,b):
        res = remote(part,a,b)
        def content():
            with res:
                yield from res.iter_content(262144)
        return content()
    return private(header,part.size,read)


def download(part,path):
    deadline = time.monotonic()+600
    with remote(part,0,part.size-1) as res,path.open('xb') as dest:
        for data in res.iter_content(262144):
            require(time.monotonic()<deadline and dest.tell()+len(data)<=part.size,'invalid_media')
            dest.write(data)
        require(dest.tell()==part.size,'invalid_media')
