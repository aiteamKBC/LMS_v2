"""Tutors-only privacy processing before any raw Bunny transfer.

Small durable control rows use the existing import journal with a non-runnable
status. The CPU task owns a separate job lease; normal session synchronization
does not wait for FFmpeg and never writes over the job's receipt.
"""
from datetime import timedelta
from functools import lru_cache
import hashlib
import errno
import os
import uuid

from django.db import transaction
from django.db.models import Case, IntegerField, Q, Value, When
from django.utils import timezone

from .bunny_stream import BunnyStream, MissingBunnyCredential, VideoImportError, VideoUploadConflict, library_secret
from .models import CurriculumVideoImport
from .tutor_video_policy import VERSION, applies, binding, instant

POLICY_ID = uuid.uuid5(uuid.NAMESPACE_URL, 'lms:tutor-video-policy:v1')
POLICY_KIND = 'tutor_config'
JOB_KIND = 'tutor_video_job'
MEDIA_KIND = 'tutor_media'
JOURNAL_STATUS = 'reserved'
MAX_RUNNING = 6
TERMINAL = ('uploaded', 'review_required')
REVISION_RECOVERABLE = frozenset({'processing_retries_exhausted', 'processor_image_missing',
    'processor_memory_limit_or_forced_stop', 'processor_disk_space_exhausted',
    'processor_progress_or_time_limit', 'provider_access_requires_review', 'processor_code_requires_review'})
POST_ENCODE_REVIEWS = frozenset({'prepared_video_frame_metadata_changed', 'shared_content_not_confirmed'})


def approved_review_recovery(job, config):
    """Only the operator-approved fixed release can retry these held reviews.

    The new encoder must pass every normal privacy and full-file check again.
    An unrelated deployment, secret rotation or policy pause is not approval.
    """
    approval = config.get('review_recovery') or {}
    if 'imports' in approval:
        selected = approval['imports']
        if (not isinstance(selected, dict) or job.target_id not in selected
                or not job.scope.get('binding') or selected[job.target_id] != job.scope['binding']):
            return False
    return (job.scope.get('state') == 'review_required'
            and job.scope.get('reason') in POST_ENCODE_REVIEWS
            and job.scope['reason'] in approval.get('reasons', [])
            and approval.get('from_task_definition') == job.scope.get('task_definition')
            and approval.get('to_task_definition') == config.get('task_definition')
            and approval['from_task_definition'] != approval['to_task_definition'])


def completed_encoder_review(job, config):
    """A runner-owned post-encode result proves its encoder has already closed.

    This is separate from ECS container-stop evidence. Older processors lacked
    an explicit flag, so accepting their terminal contract requires an explicit
    approval for that exact source/target revision. Missing active tasks alone
    never qualify, and a still-running ECS task is always allowed to finish.
    """
    scope = job.scope
    heartbeat, started = instant(scope.get('heartbeat')), instant(scope.get('started_at'))
    return (approved_review_recovery(job, config)
            and bool(scope.get('runner_token')) and heartbeat is not None and started is not None
            and heartbeat >= started and re_full_sha(scope.get('binding'))
            and scope.get('version') == VERSION
            and scope.get('region') == config.get('region') and scope.get('cluster') == config.get('cluster')
            and (job.lease_until is None or job.lease_until <= timezone.now())
            and (scope.get('encoder_completed') is True
                 or (config.get('review_recovery') or {}).get('allow_legacy_encoder_completion') is True))


def stopped_review(task):
    # Preserve only a closed classification, never the registry URL or provider body.
    # A transient pull timeout still follows the existing bounded retry policy.
    if task.get('lastStatus') == 'STOPPED' and task.get('failure_class') == 'processor_image_missing':
        return 'processor_image_missing'
    if task.get('lastStatus') == 'STOPPED' and task.get('stopCode') == 'TaskFailedToStart':
        reason = str(task.get('stoppedReason') or '').casefold()
        if ('cannotpullcontainererror' in reason and
                any(marker in reason for marker in ('not found', 'manifest unknown', 'manifest_unknown'))):
            return 'processor_image_missing'
    codes = {row.get('exitCode') for row in task.get('containers', [])}
    if 124 in codes:
        return 'processor_progress_or_time_limit'
    if 137 in codes:
        return 'processor_memory_limit_or_forced_stop'
    return ''


