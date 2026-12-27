"""Sanitized worker health; no provider/media requests and no recording writes."""
from datetime import timedelta
import hashlib
import gzip
import json
import logging
import math
import os
from pathlib import Path
import re
import socket
import uuid

from django.db import connections, router, transaction
from django.db.models import Case, IntegerField, Q, Value, When
from django.utils import timezone

from .models import CurriculumVideoImport
from .tutor_video_policy import instant

CONTROL_ID = uuid.uuid5(uuid.NAMESPACE_URL, 'lms:video-worker-health:v1')
CONTROL_KIND = 'video_health'
KEY = '_system/video-worker/status-v1.json'
MAX_BYTES = 65536
MAX_JSON_BYTES = 1048576
MAX_ROWS = 1000
logger = logging.getLogger(__name__)
REVIEW_REASONS = frozenset({'prepared_video_frame_metadata_changed','shared_content_not_confirmed',
    'processing_retries_exhausted','processor_image_missing','processor_memory_limit_or_forced_stop','processor_disk_space_exhausted',
    'processor_progress_or_time_limit','provider_access_requires_review','launch_confirmation_expired',
    'processor_code_requires_review','lecturer_identity_unverified','lecturer_camera_unconfirmed','prelecture_excluded',
    'verified_render_replacement','cancellation_excluded'})
ERROR_TYPES = frozenset({'MissingBunnyCredential','VideoImportError','GraphRequestError','TimeoutError',
    'ConnectionError','OperationalError','ProgrammingError','IntegrityError','KeyError','TypeError','ValueError',
    'AttributeError','AssertionError','RuntimeError','FileNotFoundError','PermissionError'})
SOURCE_FILES = ('curriculum_api/recording_retry.py','curriculum_api/recording_backoff.py',
    'curriculum_api/video_imports.py','curriculum_api/tutor_video_jobs.py','curriculum_api/bunny_stream.py',
    'curriculum_api/session_bunny.py','curriculum_api/session_archive.py','curriculum_api/session_captions.py',
    'curriculum_api/recording_direct_fetch.py','curriculum_api/recording_channel_source.py',
    'curriculum_api/recording_identities.py','curriculum_api/tutor_video_pipeline.py',
    'curriculum_api/tutor_video_vision.py','curriculum_api/tutor_video_policy.py','curriculum_api/tutor_video_layouts.py',
    'curriculum_api/tutor_video_evidence.py','curriculum_api/tutor_video_staff.py',
    'curriculum_api/tutor_video_speaker.py','curriculum_api/tutor_video_names.py',
    'curriculum_api/tutor_video_gallery.py','curriculum_api/tutor_video_cache.py',
    'curriculum_api/tutor_video_runtime.py','curriculum_api/recording_health.py',
    'coach_api/recordings_bunny.py','coach_api/recordings_jobs.py','coach_api/recordings_transcripts.py')


def opaque(identifier):
    return hashlib.sha256(('video-worker-health:v1:'+str(identifier)).encode()).hexdigest()[:24]


def _seconds(now, value):
    when = instant(value)
    return max(0,min(31_536_000,int((now-when).total_seconds()))) if when else 0


def source_hashes():
    return {name:hashlib.sha256((Path(__file__).resolve().parent.parent/name).read_bytes().replace(b'\r\n',b'\n')).hexdigest()
            for name in SOURCE_FILES}


