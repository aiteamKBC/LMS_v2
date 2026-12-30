"""Local, pull-only render queue. All durable transitions are fenced by the attempt UUID."""
from datetime import timedelta
from pathlib import Path
import tempfile
import uuid

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils.timezone import now

from . import media, sources
from .apps import guard
from .core import Blocked, captions, digest, require, span, webvtt
from .encoding import probe, run
from .models import Event, Render

PROFILE = 'h264-yuv420p-aac-faststart-vtt-1'
TRIES = 3


def record(job,actor,event,reason=''):
    Event.objects.create(render=job,actor=actor,attempt=job.attempt,event=event,
                         reason=reason,checksum=job.checksum)


def queue(actor,body):
    require(body.get('confirmed') is True and body.get('kind') in ('live','sessions')
            and body.get('version'),'confirmation_required',400)
    item,g = sources.resolve(body['kind'],actor,body['key'],body['version'])
    require(g.can_cut,'inaccessible',403)
    part,selection = span(item.cues,item.parts,body.get('selection'))
    identity = digest(item.key,item.version,part.revision,selection,PROFILE)
    with transaction.atomic(using=guard()):
        job,created = Render.objects.get_or_create(identity=identity,defaults=dict(
            source=item.key,kind=item.kind,version=item.version,selection=selection,actor=actor))
        if created:
            record(job,actor,'queued')
        return job


def paths(job):
    require(job.attempt,'missing')
    root = settings.VIDEO_ROOT/'quality-evidence'/'quality-clips'/str(job.id)
    return tuple(root/(str(job.attempt)+ext) for ext in ('.mp4','.vtt'))


def validate_files(job):
    for path,expected in zip(paths(job),(job.checksum,job.captions_hash)):
        require(expected and path.is_file() and not path.is_symlink(),'missing')
        require(media.checksum(path)==expected,'integrity_failed')


def authorised(actor,job):
    return sources.resolve(job.kind,actor,job.source,job.version)


def decision(actor,action,body):
    reason = body.get('reason')
    require(isinstance(reason,str) and 0<len(reason.strip())<=1000,'reason_required',400)
    snapshot = Render.objects.get(pk=body['job'])
    _,g = authorised(actor,snapshot)
    require(g.can_review and (action!='render' or g.can_cut),'inaccessible',403)
    if action!='render':
        validate_files(snapshot)
    with transaction.atomic(using=guard()):
        job = Render.objects.select_for_update().get(pk=snapshot.pk)
        require(str(job.attempt)==body.get('attempt') and job.attempt==snapshot.attempt,
                'stale_attempt')
        if action=='render':
            require(job.state in ('approved','rejected','failed'),'not_reviewable')
            job.state,job.attempt,job.attempts,job.actor = 'queued',None,0,actor
            job.checksum=job.captions_hash=job.error=''
        else:
            require(job.state=='needs_review' and action in ('approve','reject'),'not_reviewable')
            job.state = 'approved' if action=='approve' else 'rejected'
        job.save()
        record(job,actor,job.state,reason.strip())
        return job


def claim():
    with transaction.atomic(using=guard()):
        due = Render.objects.select_for_update(skip_locked=True).filter(
            Q(state='queued')|Q(state='processing',lease__lte=now())).order_by('created')
        if not settings.VIDEO_ALL_SOURCES:
            due = due.filter(kind='sessions')
        for job in due:
            if job.attempts>=TRIES:
                job.state,job.error,job.lease = 'failed','lease_expired',None
                job.save()
                record(job,job.actor,'failed',job.error)
                continue
            job.state,job.attempt = 'processing',uuid.uuid4()
            job.attempts += 1
            job.lease = now()+timedelta(minutes=35)
            job.save()
            record(job,job.actor,'processing')
            return job


def encode(job,tmp):
    item,g = authorised(job.actor,job)
    require(g.can_cut,'inaccessible',403)
    part,sel = span(item.cues,item.parts,job.selection)
    require(sel==job.selection and job.identity==digest(item.key,item.version,part.revision,sel,PROFILE),
            'source_changed')
    source,video,track = (tmp/x for x in ('source.mp4','clip.mp4','clip.vtt'))
    media.download(part,source)
    duration = probe(source)
    require(abs(duration-part.duration)<=2000 and duration>=sel['end']-part.offset-100,'invalid_timing')
    length = sel['end']-sel['start']
    run('ffmpeg',['-nostdin','-protocol_whitelist','file','-f','mov','-ss',(sel['start']-part.offset)/1000,
                  '-i',source,'-t',length/1000,'-map','0:v:0','-map','0:a:0','-map_metadata','-1',
                  '-map_chapters','-1','-c:v','libx264','-threads',2,'-pix_fmt','yuv420p','-c:a','aac',
                  '-movflags','+faststart',video],timeout=1100)
    require(abs(probe(video,True)-length)<=250,'invalid_duration')
    track.write_bytes(captions(item.cues,sel['start'],sel['end'],sel['shift']))
    require(max(c['end'] for c in webvtt(track.read_text(encoding='utf8')))<=length,'invalid_captions')
    hashes = media.checksum(video),media.checksum(track)
    _,g = authorised(job.actor,job)
    require(g.can_cut,'inaccessible',403)
    return (video,track),hashes


def finish(job,output=None,error=''):
    with transaction.atomic(using=guard()):
        current = Render.objects.select_for_update().get(pk=job.pk)
        if (current.attempt!=job.attempt or current.state!='processing' or current.lease<=now()):
            return
        if output:
            files,(current.checksum,current.captions_hash) = output
            for src,target in zip(files,paths(current)):
                target.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
                src.replace(target)
            validate_files(current)
            current.state = 'needs_review'
        else:
            current.state = 'queued' if error=='worker_error' and current.attempts<TRIES else 'failed'
        current.lease,current.error = None,error
        current.save()
        record(current,current.actor,current.state,error)


def work():
    job = claim()
    if not job:
        return False
    try:
        with tempfile.TemporaryDirectory(dir=settings.VIDEO_ROOT) as tmp:
            finish(job,encode(job,Path(tmp)))
    except Blocked as exc:
        finish(job,error=exc.code)
    except Exception:
        # Upstream errors may include signed URLs. Store only the safe category.
        finish(job,error='worker_error')
    return True