def _task_state(job):
    """Retain a witnessed stop after ECS's short stopped-task history expires."""
    scope = job.scope
    job._ecs_task_missing = False
    identity = {key: scope.get(key) for key in ('task_arn', 'task_definition', 'region', 'cluster')}
    proof = scope.get('stopped_task')
    if (isinstance(proof, dict) and all(proof.get(key) == value for key, value in identity.items())
            and identity['task_arn'] and instant(proof.get('observed_at'))
            and isinstance(proof.get('exit_codes'), list)
            and all(type(code) is int for code in proof['exit_codes'])):
        result = {'lastStatus': 'STOPPED', 'containers': [{'exitCode': code} for code in proof['exit_codes']]}
        if proof.get('failure_class') == 'processor_image_missing':
            result['failure_class'] = proof['failure_class']
        return result
    response = _ecs(scope['region']).describe_tasks(cluster=scope['cluster'], tasks=[scope['task_arn']])
    tasks = response.get('tasks', [])
    failures = response.get('failures') or []
    job._ecs_task_missing = (not tasks and len(failures) == 1
                            and failures[0].get('arn') == scope['task_arn']
                            and failures[0].get('reason') == 'MISSING')
    if (response.get('failures') or len(tasks) != 1
            or tasks[0].get('taskArn', scope['task_arn']) != scope['task_arn']
            or tasks[0].get('taskDefinitionArn', scope['task_definition']) != scope['task_definition']):
        return None
    task = tasks[0]
    if task.get('lastStatus') == 'STOPPED':
        proof = {**identity, 'observed_at': timezone.now().isoformat(),
                 'exit_codes': sorted({item['exitCode'] for item in task.get('containers', [])
                                       if type(item.get('exitCode')) is int})}
        if stopped_review(task) == 'processor_image_missing':
            proof['failure_class'] = 'processor_image_missing'
        job.scope = {**scope, 'stopped_task': proof}
        job.save(update_fields=['scope', 'updated_at'])
    return task


def reconcile_jobs(limit=20, *, series_ids=()):
    """Recover dead leases on the existing scheduler, even after parent removal.

    Never free an expired running slot merely because its heartbeat is old: ECS
    must confirm that task stopped. The CPU task has its own independent timeout.
    """
    if os.environ.get('TUTOR_VIDEO_DISPATCH_ENABLED', '').lower() != 'true':
        return 0
    active = Q(scope__state__in=['launching', 'running'])
    # Capture stops promptly for held operational failures too. This uses the
    # existing loop and journal, without another service or permanent polling of
    # old missing task records. Never infer a stop from MISSING/expired leases.
    terminal = Q(scope__state__in=['failed', 'review_required', 'uploaded'])
    terminal &= Q(updated_at__gte=timezone.now()-timedelta(hours=1), scope__stopped_task__isnull=True)
    terminal &= Q(scope__task_arn__isnull=False) & ~Q(scope__task_arn='')
    rows = CurriculumVideoImport.objects.filter(target_kind=JOB_KIND, status=JOURNAL_STATUS).filter(active | terminal)
    priority = Case(When(active, then=Value(0)), default=Value(1), output_field=IntegerField())
    rows = rows.order_by(priority, 'updated_at')
    if series_ids:
        parents = CurriculumVideoImport.objects.filter(target_kind='live_session', target_id__in=series_ids)
        rows = rows.filter(target_id__in=[str(pk) for pk in parents.values_list('pk', flat=True)])
    checked = 0
    for row in rows[:max(1, min(limit, 100))]:
        if row.lease_until and row.lease_until > timezone.now():
            continue
        with transaction.atomic():
            job = CurriculumVideoImport.objects.select_for_update().get(pk=row.pk)
            state = job.scope.get('state')
            if state not in ('launching', 'running', 'failed', 'review_required', 'uploaded'):
                continue
            if job.lease_until and job.lease_until > timezone.now():
                continue
            arn = job.scope.get('task_arn')
            if not arn:
                # A child records its own ARN before it can claim running. An
                # unclaimed, ambiguous launch may never claim a closed job.
                launched = instant(job.scope.get('started_at')) or job.updated_at
                if job.scope.get('state') == 'launching' and timezone.now() - launched > timedelta(minutes=30):
                    job.scope = {**job.scope, 'state': 'review_required', 'reason': 'launch_confirmation_expired'}
                    job.save(update_fields=['scope', 'updated_at'])
                continue
            task = _task_state(job)
            if not task or task.get('lastStatus') != 'STOPPED':
                continue
            if state in ('failed', 'review_required', 'uploaded'):
                checked += 1
                continue  # Keep its reason, retry deadline and privacy boundary.
            review = stopped_review(task)
            exhausted = job.scope.get('attempt', 0) >= 3
            job.scope = {**job.scope, 'state': 'review_required' if exhausted or review else 'failed',
                         'reason': review or ('processing_retries_exhausted' if exhausted else 'processor_stopped'),
                         'retry_after': (timezone.now() + timedelta(minutes=5)).isoformat()}
            job.lease_until = None
            job.save(update_fields=['scope', 'lease_until', 'updated_at'])
            checked += 1
    return checked


