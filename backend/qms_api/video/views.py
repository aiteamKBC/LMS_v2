import json
import logging
import os

from django.apps import apps
from django.conf import settings
from django.core.exceptions import ValidationError
from django.http import JsonResponse, HttpResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods
from django.utils.timezone import now
from login.permissions import require_access

from .core import Blocked, captions, digest, require

logger = logging.getLogger(__name__)


def actor_id(account):
    require(account.id and account.email,'inaccessible',403)
    return digest('lms',str(account.id),account.email.strip().casefold())


def local_preview(request):
    return (not apps.is_installed('qms_api.video') and settings.DEBUG
            and os.getenv('QH_NEWERA_QUOTE_PREVIEW') == '1'
            and request.META.get('REMOTE_ADDR') in ('127.0.0.1','::1')
            and request.get_host().split(':')[0] in ('localhost','127.0.0.1'))


def listing(actor,params):
    from .models import Grant, Render
    from .sources import inventory
    kind = params['kind']
    page = int(params.get('page',1))
    require(1<=page<=100000,'invalid_page',400)
    if kind in ('processing','review'):
        allowed = Grant.objects.filter(actor=actor,expires__gt=now()).exclude(evidence='').values('source')
        jobs = Render.objects.filter(source__in=allowed).order_by('-updated')
        if not settings.VIDEO_ALL_SOURCES:
            jobs = jobs.filter(kind='sessions')
        states = ['processing','queued','failed'] if kind=='processing' else ['needs_review','approved','rejected']
        rows = [dict(job=str(j.pk),key=j.source,kind=j.kind,title=f"Clip · {str(j.pk)[:8]}",
                     date=j.updated.date().isoformat(),state=j.state,progress=j.error.replace('_',' '))
                for j in jobs.filter(state__in=states)]
    else:
        rows = sorted((item.summary() for item in inventory(kind,actor)),key=lambda x:x['date'],reverse=True)
    q = params.get('q','').strip().casefold()
    rows = [r for r in rows if q in (r['title']+' '+r['date']+' '+r['progress']).casefold()]
    choices = sorted({r['state'] for r in rows})
    if params.get('state'):
        rows = [r for r in rows if r['state']==params['state']]
    return JsonResponse(dict(rows=rows[12*(page-1):12*page],total=len(rows),states=choices))


def show(actor,action,params,header):
    from . import jobs,media,sources,moments
    from .models import Render
    job = None
    if params.get('job'):
        job = Render.objects.get(pk=params['job'],source=params['key'],kind=params['kind'])
    item,g = sources.resolve(params['kind'],actor,params['key'],job.version if job else None)
    summary = item.summary()
    if job:
        ready = job.state in ('needs_review','approved','rejected')
        if ready:
            jobs.validate_files(job)
        summary.update(job=str(job.pk),state=job.state,attempt=str(job.attempt or ''),
                       audit=list(job.event_set.order_by('at').values('event','at','reason')),
                       canReview=g.can_review and (job.state=='needs_review' or
                            (g.can_cut and job.state in ('rejected','approved','failed'))))
    if action=='detail':
        parts = [dict(offset=p.offset,duration=p.duration) for p in item.parts]
        if job:
            parts = [dict(offset=0,duration=job.selection['end']-job.selection['start'])] if ready else []
        return JsonResponse(dict(**summary,version=item.version,parts=parts,story=item.story,
                                 positiveMoments=[] if job else moments.suggestions(item),
                                 cues=[] if job else item.cues,suggestions=[] if job else item.suggestions,
                                 canCut=bool(not job and g.can_cut and item.kind in ('sessions','live'))))
    require(item.version==params.get('version'),'source_changed')
    track = action=='captions'
    if job:
        require(ready and params.get('attempt')==str(job.attempt),'stale_attempt')
        video,vtt = jobs.paths(job)
        if track:
            return media.local(vtt,header,job.captions_hash,'text/vtt; charset=utf-8')
        return media.local(video,header,job.checksum)
    index = int(params.get('part','0'))
    require(0<=index<len(item.parts),'invalid_part',400)
    part = item.parts[index]
    if track:
        shift = int(params.get('shift','0'))
        require(abs(shift)<=60000,'invalid_timing',400)
        return HttpResponse(captions(item.cues,part.offset,part.offset+part.duration,shift),
                            content_type='text/vtt; charset=utf-8')
    return media.stream(part,header)