def public_row(row, projection, now, *, visual_diagnostics=False):
    """Rebuild every field; never serialize raw scope, errors or identifiers."""
    failure = row.get('scope__recording_failure') or {}
    retry = row.get('scope__recording_retry') or {}
    if not isinstance(failure,dict):failure={}
    if not isinstance(retry,dict):retry={}
    caption_failure = (row['target_kind']=='coach_recording' and row['status']=='ready'
        and (row.get('scope__captions_state')=='failed' or row.get('scope__captions_text_state')=='failed')
        and isinstance(row.get('scope__captions_failure'),dict) and bool(row['scope__captions_failure']))
    if caption_failure:
        failure = row['scope__captions_failure']
        retry = {'failures':row.get('scope__captions_failures',0),
                 'next_at':row.get('scope__captions_next_check')}
    source_text_missing = (row['target_kind']=='coach_recording' and row['status']=='ready'
        and not caption_failure and row.get('scope__captions_state')=='pending'
        and row.get('scope__captions_reason') in ('waiting_matching_transcript','shared_source_pending'))
    if source_text_missing:
        failure = {}  # A stale transfer exception is not the cause of absent source text.
        retry = {'next_at':row.get('scope__captions_next_check')}
    status = row['status'] if row['status'] in ('queued','processing','uploading','failed','ready') else 'unknown'
    excluded = visual_diagnostics and projection.get('reviewed_exclusion') is True
    replaced = (visual_diagnostics and row['target_kind']=='live_session' and status=='ready'
                and projection.get('verified_replacement') is True)
    if excluded:
        status = 'excluded'
    elif replaced:
        status = 'replaced'
    error_type = failure.get('type') if failure.get('type') in ERROR_TYPES else 'Unknown'
    http = failure.get('http_status')
    http = http if type(http) is int and 100<=http<=599 else 0
    reason = 'none'
    if status=='failed' or caption_failure:
        reason = ('configuration' if error_type=='MissingBunnyCredential' or http in (401,403)
                  or row.get('error')=='Bunny Stream is not configured. Contact an administrator.'
                  else 'provider' if http in (408,429) or http>=500 or error_type in ('TimeoutError','ConnectionError')
                  else 'source_unavailable' if http in (404,410) else 'code_failure')
    if source_text_missing and _seconds(now,row['created_at'])>=86400:
        reason='source_unavailable'
    job_reason=projection.get('job_reason')
    if projection.get('job_state')=='review_required':
        reason='privacy_review'  # Diagnosis may propose a PR; it cannot release held media.
    if excluded or replaced:
        reason='none'
    exclusion_reason = 'cancellation_excluded' if projection.get('cancellation_notice') is True else 'prelecture_excluded'
    processor_failure=projection.get('processor_failure') or {}
    processor_code=(projection.get('job_state')=='review_required' and job_reason=='processor_code_requires_review'
        and isinstance(processor_failure,dict) and bool(projection.get('processor_source_hashes'))
        and processor_failure.get('type') in ('TypeError','KeyError','AttributeError')
        and projection.get('processor_source_hashes')==projection.get('worker_source_hashes'))
    if processor_code:
        failure=processor_failure
        error_type=failure['type']
        reason='code_failure'
        http=0
    visual_reason = ''
    receipt = row.get('scope__tutor_video_receipt') or {}
    if (visual_diagnostics and row['target_kind']=='live_session' and status=='ready'
            and isinstance(receipt,dict)
            and receipt.get('decode_verified') is True and receipt.get('mode')=='screen_only'
            and type(receipt.get('camera_visible_seconds')) in (int,float)
            and receipt['camera_visible_seconds']==0):
        visual_reason = ('lecturer_identity_unverified' if receipt.get('evidence_reason') in (
            'teaching_identity_unverified','no_eligible_sustained_speaker',
            'speaker_scores_ambiguous','speaker_attribution_unavailable') else 'lecturer_camera_unconfirmed')
        reason='privacy_review'
    locations=failure.get('locations') or []
    locations=[item for item in locations if isinstance(item,str) and re.fullmatch(
        r'(?:curriculum_api|coach_api)\.[A-Za-z0-9_.]{1,150}:[A-Za-z_][A-Za-z0-9_]{0,80}:[0-9]{1,6}',item)][:5]
    verified = bool(projection.get('publication') and projection.get('playback') and projection.get('processed'))
    try:failures=max(0,min(1_000_000,int(retry.get('failures',0))))
    except (ValueError,TypeError,OverflowError):failures=0
    return {'id':opaque(row['pk']),'kind':'tutor' if row['target_kind']=='live_session' else 'coach',
        'status':status,'reason':reason,'error_type':error_type,'http_status':http,
        'stage':'processing' if visual_reason else 'publication' if source_text_missing else failure.get('stage') if failure.get('stage') in ('transfer','publication','processing') else 'unknown',
        'locations':locations,'review_reason':exclusion_reason if excluded else 'verified_render_replacement' if replaced else visual_reason or (job_reason if job_reason in REVIEW_REASONS else 'unknown'),
        'current_worker_failure':bool(failure.get('runtime')=='ecs' and (processor_code or
            failure.get('dispatcher') is True and failure.get('instance')==hashlib.sha256(socket.gethostname().encode()).hexdigest()[:12])),
        'age_seconds':_seconds(now,row['created_at']),'idle_seconds':_seconds(now,row['updated_at']),
        'failures':failures,'retry_in_seconds':_seconds(instant(retry.get('next_at')) or now,now),
        'published':verified,'component_linked':bool(projection.get('component')),
        'transcript_ready':bool(projection.get('transcript')),'captions_ready':bool(projection.get('captions'))}


