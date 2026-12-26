"""Strict, dependency-free incident packets; never accept raw provider output."""
from datetime import datetime, timezone
import hashlib
import json
import re
import subprocess

SOURCE_FILES = frozenset({'curriculum_api/recording_retry.py','curriculum_api/recording_backoff.py',
    'curriculum_api/video_imports.py','curriculum_api/tutor_video_jobs.py','curriculum_api/bunny_stream.py',
    'curriculum_api/session_bunny.py','curriculum_api/session_archive.py','curriculum_api/session_captions.py',
    'curriculum_api/recording_direct_fetch.py','curriculum_api/recording_channel_source.py',
    'curriculum_api/recording_identities.py','curriculum_api/tutor_video_pipeline.py',
    'curriculum_api/tutor_video_vision.py','curriculum_api/tutor_video_policy.py','curriculum_api/tutor_video_layouts.py',
    'curriculum_api/tutor_video_evidence.py','curriculum_api/tutor_video_staff.py',
    'curriculum_api/tutor_video_speaker.py','curriculum_api/tutor_video_names.py',
    'curriculum_api/tutor_video_gallery.py','curriculum_api/tutor_video_cache.py',
    'curriculum_api/tutor_video_runtime.py','curriculum_api/recording_health.py',
    'coach_api/recordings_bunny.py','coach_api/recordings_jobs.py','coach_api/recordings_transcripts.py'})
LEGACY_SOURCE_FILES = SOURCE_FILES - {'curriculum_api/tutor_video_layouts.py'}
ERROR_TYPES = frozenset({'Unknown','MissingBunnyCredential','VideoImportError','GraphRequestError','TimeoutError',
    'ConnectionError','OperationalError','ProgrammingError','IntegrityError','KeyError','TypeError','ValueError',
    'AttributeError','AssertionError','RuntimeError','FileNotFoundError','PermissionError'})
REASONS=frozenset({'none','configuration','provider','source_unavailable','code_failure','privacy_review'})
CODE_ERRORS=frozenset({'KeyError','TypeError','AttributeError','ProgrammingError','IntegrityError','AssertionError'})
REVIEW_REASONS=frozenset({'unknown','prepared_video_frame_metadata_changed','shared_content_not_confirmed',
    'processing_retries_exhausted','processor_image_missing','processor_memory_limit_or_forced_stop','processor_disk_space_exhausted',
    'processor_progress_or_time_limit','provider_access_requires_review','launch_confirmation_expired',
    'processor_code_requires_review','lecturer_identity_unverified','lecturer_camera_unconfirmed','prelecture_excluded',
    'verified_render_replacement','cancellation_excluded'})
EXCLUSIONS = ('prelecture_excluded', 'cancellation_excluded')
ROW_KEYS=frozenset({'id','kind','status','reason','error_type','http_status','stage','locations','review_reason',
    'age_seconds','idle_seconds','failures','retry_in_seconds','published','component_linked','transcript_ready',
    'captions_ready','current_worker_failure'})
BOOL_KEYS=('published','component_linked','transcript_ready','captions_ready')
INTEGER_KEYS=('age_seconds','idle_seconds','failures','retry_in_seconds')


class InvalidSnapshot(ValueError):
    pass


def source_names(hashes):
    if not isinstance(hashes, dict) or frozenset(hashes) not in (SOURCE_FILES, LEGACY_SOURCE_FILES):
        raise InvalidSnapshot('Invalid deployed-source files.')
    return sorted(hashes)


