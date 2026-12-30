"""Website access is delegated to a trusted membership & manifest adapter, never guessed."""
import json
import os
import re
from datetime import date
from hashlib import sha256

from django.utils.module_loading import import_string
from django.utils.timezone import now

from .core import Part, digest, require
from .models import Grant
from .sources import Source, reader, START_DAY


def binding(name):
    path = os.getenv(name)
    require(path,'archive_unavailable',503)
    return import_string(path)


def object_bytes(media):
    _,key,expected = media
    data = binding('QH_SITE_READ')(key,512*1024**2)
    require(data,'missing',404)
    require(sha256(data).hexdigest()==expected and b'ftyp' in data[:64],'integrity_failed')
    return data


def site_item(kind,row,detail):
    require(row.get('membership_verified') is True and row.get('audience_allowed') is True
            and row.get('holds')==[] and row.get('status_allowed') is True and row.get('audit_verified') is True,
            'inaccessible',403)
    uid = str(row['id'])
    require(re.fullmatch('[A-Za-z0-9_-]{1,128}',uid) and re.fullmatch('[a-f0-9]{64}',row['sha256']))
    source = digest(kind,uid)
    if kind=='testimonials':
        root = f'quality-testimonials/{uid}/'
        path = root+row['sha256']+'.mp4'
        if detail:
            pointer = binding('QH_SITE_READ')(root+'current.json',65536)
            require(pointer,'missing',404)
            require(json.loads(pointer)['sha256']==row['sha256'],'source_changed')
    else:
        path = row['manifest_key']
        require(row.get('manifest_verified') is True and row['resolved_key']==path
                and re.fullmatch('[A-Za-z0-9_./-]+',path) and '..' not in path and not path.startswith('/'))
    item = Source(kind,source,digest(source,path,row['audience']),row['title'],row['date'],digest(row),
                  progress=row['status'],story=row.get('story','') if detail else '')
    item.parts = [Part(0,0,('archive',path,row['sha256']),item.version)]
    return item


def archive(kind,actor,key):
    policy = binding('QH_SITE_POLICY')
    require(actor,'inaccessible',403)
    grants = {g.source:g.original for g in Grant.objects.filter(actor=actor,expires__gt=now()) if g.evidence.strip()}
    require(grants,'inaccessible',403)
    with reader('site') as db:
        # Adapter must enforce staff_portal membership, grants, audit and current holds
        # before returning authorised projections. No raw site rows go to the client.
        for row in policy(db,actor,kind,START_DAY):
            if not row.get('date') or date.fromisoformat(str(row['date'])) < START_DAY:
                continue
            k = digest(kind,str(row['id']))
            if k not in grants or (key and k!=key):
                continue
            item = site_item(kind,row,bool(key))
            if grants[k]==item.original:
                yield item