def _live_projections(rows):
    from .bunny_stream import live_library_id
    ids = [str(row['pk']) for row in rows if row['target_kind']=='live_session']
    if not ids:return {}
    with connections['default'].cursor() as cursor:
        cursor.execute('''SELECT p.id,
            (a.metadata->'lmsBunnyRecording'->>'state'='ready'
             AND a.metadata->'lmsBunnyRecording'->>'importId'=p.id::text
             AND a.metadata->'lmsBunnyRecording'->>'videoId'=p.video_id
             AND a.metadata->'lmsBunnyRecording'->>'libraryId'=p.library_id
             AND a.metadata->'lmsBunnyRecording'->>'collectionId'=p.collection_id
             AND r.status='ready' AND ((r.container='bunny-stream'
              AND r.blob_name=p.library_id||'/'||p.video_id)
              OR (p.scope->>'tutor_video_version' IS NULL AND p.library_id<>%s
               AND r.container=%s AND nullif(r.blob_name,'') IS NOT NULL))) AS publication,
            (p.video_id<>'' AND ((p.scope->>'tutor_video_version' IS NULL AND p.library_id<>%s)
             OR (p.scope->>'live_playback_verified_video_id'=p.video_id
              AND p.scope->>'live_playback_verified_library_id'=p.library_id))) AS playback,
            EXISTS(SELECT 1 FROM curriculum.components cmp JOIN curriculum.weeks w
             ON w.id=cmp.week_id AND w.module_catalogue_id=cmp.module_catalogue_id
             WHERE cmp.module_catalogue_id=s.module_catalogue_id AND cmp.deleted_at IS NULL
             AND w.deleted_at IS NULL AND NOT coalesce(cmp.is_programme_deleted,false)
             AND NOT coalesce(w.is_programme_deleted,false)
             AND coalesce(cmp.library_state,'')<>'library' AND coalesce(w.library_state,'')<>'library'
             AND (cmp.settings_json->>'teamsOccurrenceId'=o.id OR
               (cmp.settings_json->>'teamsLiveSessionId'=s.id
                AND cmp.settings_json->>'teamsSessionNumber'=o.session_number::text))) AS component,
            EXISTS(SELECT 1 FROM curriculum.live_session_artifacts t
             JOIN curriculum.session_result_archive tr ON tr.artifact_id=t.id
             WHERE t.occurrence_id=o.id AND t.artifact_type='transcript'
             AND NOT (coalesce(t.metadata->'lmsRetainedDuplicate'->'version'='1'::jsonb,false)
              AND jsonb_typeof(t.metadata->'lmsRetainedDuplicate'->'targetOccurrenceId')='string'
              AND coalesce(t.metadata->'lmsRetainedDuplicate'->>'targetOccurrenceId','') NOT IN ('',t.occurrence_id))
             AND tr.status='ready' AND nullif(tr.transcript_text,'') IS NOT NULL
             AND t.metadata ? 'lmsTranscriptTimeline') AS transcript,
            p.scope->'lmsEnglishCaptions'->>'state' IN ('ready','retained') AS captions,
            j.scope->>'state' AS job_state,j.scope->>'reason' AS job_reason,
            (p.scope->>'tutor_video_version' IS NULL OR
             (p.scope->'tutor_video_receipt'->>'decode_verified'='true'
              AND p.scope->'tutor_video_receipt'->>'binding'=p.scope->>'tutor_video_binding'
              AND p.scope->'tutor_video_receipt'->>'video_id'=p.video_id
              AND p.scope->'tutor_video_receipt'->>'library_id'=p.library_id
              AND p.scope->'tutor_video_receipt'->>'collection_id'=p.collection_id)) AS processed,
            CASE WHEN m.module_catalogue_id IS NULL THEN NULL ELSE
             (m.deleted_at IS NULL AND NOT coalesce(m.is_programme_deleted,false)
              AND s.status NOT IN ('deleted','cancelled','superseded','failed')
              AND o.status NOT IN ('deleted','cancelled','superseded')
              AND lower(coalesce(pr.status,'')) NOT IN ('archived','deleted')) END AS eligible,
            j.scope->'failure' AS processor_failure,j.scope->'failure_source_hashes' AS processor_source_hashes
            FROM curriculum_video_import p JOIN curriculum.live_session_artifacts a ON a.id=p.component_id
            JOIN curriculum.live_session_occurrences o ON o.id=a.occurrence_id AND o.live_session_id=p.target_id
            JOIN curriculum.live_sessions s ON s.id=o.live_session_id
            LEFT JOIN curriculum.modules m ON m.module_catalogue_id=s.module_catalogue_id
            LEFT JOIN curriculum.programmes pr ON pr.programme_id=m.programme_id
            LEFT JOIN curriculum.session_result_archive r ON r.artifact_id=a.id
            LEFT JOIN curriculum_video_import j ON j.target_kind='tutor_video_job' AND j.target_id=p.id::text
             AND j.scope->>'binding'=p.scope->>'tutor_video_binding'
            WHERE p.id=ANY(%s::uuid[]) AND a.artifact_type='recording' ''',
            [live_library_id(),os.environ.get('AZURE_SESSION_RECORDINGS_CONTAINER','session-recordings'),live_library_id(),ids])
        return {str(identifier):dict(zip(('publication','playback','component','transcript','captions','job_state','job_reason',
                'processed','eligible','processor_failure','processor_source_hashes'),values))
                for identifier,*values in cursor.fetchall()}