def resume_repaired_jobs(limit=20, *, series_ids=()):
    """Wake repaired imports on the scheduled worker, retaining retry history.

    This does not process or publish a recording; run_pending owns those steps.
    The ordinary source/placement checks and job admission still apply.
    """
    if os.environ.get('TUTOR_VIDEO_DISPATCH_ENABLED', '').lower() != 'true':
        return 0
    config = configuration() or {}
    if config.get('enabled') is not True:
        return 0
    eligible = Q(scope__state='failed') | Q(scope__state='review_required', scope__reason__in=REVISION_RECOVERABLE)
    approval = config.get('review_recovery') or {}
    if approval.get('to_task_definition') == config.get('task_definition'):
        reviewed = Q(scope__state='review_required', scope__task_definition=approval.get('from_task_definition'),
                     scope__reason__in=POST_ENCODE_REVIEWS.intersection(approval.get('reasons', [])))
        if 'imports' in approval:
            selected = approval['imports']
            reviewed &= Q(target_id__in=list(selected) if isinstance(selected, dict) else [])
        eligible |= reviewed
    parents = CurriculumVideoImport.objects.filter(target_kind='live_session',
        status__in=['queued','processing','uploading','failed'])
    if series_ids:
        parents = parents.filter(target_id__in=series_ids)
    changed = ~Q(scope__task_definition=config.get('task_definition', ''))
    secrets_version = os.environ.get('APP_SECRETS_VERSION', '')
    if secrets_version:
        changed |= (Q(scope__secrets_version__isnull=False) & ~Q(scope__secrets_version='')
                    & ~Q(scope__secrets_version=secrets_version))
    rows = CurriculumVideoImport.objects.filter(target_kind=JOB_KIND, status=JOURNAL_STATUS,
        target_id__in=[str(pk) for pk in parents.values_list('pk', flat=True)]).filter(eligible, changed).filter(
        Q(scope__recovery_check_after__isnull=True) | Q(scope__recovery_check_after__lte=timezone.now().isoformat()))
    recovered = 0
    for row in rows.order_by('-updated_at', 'id')[:max(1, min(limit, 100))]:
        with transaction.atomic():
            control = CurriculumVideoImport.objects.select_for_update().get(pk=POLICY_ID, target_kind=POLICY_KIND)
            if control.scope != config:
                continue  # A concurrently changed policy gets a fresh pass.
            job = CurriculumVideoImport.objects.select_for_update().get(pk=row.pk)
            parent = CurriculumVideoImport.objects.select_for_update().filter(
                pk=job.target_id, target_kind='live_session', status__in=['queued','processing','uploading','failed']).first()
            if parent is None or (parent.lease_until and parent.lease_until > timezone.now()):
                continue
            if binding(parent) != job.scope.get('binding') or not _adopt_processor_revision(job, config):
                # Rotate past unconfirmed old tasks instead of letting the
                # first page starve other repaired recordings on every pass.
                job.scope = {**job.scope, 'recovery_check_after':
                             (timezone.now()+timedelta(minutes=5)).isoformat()}
                job.save(update_fields=['scope','updated_at'])
                continue
            retry = dict(parent.scope.get('recording_retry') or {})
            retry['next_at'] = timezone.now().isoformat(timespec='microseconds')
            parent.scope = {**parent.scope, 'recording_retry': retry}
            parent.save(update_fields=['scope', 'updated_at'])
            recovered += 1
    return recovered


def _uploaded_publication_receipt(parent, job):
    detail = parent.scope.get('recording_failure') or {}
    if detail.get('http_status') or detail.get('provider_delay_seconds'):
        return None
    expected = binding(parent)
    receipt = job.scope.get('receipt') or {}
    if (parent.source_url != parent.source_at_start or not parent.source_url
            or parent.scope.get('tutor_video_binding') != expected
            or job.scope.get('binding') != expected or job.scope.get('version') != VERSION
            or receipt.get('binding') != expected or receipt.get('version') != VERSION
            or receipt.get('library_id') != parent.library_id
            or receipt.get('collection_id') != parent.collection_id
            or not receipt.get('video_id') or parent.video_id not in ('', receipt['video_id'])
            or not re_full_sha(receipt.get('output_sha256')) or receipt.get('decode_verified') is not True):
        return None
    media_id = uuid.uuid5(uuid.NAMESPACE_URL, 'tutor-video-media:' + expected)
    if not CurriculumVideoImport.objects.filter(pk=media_id, target_kind=MEDIA_KIND,
            target_id=str(parent.pk), library_id=parent.library_id, collection_id=parent.collection_id,
            video_id=receipt['video_id'], scope__tutor_video_binding=expected).exists():
        return None
    try:
        if not library_secret(parent.library_id, 'API_KEY') or not library_secret(parent.library_id, 'TOKEN_KEY'):
            return None
    except VideoImportError:
        return None  # An obsolete library mapping must rotate, never block peers.
    return receipt