def validate_snapshot(value,now=None):
    if not isinstance(value,dict) or set(value)!={'schema','at','truncated','source_hashes','discovery','rows'}:
        raise InvalidSnapshot('Unexpected worker snapshot schema.')
    if type(value['schema']) is not int or value['schema']!=1 or type(value['truncated']) is not bool:
        raise InvalidSnapshot('Unsupported worker snapshot version.')
    discovery=value['discovery']
    if not isinstance(discovery,dict) or set(discovery)!={'failed','stale'} or any(
            type(number) is not int or not 0<=number<=1_000_000 for number in discovery.values()):
        raise InvalidSnapshot('Invalid discovery health counters.')
    try:
        stamp=datetime.fromisoformat(value['at'])
        if stamp.tzinfo is None:raise ValueError()
        age=((now or datetime.now(timezone.utc))-stamp).total_seconds()
        if not -120<=age<=1200:raise ValueError()
    except (ValueError,TypeError,OverflowError):
        raise InvalidSnapshot('Worker snapshot is stale or has an invalid timestamp.') from None
    hashes=value['source_hashes']
    source_names(hashes)
    if any(
            not isinstance(v,str) or not re.fullmatch(r'[a-f0-9]{64}',v) for v in hashes.values()):
        raise InvalidSnapshot('Invalid deployed-source hashes.')
    rows=value['rows']
    if not isinstance(rows,list) or len(rows)>1000:raise InvalidSnapshot('Invalid snapshot row count.')
    seen=set()
    for row in rows:
        if not isinstance(row,dict) or set(row)!=ROW_KEYS:raise InvalidSnapshot('Unexpected row fields.')
        if not isinstance(row['id'],str) or not re.fullmatch(r'[a-f0-9]{24}',row['id']) or row['id'] in seen:
            raise InvalidSnapshot('Invalid or duplicate opaque recording ID.')
        seen.add(row['id'])
        if any(not isinstance(row[key],str) for key in ('kind','status','reason','error_type','review_reason','stage')):
            raise InvalidSnapshot('Invalid controlled string fields.')
        if row['kind'] not in ('tutor','coach') or row['status'] not in ('queued','processing','uploading','failed','ready','unknown','excluded','replaced'):
            raise InvalidSnapshot('Invalid recording state.')
        if row['reason'] not in REASONS or row['error_type'] not in ERROR_TYPES or row['review_reason'] not in REVIEW_REASONS:
            raise InvalidSnapshot('Invalid controlled error fields.')
        if row['stage'] not in ('transfer','publication','processing','unknown'):raise InvalidSnapshot('Invalid failure stage.')
        if any(type(row[key]) is not bool for key in BOOL_KEYS):raise InvalidSnapshot('Invalid publication flags.')
        if type(row['current_worker_failure']) is not bool:raise InvalidSnapshot('Invalid failure provenance flag.')
        if any(type(row[key]) is not int or not 0<=row[key]<=31_536_000 for key in INTEGER_KEYS):
            raise InvalidSnapshot('Invalid retry/age counters.')
        if type(row['http_status']) is not int or row['http_status'] not in (0,*range(100,600)):
            raise InvalidSnapshot('Invalid provider status.')
        if not isinstance(row['locations'],list) or len(row['locations'])>5 or any(
            not isinstance(item,str) or not re.fullmatch(
                r'(?:curriculum_api|coach_api)\.[A-Za-z0-9_.]{1,150}:[A-Za-z_][A-Za-z0-9_]{0,80}:[0-9]{1,6}',item)
            for item in row['locations']):raise InvalidSnapshot('Invalid code location.')
    return value


def incident_key(row):
    # Group across lectures and unrelated deployments, not one paid call/video.
    place=row['locations'][-1].rsplit(':',1)[0] if row['locations'] else 'unknown'
    return hashlib.sha256(json.dumps([row['reason'],row['stage'],row['error_type'],place,
        row['review_reason']],separators=(',',':')).encode()).hexdigest()[:24]


def group_incidents(snapshot):
    groups={}
    for row in snapshot['rows']:
        if row['status']=='excluded' and row['review_reason'] in EXCLUSIONS:
            continue
        if row['status']=='replaced' and row['review_reason']=='verified_render_replacement':
            continue
        delivered=(row['published'] and row['component_linked'] and row['transcript_ready'] and row['captions_ready']
                   and row['reason']!='privacy_review')
        if delivered:continue
        attention=(row['status']=='failed' and row['failures']>=3 and row['age_seconds']>=900
                   or row['status']=='ready' and row['reason']=='code_failure'
                       and row['failures']>=3 and row['age_seconds']>=900
                   or row['review_reason']=='processor_code_requires_review' and row['age_seconds']>=600
                   or row['reason']=='privacy_review' and row['age_seconds']>=600
                   or row['age_seconds']>=21600)
        if not attention:continue
        key=incident_key(row)
        eligible=(row['reason']=='code_failure' and row['error_type'] in CODE_ERRORS
                  and row['stage'] in ('transfer','publication','processing') and bool(row['locations']) and row['current_worker_failure']
                  and (row['status']!='ready' or row['failures']>=3))
        # Diagnosis may propose a reviewed source fix; it cannot release a hold,
        # infer a guest identity or establish that a camera was actually on.
        eligible = eligible or (row['reason']=='privacy_review' and row['review_reason'] in (
            'shared_content_not_confirmed','lecturer_identity_unverified','lecturer_camera_unconfirmed'))
        group=groups.setdefault(key,{'key':key,'reason':row['reason'],'stage':row['stage'],
            'error_type':row['error_type'],'review_reason':row['review_reason'],'locations':row['locations'],
            'ids':[],'can_propose':False})
        if eligible:
            group['can_propose']=True
            group['locations']=row['locations']
        group['ids'].append(row['id'])
    return groups


def confirmed_delivery(snapshot,ids):
    rows={row['id']:row for row in snapshot['rows']}
    # Absence or truncation alone can never close an incident.
    return bool(ids) and all(identifier in rows and (
        rows[identifier]['status']=='excluded' and rows[identifier]['review_reason'] in EXCLUSIONS
        or rows[identifier]['status']=='replaced' and rows[identifier]['review_reason']=='verified_render_replacement'
        or rows[identifier]['reason']!='privacy_review' and all(rows[identifier][key] for key in BOOL_KEYS)) for identifier in ids)


def deployed_source_commit(hashes,repository='.'):
    names=source_names(hashes)
    paths=['backend/'+name for name in names]
    refs=subprocess.check_output(['git','rev-list','--max-count=150','origin/main','--',*paths],
                                  cwd=repository,text=True).splitlines()
    for ref in refs:
        matches=True
        for name in names:
            result=subprocess.run(['git','show',ref+':backend/'+name],cwd=repository,capture_output=True)
            if result.returncode or hashlib.sha256(result.stdout.replace(b'\r\n',b'\n')).hexdigest()!=hashes[name]:
                matches=False;break
        if matches:return ref
    return ''