def _coach_projections(rows):
    from coach_api.models import CoachingRecordingJob
    selected=[row for row in rows if row['target_kind']=='coach_recording']
    if not selected:return {}
    database=router.db_for_read(CoachingRecordingJob) or 'default'
    connection=connections[database]
    table=connection.ops.quote_name(CoachingRecordingJob._meta.db_table)
    params=[]
    for row in selected:
        params.extend((str(row['pk']),row.get('scope__evidence_job'),row.get('scope__graph_artifact_id'),
            row['video_id'],row['library_id'],row['collection_id'],row.get('scope__playback_verified_video_id'),
            row.get('scope__captions_state')))
    placeholders=','.join(['(%s,%s,%s,%s,%s,%s,%s,%s)']*len(selected))
    # Trusted model table name and fixed placeholders only; all IDs remain bound
    # parameters. One query per database, never a per-recording provider request.
    sql='''WITH input(import_id,evidence_key,artifact_id,video_id,library_id,collection_id,verified_id,captions_state)
        AS (VALUES '''+placeholders+''') SELECT x.import_id,
        (x.video_id<>'' AND EXISTS(SELECT 1 FROM jsonb_array_elements(
            CASE WHEN jsonb_typeof(j.result->'artifacts')='array' THEN j.result->'artifacts' ELSE '[]'::jsonb END) a
         WHERE a->>'graph_artifact_id'=x.artifact_id AND a->'lmsBunnyRecording'->>'state'='ready'
          AND a->'lmsBunnyRecording'->>'importId'=x.import_id
          AND a->'lmsBunnyRecording'->>'videoId'=x.video_id
          AND a->'lmsBunnyRecording'->>'libraryId'=x.library_id
          AND a->'lmsBunnyRecording'->>'collectionId'=x.collection_id)) AS publication,
        (x.video_id<>'' AND x.verified_id=x.video_id) AS playback,
        x.captions_state IN ('ready','retained') AS captions
        FROM input x LEFT JOIN '''+table+''' j ON j.key=x.evidence_key'''
    with connection.cursor() as cursor:
        cursor.execute(sql,params)
        text = {str(row['pk']):row['_caption_text_saved'] for row in rows
                if row['target_kind']=='coach_recording' and '_caption_text_saved' in row}
        return {identifier:{'publication':publication,'playback':playback,'processed':True,
            'component':publication,'transcript':text.get(identifier,captions),'captions':captions}
            for identifier,publication,playback,captions in cursor.fetchall()}