def resume_uploaded_publications(limit=20, *, series_ids=()):
    """Wake one old local-configuration failure after uploaded output exists.

    No provider call, encoding, upload or publication occurs here. An explicitly
    recorded provider cooldown, active lease, privacy hold or mismatched receipt
    cannot use this recovery. All normal transfer/publication checks still run.
    """
    if os.environ.get('TUTOR_VIDEO_DISPATCH_ENABLED', '').lower() != 'true':
        return 0
    config = configuration() or {}
    if config.get('enabled') is not True:
        return 0
    parents = CurriculumVideoImport.objects.filter(target_kind='live_session', status='failed',
        error='Bunny Stream is not configured. Contact an administrator.',
        scope__tutor_video_version=VERSION, scope__publication_configuration_recovery__isnull=True).filter(
        Q(lease_until__isnull=True) | Q(lease_until__lte=timezone.now()))
    if series_ids:
        parents = parents.filter(target_id__in=series_ids)
    rows = CurriculumVideoImport.objects.filter(target_kind=JOB_KIND, status=JOURNAL_STATUS,
        scope__state='uploaded', target_id__in=[str(pk) for pk in parents.values_list('pk', flat=True)]).filter(
        Q(scope__publication_recovery_check_after__isnull=True)
        | Q(scope__publication_recovery_check_after__lte=timezone.now().isoformat()))
    resumed = 0
    for row in rows.order_by('updated_at', 'id')[:max(1, min(limit, 100))]:
        with transaction.atomic():
            control = CurriculumVideoImport.objects.select_for_update().get(pk=POLICY_ID, target_kind=POLICY_KIND)
            if control.scope != config:
                break
            job = CurriculumVideoImport.objects.select_for_update().get(pk=row.pk)
            check_after = instant(job.scope.get('publication_recovery_check_after'))
            if check_after and check_after > timezone.now():
                continue
            parent = parents.select_for_update().filter(pk=job.target_id).first()
            if parent is None or job.scope.get('state') != 'uploaded':
                continue
            if parent.scope.get('publication_configuration_recovery'):
                continue  # One bounded wake, never an error/backoff reset loop.
            receipt = _uploaded_publication_receipt(parent, job)
            if receipt is None:
                # Oldest unchecked first; rejected rows move behind the rest.
                # A short cooldown also prevents repeated work on a small queue.
                job.scope = {**job.scope, 'publication_recovery_check_after':
                             (timezone.now()+timedelta(minutes=5)).isoformat()}
                job.save(update_fields=['scope', 'updated_at'])
                continue
            retry = dict(parent.scope.get('recording_retry') or {})
            previous_next_at = retry.get('next_at')
            retry['next_at'] = timezone.now().isoformat(timespec='microseconds')
            parent.scope = {**parent.scope, 'recording_retry': retry,
                'publication_configuration_recovery': {'at': retry['next_at'], 'job_id': str(job.pk),
                    'output_sha256': receipt['output_sha256'], 'previous_next_at': previous_next_at}}
            parent.save(update_fields=['scope', 'updated_at'])
            resumed += 1
    return resumed


def configuration():
    row = CurriculumVideoImport.objects.filter(pk=POLICY_ID, target_kind=POLICY_KIND).first()
    if row is not None and not isinstance(row.scope, dict):
        raise VideoImportError('The saved tutor processing policy is unreadable; no original was uploaded.')
    return dict(row.scope) if row is not None else None


def defer_to_worker(asset):
    """A web poll must not claim a protected recording's durable retry lease.

    Only the configured dispatcher can transfer/publish these imports. Reading
    them from an API runtime with different credentials must leave the saved
    status, provider cooldown and publication receipt unchanged.
    """
    if asset.target_kind != 'live_session' or os.environ.get('TUTOR_VIDEO_DISPATCH_ENABLED', '').lower() == 'true':
        return False
    if asset.scope.get('tutor_video_version') == VERSION:
        return True
    try:
        return applies(asset, configuration())
    except ValueError:
        return True  # A malformed activation cannot opt into another uploader.


def exclude_deferred_imports(rows):
    """Keep dispatcher-owned rows from filling the material uploader's batch."""
    if os.environ.get('TUTOR_VIDEO_DISPATCH_ENABLED', '').lower() == 'true':
        from .recording_retry import without_held_transfers
        return without_held_transfers(rows)
    protected = Q(scope__tutor_video_version=VERSION)
    try:
        config = configuration()
    except VideoImportError:
        config = {'enabled': True}  # Malformed policy: defer all live imports.
    if config and (config.get('enabled') is True or config.get('activated_at')):
        cutoff = instant(config.get('activated_at'))
        if cutoff is None:
            deferred = rows.filter(target_kind='live_session')
            return rows.exclude(pk__in=deferred.values('pk'))
        protected |= Q(created_at__gte=cutoff)
    deferred = rows.filter(target_kind='live_session').filter(protected)
    return rows.exclude(pk__in=deferred.values('pk'))


@lru_cache(maxsize=4)
def _ecs(region):
    import boto3
    from botocore.config import Config
    return boto3.Session(region_name=region).client('ecs', config=Config(
        connect_timeout=10, read_timeout=30,
        retries={'mode': 'standard', 'total_max_attempts': 3}))