@never_cache
@require_access('super-admin')
@csrf_protect
@require_http_methods(['GET','POST'])
def endpoint(request,action):
    if action in ('reports','report','moments','moment-counts'):
        if request.method!='GET':
            return JsonResponse({'error':'read_only'},status=405)
        from .reports import saved_reports
        try:
            key=request.GET.get('key','') if action in ('report','moments') else None
            return JsonResponse(saved_reports(key,moments=action=='moments',counts=action=='moment-counts',
                                              include_clips=action=='moment-counts' and request.GET.get('clips')=='1'))
        except Blocked as exc:
            return JsonResponse({'error':exc.code},status=exc.status)
        except Exception as exc:
            logger.warning('Saved report read unavailable (%s)',type(exc).__name__)
            return JsonResponse({'error':'reports_unavailable'},status=503)
    if action=='overview' and request.method=='GET':
        from .overview import overview
        try:
            totals = overview()
            if local_preview(request) and os.getenv('QH_NEWERA_AUTO_CLIPS') == '1':
                totals['autoClips'] = True
            return JsonResponse(totals)
        except Exception as exc:
            logger.warning('New Era totals unavailable (%s)',type(exc).__name__)
            return JsonResponse({'error':'new_era_unavailable'},status=503)
    if not apps.is_installed('qms_api.video'):
        # Only loopback development can reuse original coaching playback.
        # An installed private store always enforces its own grant, even on denial.
        if action in ('excerpt','excerpt-media','save-moment','saved-moment','watch-moments') and local_preview(request):
            post = action in ('save-moment','watch-moments')
            if request.method != ('POST' if post else 'GET'):
                return JsonResponse({'error':'method_not_allowed' if post else 'read_only'},status=405)
            from .excerpts import preview
            try:
                if action == 'watch-moments':
                    from .auto_clips import start
                    require(os.getenv('QH_NEWERA_AUTO_CLIPS') == '1','development_store_disabled',503)
                    start(request)
                    return JsonResponse({'watching':True},status=202)
                storage_action=action if action in ('save-moment','saved-moment') else None
                if storage_action:
                    from .moment_store import enabled
                    require(enabled(),'development_store_disabled',503)
                return preview(actor_id(request.login_account),request.GET,request.headers.get('Range'),
                               stream=action!='excerpt',coach_request=request,storage_action=storage_action)
            except Blocked as exc:
                return JsonResponse({'error':exc.code},status=exc.status)
            except Exception as exc:
                logger.warning('Coaching preview unavailable (%s)',type(exc).__name__)
                return JsonResponse({'error':'source_unavailable'},status=503)
        return JsonResponse({'error':'development_store_disabled'},status=503)
    from . import jobs
    from .models import Render
    try:
        actor = actor_id(request.login_account)
        if request.method=='GET':
            if action in ('excerpt','excerpt-media'):
                from .excerpts import preview
                return preview(actor,request.GET,request.headers.get('Range'),stream=action=='excerpt-media')
            if action=='list':
                return listing(actor,request.GET)
            require(action in ('media','detail','captions'),'missing',404)
            return show(actor,action,request.GET,request.headers.get('Range'))
        require(action in ('queue','approve','reject','render'),'missing',404)
        require(request.content_type=='application/json' and len(request.body)<=8192,'invalid_request',400)
        data = json.loads(request.body)
        require(isinstance(data,dict),'invalid_request',400)
        job = jobs.queue(actor,data) if action=='queue' else jobs.decision(actor,action,data)
        return JsonResponse(dict(job=str(job.id),state=job.state))
    except Blocked as exc:
        return JsonResponse({'error':exc.code},status=exc.status)
    except Render.DoesNotExist:
        return JsonResponse({'error':'inaccessible'},status=403)
    except (KeyError,ValueError,ValidationError):
        return JsonResponse({'error':'invalid_request'},status=400)
    except Exception as exc:
        logger.warning('Private video request failed (%s)',type(exc).__name__)
        return JsonResponse({'error':'source_unavailable'},status=503)