def _discovery_health():
    """Count archive/discovery stalls even before a video import exists."""
    with connections['default'].cursor() as cursor:
        cursor.execute('''SELECT
          count(*) FILTER (WHERE j.state='failed' AND j.attempts>=3
            AND (j.last_error ILIKE ANY(ARRAY['%%recording%%','%%transcript%%','%%graph_sync%%',
                 '%%archive%%','%%component_links%%','%%Teams sync could not complete%%']))),
          count(*) FILTER (WHERE (j.state='running' AND j.next_attempt_at<now()-interval '2 hours')
            OR (j.state='queued' AND j.next_attempt_at<now()-interval '6 hours'))
          FROM curriculum.session_result_jobs j
          LEFT JOIN curriculum.live_sessions s ON s.id=j.live_session_id
          WHERE coalesce(s.status,'') NOT IN ('deleted','cancelled','superseded','failed')''')
        failed,stale=cursor.fetchone()
    return {'failed':min(int(failed),1_000_000),'stale':min(int(stale),1_000_000)}


def _verified_replacements(rows, projections):
    """A retained render is terminal only after its verified successor arrived.

    Reuse the existing source/ownership/cycle guards and batch destination reads.
    Bound historical reference checks independently of active recording work.
    """
    from .bunny_stream import VideoImportError
    from .live_recording_migration import replacement_import
    from .tutor_video_rebuild import is_visual_upgrade, processed_source
    from .tutor_video_speaker import satisfies_visual_receipt
    ids=[row['pk'] for row in rows if row['target_kind']=='live_session' and row['status']=='ready'
         and row.get('scope__live_replacement_import_id')][:MAX_ROWS]
    heads={}
    for parent in CurriculumVideoImport.objects.filter(pk__in=ids,target_kind='live_session'):
        try:
            head=replacement_import(parent,include_pending=False)
        except VideoImportError:
            continue  # Broken/cyclic/foreign references remain visible, never healthy.
        receipt=head.scope.get('tutor_video_receipt') or {}
        if not isinstance(receipt,dict):
            continue
        camera=receipt.get('camera_visible_seconds')
        if (head.pk!=parent.pk and is_visual_upgrade(head) and processed_source(head)
                and satisfies_visual_receipt(head.scope.get('tutor_render_revision'),receipt)
                and receipt.get('mode') in ('screen_and_tutor','tutor_only')
                and type(camera) in (int,float) and math.isfinite(camera) and camera>0):
            heads[str(parent.pk)]=head
    missing={str(head.pk):{'pk':head.pk,'target_kind':'live_session'} for head in heads.values()
             if str(head.pk) not in projections}
    effective={**projections,**(_live_projections(list(missing.values())) if missing else {})}
    for parent,head in heads.items():
        proof=effective.get(str(head.pk),{})
        if (proof.get('eligible') is not False and all(proof.get(key) is True for key in
                ('publication','playback','processed','component','transcript','captions'))):
            projections.setdefault(parent,{})['verified_replacement']=True


def snapshot(now=None, *, visual_diagnostics=False):
    now=now or timezone.now()
    pending=Q(status__in=['queued','processing','uploading','failed'])
    retained=Q(target_kind='live_session',status='ready',scope__live_replacement_import_id__isnull=False) & ~Q(scope__live_replacement_import_id='')
    if visual_diagnostics:
        pending |= Q(status='superseded', scope__tutor_part_exclusion__published=True,
                     updated_at__gte=now-timedelta(days=1))
        # A slow successor must not make its original incident disappear before
        # the current source-bound player can supply a terminal acknowledgement.
        pending |= retained
    rows=CurriculumVideoImport.objects.filter(target_kind__in=['live_session','coach_recording']).filter(
        pending|Q(status='ready',updated_at__gte=now-timedelta(days=1)))
    rows=rows.alias(retained_priority=Case(When(retained,then=Value(1)),default=Value(0),output_field=IntegerField()))
    rows=rows.annotate(_caption_text_saved=Case(When(target_kind='coach_recording',
        scope__microsoft_captions_vtt__startswith='WEBVTT',then=Value(True)),default=Value(False)))
    values=list(rows.order_by('retained_priority','status','updated_at','pk').values('pk','target_kind','status','created_at','updated_at',
        'library_id','collection_id','video_id','scope__recording_failure','scope__recording_retry',
        'scope__evidence_job','scope__graph_artifact_id','scope__playback_verified_video_id','scope__captions_state','scope__captions_reason',
        'scope__captions_failure','scope__captions_failures','scope__captions_next_check','scope__captions_text_state','_caption_text_saved',
        'scope__tutor_video_receipt','scope__live_replacement_import_id','error')[:MAX_ROWS+1])
    truncated=len(values)>MAX_ROWS
    values=values[:MAX_ROWS]
    projections={**_live_projections(values),**_coach_projections(values)}
    if visual_diagnostics:
        _verified_replacements(values,projections)
        from .tutor_video_evidence import reviewed_part_exclusion
        for row in values:
            if row['target_kind']=='live_session' and row['status']=='superseded':
                asset=CurriculumVideoImport.objects.get(pk=row['pk'])
                marker=asset.scope.get('tutor_part_exclusion') or {}
                from .tutor_video_policy import binding
                review = reviewed_part_exclusion(asset)
                if (review and marker.get('published') is True and marker.get('binding')==binding(asset)
                        and marker.get('source_sha256') == review['source_sha256']):
                    projections.setdefault(str(row['pk']),{}).update(
                        reviewed_exclusion=True, cancellation_notice=review['reason']=='cancellation_notice')
    hashes=source_hashes()
    for projection in projections.values():projection['worker_source_hashes']=hashes
    public=[public_row(row,projections.get(str(row['pk']),{}),now,visual_diagnostics=visual_diagnostics) for row in values
            if projections.get(str(row['pk']),{}).get('eligible') is not False]
    return {'schema':1,'at':now.isoformat(),'truncated':truncated,'source_hashes':hashes,
        'discovery':_discovery_health(),'rows':public}