def _job(asset, config):
    digest = binding(asset)
    identifier = uuid.uuid5(uuid.NAMESPACE_URL, 'tutor-video-job:' + digest)
    job, _ = CurriculumVideoImport.objects.get_or_create(pk=identifier, defaults={
        'target_kind': JOB_KIND, 'target_id': str(asset.pk), 'component_id': asset.component_id,
        'fingerprint': hashlib.sha256(('tutor-video-job:' + digest).encode()).hexdigest(),
        'library_id': asset.library_id, 'collection_id': asset.collection_id,
        'status': JOURNAL_STATUS, 'title': 'Tutor video preparation',
        'scope': {'version': VERSION, 'binding': digest, 'state': 'waiting', 'attempt': 0,
                  'cluster': config['cluster'], 'region': config['region'],
                  'secrets_version': os.environ.get('APP_SECRETS_VERSION', ''),
                  'task_definition': config['task_definition'], 'network': config['network']}})
    if (job.target_kind != JOB_KIND or job.target_id != str(asset.pk)
            or job.scope.get('binding') != digest or job.scope.get('version') != VERSION):
        raise VideoImportError('The tutor video job no longer matches this recording destination.')
    return job


def media_for(asset):
    """A private upload journal that the parent's normal polling never saves.

    The ordinary video worker saves its entire scope on release. Keeping POST
    creation intent here prevents that save from erasing an in-flight claim.
    """
    digest = binding(asset)
    identifier = uuid.uuid5(uuid.NAMESPACE_URL, 'tutor-video-media:' + digest)
    media, _ = CurriculumVideoImport.objects.get_or_create(pk=identifier, defaults={
        'target_kind': MEDIA_KIND, 'target_id': str(asset.pk), 'component_id': asset.component_id,
        'fingerprint': hashlib.sha256(('tutor-video-media:' + digest).encode()).hexdigest(),
        'library_id': asset.library_id, 'collection_id': asset.collection_id,
        'title': asset.title, 'status': JOURNAL_STATUS,
        'scope': {'tutor_video_version': VERSION, 'tutor_video_binding': digest}})
    if (media.target_kind != MEDIA_KIND or media.target_id != str(asset.pk)
            or media.library_id != asset.library_id or media.collection_id != asset.collection_id
            or media.scope.get('tutor_video_binding') != digest):
        raise VideoImportError('The prepared media journal belongs to another recording destination.')
    return media


def _adopt_processor_revision(job, config):
    """Recover operational failures and explicitly approved post-encode reviews.

    Called under both admission/job locks. Require proof that the previous ECS
    process stopped, or its runner already closed the encoder after an approved
    validation result; a changed deployment cannot create a second live encoder.
    Keep at most two revision recoveries, with the usual three tries per revision.
    """
    scope = job.scope
    secrets_version = os.environ.get('APP_SECRETS_VERSION', '')
    changed = (scope.get('task_definition') != config['task_definition']
               or bool(scope.get('secrets_version')) and bool(secrets_version) and scope['secrets_version'] != secrets_version)
    state = scope.get('state')
    eligible = (state in ('waiting', 'failed') or
                (state == 'review_required' and scope.get('reason') in REVISION_RECOVERABLE)
                or approved_review_recovery(job, config))
    # Rotating credentials cannot repair an expired registry digest.
    if (scope.get('reason') == 'processor_image_missing'
            and scope.get('task_definition') == config['task_definition']):
        return False
    if not changed or not eligible:
        return False
    history = list(scope.get('revision_recoveries') or [])
    if len(history) >= 2:
        return False
    arn = scope.get('task_arn')
    completion_proof = False
    if arn:
        task = _task_state(job)
        completion_proof = (task is None and getattr(job, '_ecs_task_missing', False)
                            and completed_encoder_review(job, config))
        if not completion_proof and (not task or task.get('lastStatus') != 'STOPPED'):
            return False
    elif state != 'waiting' and scope.get('reason') != 'dispatch_rejected':
        return False
    history.append({'task_definition': scope.get('task_definition'), 'attempts': scope.get('attempt', 0),
                    'secrets_version': scope.get('secrets_version', ''),
                    'reason': scope.get('reason', ''), 'recovered_at': timezone.now().isoformat(),
                    'task_arn': arn or '', 'diagnostics': scope.get('diagnostics', {}),
                    'stopped_task': job.scope.get('stopped_task'),
                    'heartbeat': scope.get('heartbeat'),
                    'completion_evidence': 'closed_encoder_review' if completion_proof else 'ecs_stopped_or_never_started'})
    job.scope = {**scope, 'state': 'waiting', 'attempt': 0, 'task_arn': '', 'runner_token': '',
                 'client_token': '', 'reason': '', 'encoder_completed': False, 'diagnostics': {}, 'revision_recoveries': history,
                 'task_definition': config['task_definition'], 'region': config['region'],
                 'cluster': config['cluster'], 'network': config['network'], 'secrets_version': secrets_version}
    job.lease_until = None
    job.save(update_fields=['scope', 'lease_until', 'updated_at'])
    return True