def _publish_if_due():
    """Existing scheduler only; disabled until the incident reader is deployed."""
    if os.environ.get('TUTOR_VIDEO_DISPATCH_ENABLED','').lower()!='true':return False
    with transaction.atomic():
        control=CurriculumVideoImport.objects.select_for_update().filter(pk=CONTROL_ID,target_kind=CONTROL_KIND).first()
        now=timezone.now()
        if not control or control.scope.get('enabled') is not True or (control.lease_until and control.lease_until>now):
            return False
        from coach_api import graph_delivery
        control.lease_until=now+timedelta(minutes=2 if graph_delivery.enabled() else 5)
        if graph_delivery.enabled():
            control.scope = {**control.scope, 'publishing': True, 'incident_pending': False}
        control.save(update_fields=['scope','lease_until','updated_at'])
    from config.blob_storage import s3_bucket,s3_client,s3_enabled
    if not s3_enabled() or not s3_bucket():raise ValueError('S3 health reporting is unavailable')
    # Activate only after the matching backwards-compatible monitor is deployed.
    payload=snapshot(visual_diagnostics=control.scope.get('visual_diagnostics') is True)
    raw=json.dumps(payload,allow_nan=False,separators=(',',':')).encode()
    body=gzip.compress(raw,mtime=0)
    while (len(body)>MAX_BYTES or len(raw)>MAX_JSON_BYTES) and payload['rows']:
        payload['rows']=payload['rows'][:len(payload['rows'])*3//4]
        payload['truncated']=True
        raw=json.dumps(payload,allow_nan=False,separators=(',',':')).encode()
        body=gzip.compress(raw,mtime=0)
    if len(body)>MAX_BYTES or len(raw)>MAX_JSON_BYTES:raise ValueError('Worker snapshot exceeds the fixed size limit')
    s3_client(connect_timeout=3,read_timeout=5,retry_total=2).put_object(
        Bucket=s3_bucket(),Key=KEY,Body=body,ContentType='application/json',ContentEncoding='gzip',ServerSideEncryption='AES256')
    with transaction.atomic():
        saved=CurriculumVideoImport.objects.select_for_update().filter(pk=CONTROL_ID,target_kind=CONTROL_KIND).first()
        # An expired publisher cannot move a new owner's deadline or undo a disable.
        if saved and saved.lease_until == control.lease_until and saved.scope.get('enabled') is True:
            saved.scope={**saved.scope,'last_success_at':timezone.now().isoformat()}
            saved.scope.pop('publishing', None)
            pending = saved.scope.pop('incident_pending', False)
            if graph_delivery.enabled():
                from .session_deadlines import HEARTBEAT
                saved.lease_until=timezone.now()+timedelta(seconds=60 if pending else HEARTBEAT)
            saved.save(update_fields=['scope','lease_until','updated_at'])
    return True


def publish_if_due():
    try:
        return _publish_if_due()
    except Exception as failure:
        # Monitoring failure must never stop dispatch, retry or publication.
        logger.warning('Video worker health report needs retry (%s).',type(failure).__name__)
        return False