def dispatch(asset, config):
    job = _job(asset, config)
    with transaction.atomic():
        # Serialize admissions, not encoding. Unrelated imports keep their leases.
        CurriculumVideoImport.objects.select_for_update().get(pk=POLICY_ID, target_kind=POLICY_KIND)
        job = CurriculumVideoImport.objects.select_for_update().get(pk=job.pk)
        if asset.target_kind == 'live_session':
            _adopt_processor_revision(job, config)
        state = job.scope.get('state')
        if state in TERMINAL:
            return job
        retry_after = instant(job.scope.get('retry_after'))
        if retry_after and retry_after > timezone.now():
            return job
        if state == 'running' and job.lease_until and job.lease_until > timezone.now():
            return job
        if state == 'launching' and job.scope.get('task_arn'):
            task = _task_state(job)
            if not task:
                raise VideoImportError('The previous tutor video task needs confirmation before retry.')
            if task.get('lastStatus') != 'STOPPED':
                return job
            if stopped_review(task):
                job.scope = {**job.scope, 'state': 'review_required', 'reason': stopped_review(task)}
                job.save(update_fields=['scope', 'updated_at'])
                return job
            # Image-pull/startup errors can stop a task before run_job claims it.
            state = 'failed'
        if state in ('running', 'failed'):
            # A retry waits for ECS to prove the earlier process has stopped.
            if state == 'running' and not job.scope.get('task_arn'):
                raise VideoImportError('The previous tutor video task needs confirmation before retry.')
            if job.scope.get('task_arn'):
                task = _task_state(job)
                if not task:
                    raise VideoImportError('The previous tutor video task needs confirmation before retry.')
                if task.get('lastStatus') != 'STOPPED':
                    return job
                if stopped_review(task):
                    job.scope = {**job.scope, 'state': 'review_required', 'reason': stopped_review(task)}
                    job.save(update_fields=['scope', 'updated_at'])
                    return job
            if job.scope.get('attempt', 0) >= 3:
                job.scope = {**job.scope, 'state': 'review_required', 'reason': 'processing_retries_exhausted'}
                job.save(update_fields=['scope', 'updated_at'])
                return job
            state = 'waiting'
        if state == 'waiting':
            active = CurriculumVideoImport.objects.filter(target_kind=JOB_KIND, status=JOURNAL_STATUS,
                scope__state__in=['launching', 'running']).exclude(pk=job.pk).count()
            if active >= max(1, min(int(config.get('max_running', 1)), MAX_RUNNING)):
                return job
            attempt = job.scope.get('attempt', 0) + 1
            generation = len(job.scope.get('revision_recoveries') or [])
            identity = f'{job.pk}:{attempt}' + (f':revision:{generation}' if generation else '')
            token = hashlib.sha256(identity.encode()).hexdigest()
            job.scope.pop('stopped_task', None)
            job.scope = {**job.scope, 'state': 'launching', 'attempt': attempt, 'client_token': token,
                         'started_at': timezone.now().isoformat(), 'runner_token': '', 'task_arn': '',
                         'dispatch_revision': 2, 'retry_after': ''}
            job.lease_until = timezone.now() + timedelta(minutes=10)
            job.save(update_fields=['scope', 'lease_until', 'updated_at'])
        elif state != 'launching':
            raise VideoImportError('The tutor recording is awaiting a supported processing state.')
    # Reusing the persisted clientToken recovers an accepted RunTask whose
    # response was lost; a network timeout cannot launch a second encoding job.
    try:
        response = _ecs(job.scope['region']).run_task(
            cluster=job.scope['cluster'], taskDefinition=job.scope['task_definition'],
            launchType='FARGATE', platformVersion='LATEST', count=1,
            clientToken=job.scope['client_token'],
            networkConfiguration=job.scope['network'],
            overrides={'containerOverrides': [{'name': 'worker', 'command': [
                'python', '-u', 'manage.py', 'process_tutor_video', '--job-id', str(job.pk)]}]},
            startedBy=str(job.pk) if job.scope.get('dispatch_revision') == 2 else 'tutor-video',
            enableExecuteCommand=False)
    except Exception:
        raise VideoImportError('AWS tutor video dispatch could not be confirmed; the original was not sent to Bunny.') from None
    tasks = response.get('tasks', [])
    if response.get('failures') and not tasks:
        with transaction.atomic():
            current = CurriculumVideoImport.objects.select_for_update().get(pk=job.pk)
            if current.scope.get('client_token') == job.scope['client_token'] and current.scope.get('state') == 'launching':
                current.scope = {**current.scope, 'state': 'failed', 'task_arn': '', 'reason': 'dispatch_rejected'}
                current.lease_until = None
                current.save(update_fields=['scope', 'lease_until', 'updated_at'])
    if response.get('failures') or len(tasks) != 1 or not tasks[0].get('taskArn'):
        raise VideoImportError('AWS could not start tutor video preparation; the original was not sent to Bunny.')
    with transaction.atomic():
        current = CurriculumVideoImport.objects.select_for_update().get(pk=job.pk)
        if current.scope.get('client_token') == job.scope['client_token']:
            current.scope = {**current.scope, 'task_arn': tasks[0]['taskArn']}
            current.save(update_fields=['scope', 'updated_at'])
        return current


def transfer_if_required(asset, artifact, source):
    """Return True if this new tutor recording is owned by the privacy flow."""
    if asset.target_kind != 'live_session':
        return False
    config = configuration()
    sticky = asset.scope.get('tutor_video_version') == VERSION
    try:
        needed = sticky or applies(asset, config)
    except ValueError:
        raise VideoImportError('Tutor video policy needs review; no original was uploaded.') from None
    if not needed:
        return False
    if source != asset.source_url or source != asset.source_at_start:
        raise VideoImportError('The tutor video source changed before preparation.')
    from .tutor_video_evidence import reviewed_part_exclusion
    reviewed = reviewed_part_exclusion(asset)
    if reviewed:
        asset.status, asset.error = 'processing', ''
        asset.scope = {**asset.scope, 'tutor_part_exclusion': {
            'binding':binding(asset),'source_sha256':reviewed['source_sha256'],'published':False}}
        return True  # Stay retryable until the normal publisher commits the exclusion.
    if not config or config.get('enabled') is not True:
        raise VideoImportError('Tutor video preparation is paused; no original was uploaded.')
    try:
        client = BunnyStream(asset.library_id)
    except MissingBunnyCredential:
        if os.environ.get('TUTOR_VIDEO_DISPATCH_ENABLED', '').lower() == 'true':
            raise  # The owning worker must report its own missing configuration.
        # A web/legacy runtime without this library's secret cannot declare a
        # central processor failure or take over publication. Leave the saved
        # import pending for the configured scheduler; never fall back to raw.
        asset.status = 'processing'
        return True
    from .meetings.infrastructure.bunny_module_collections import recording_collection
    recording_collection(asset, client)
    expected = binding(asset)
    if not sticky:
        if asset.video_id or any(asset.scope.get(key) for key in (
                'direct_fetch_requested_at', 'bunny_fetch_requested_at', 'shared_recording_owner_id')):
            raise VideoImportError('An earlier uploader already owns this tutor recording. Privacy review is required.')
        asset.scope = {**asset.scope, 'tutor_video_version': VERSION, 'tutor_video_binding': expected}
        asset.save(update_fields=['scope', 'updated_at'])
    elif asset.scope.get('tutor_video_binding') != expected:
        raise VideoImportError('The tutor video destination changed. Review is required.')
    job = (dispatch(asset, config) if os.environ.get('TUTOR_VIDEO_DISPATCH_ENABLED', '').lower() == 'true'
           else _job(asset, config))
    state = job.scope.get('state')
    if state == 'review_required':
        if job.scope.get('reason') in REVISION_RECOVERABLE:
            raise VideoImportError('Video preparation needs an operational repair. The original is retained; processing can resume after a verified update.')
        raise VideoImportError('This recording requires video privacy review. The original was not sent to Bunny.')
    if state != 'uploaded':
        asset.status = 'processing'
        return True
    receipt = job.scope.get('receipt', {})
    required_visual = asset.scope.get('tutor_render_revision')
    from .tutor_video_speaker import satisfies_visual_receipt
    if required_visual and not satisfies_visual_receipt(required_visual, receipt):
        raise VideoImportError('The requested tutor visual revision has not been verified; the current player is retained.')
    media = media_for(asset)
    if (receipt.get('version') != VERSION or receipt.get('binding') != expected
            or not media.video_id or receipt.get('video_id') != media.video_id
            or asset.video_id not in ('', media.video_id) or receipt.get('library_id') != asset.library_id
            or receipt.get('collection_id') != asset.collection_id
            or not re_full_sha(receipt.get('output_sha256')) or not receipt.get('decode_verified')):
        raise VideoImportError('The prepared tutor video receipt could not be verified.')
    asset.video_id = media.video_id
    video = client.video(asset.video_id)
    from .meetings.infrastructure.live_recording_routing import tags_of
    tags = tags_of(video)
    if (video.get('guid') != asset.video_id or video.get('collectionId') != asset.collection_id
            or video.get('status') in (5, 6)
            or tags.get('lms.tutor_video_version') != VERSION
            or tags.get('lms.tutor_video_binding') != expected
            or tags.get('lms.tutor_video_output_sha256') != receipt.get('output_sha256')):
        raise VideoImportError('The prepared tutor video needs review at Bunny.')
    asset.scope = {**asset.scope, 'tutor_video_receipt': receipt}
    asset.save(update_fields=['scope', 'video_id', 'updated_at'])
    asset.status = 'ready' if video.get('status') == 4 else 'processing'
    if asset.status == 'ready':
        from .meetings.infrastructure.live_recording_migration import verify_live_playback
        verify_live_playback(asset, client)
    return True


def re_full_sha(value):
    return isinstance(value, str) and len(value) == 64 and all(c in '0123456789abcdef' for c in value)


def update_job(job_id, token, state, **values):
    with transaction.atomic():
        job = CurriculumVideoImport.objects.select_for_update().get(pk=job_id, target_kind=JOB_KIND)
        if job.scope.get('runner_token') != token or job.scope.get('state') != 'running':
            raise VideoImportError('The tutor video task no longer owns this processing job.')
        job.scope = {**job.scope, **values, 'state': state, 'heartbeat': timezone.now().isoformat()}
        job.lease_until = timezone.now() + timedelta(minutes=10) if state == 'running' else None
        job.save(update_fields=['scope', 'lease_until', 'updated_at'])
        return job


def run_job(job_id):
    from .tutor_video_runtime import own_task_arn, watchdog
    token = uuid.uuid4().hex
    started = timezone.now()
    pending = CurriculumVideoImport.objects.get(pk=job_id, target_kind=JOB_KIND)
    if pending.scope.get('state') != 'launching':
        return
    own_arn = own_task_arn(pending.scope)
    with transaction.atomic():
        job = CurriculumVideoImport.objects.select_for_update().get(pk=job_id, target_kind=JOB_KIND)
        if job.scope.get('state') != 'launching':
            return  # Another task already owns or completed this exact job.
        asset = CurriculumVideoImport.objects.get(pk=job.target_id, target_kind__in=['live_session', 'tutor_smoke'])
        if asset.target_kind == 'tutor_smoke' and asset.scope.get('tutor_video_smoke') is not True:
            raise VideoImportError('The smoke task has no explicit test boundary.')
        if binding(asset) != job.scope.get('binding') or asset.scope.get('tutor_video_version') != VERSION:
            raise VideoImportError('The tutor video job is no longer linked to this recording.')
        if job.scope.get('task_arn') and own_arn and job.scope['task_arn'] != own_arn:
            raise VideoImportError('Another CPU task owns this tutor video job.')
        job.scope = {**job.scope, 'state': 'running', 'runner_token': token,
                     'task_arn': own_arn or job.scope.get('task_arn', '')}
        job.lease_until = timezone.now() + timedelta(minutes=10)
        job.save(update_fields=['scope', 'lease_until', 'updated_at'])
    last_heartbeat = timezone.now()

    last_source_check = started

    def heartbeat(pulse):
        nonlocal last_heartbeat
        nonlocal last_source_check
        pulse()
        if (timezone.now() - last_heartbeat).total_seconds() >= 30:
            update_job(job.pk, token, 'running')
            last_heartbeat = timezone.now()
        if (timezone.now() - started).total_seconds() > 6 * 3600:
            raise VideoImportError('Tutor video processing exceeded its supported time budget.')
        if (timezone.now() - last_source_check).total_seconds() >= 300:
            from .tutor_video_evidence import current_recording
            current = CurriculumVideoImport.objects.get(pk=asset.pk)
            if binding(current) != job.scope['binding']:
                from .tutor_video_vision import PrivacyReview
                raise PrivacyReview('recording_destination_changed')
            current_recording(current)
            last_source_check = timezone.now()

    try:
        from .tutor_video_pipeline import prepare_and_upload
        with watchdog() as pulse:
            receipt = prepare_and_upload(asset, heartbeat=lambda: heartbeat(pulse),
                previous=job.scope.get('prepared_receipt'),
                remember=lambda receipt: update_job(job.pk, token, 'running', prepared_receipt=receipt))
        update_job(job.pk, token, 'uploaded', receipt=receipt)
    except Exception as failure:
        # Never persist provider messages, signed URLs, names, or transcript text.
        reason = getattr(failure, 'review_code', '')
        status = getattr(failure, 'status_code', None)
        if not reason and status in (401, 403):
            reason = 'provider_access_requires_review'
        if not reason and isinstance(failure, MissingBunnyCredential):
            reason = 'provider_access_requires_review'
        if not reason and isinstance(failure, (TypeError, KeyError, AttributeError)):
            reason = 'processor_code_requires_review'
        if not reason and status in (400, 404, 410, 413):
            reason = 'provider_request_requires_review'
        if not reason and isinstance(failure, VideoUploadConflict):
            reason = 'prepared_upload_conflict'
        if not reason and isinstance(failure, OSError) and failure.errno == errno.ENOSPC:
            reason = 'processor_disk_space_exhausted'
        from .recording_backoff import provider_delay
        from .recording_retry import failure_details
        from .recording_health import source_hashes
        delay = max(5 * 60 * min(job.scope.get('attempt', 1), 3), provider_delay(failure))
        update_job(job.pk, token, 'review_required' if reason else 'failed',
                   reason=reason or type(failure).__name__,
                   diagnostics=getattr(failure, 'diagnostics', {}) if reason else {},
                   encoder_completed=getattr(failure, 'encoder_completed', False) is True,
                   failure=failure_details(failure, 'processing'), failure_source_hashes=source_hashes(),
                   retry_after=(timezone.now() + timedelta(seconds=delay)).isoformat())
        raise VideoImportError('Tutor video preparation did not complete. No original was uploaded.') from None
