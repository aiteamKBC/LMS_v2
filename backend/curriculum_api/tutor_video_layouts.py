"""Source-bound approval for a share pane indistinguishable from a speaker pane.

Geometry alone cannot authorize source pixels in this Teams view. An operator
reviews the share, binds the approval to its original hash and fixed processor,
and the ordinary worker still verifies every layout and lecturer camera.
"""
import uuid

from .tutor_video_policy import binding, instant

WIDE_SHARE = 'wide-share-column-v1'
DARK_SLIDES = 'reviewed-navy-slides-v1'
KIND = 'tutor_layout_ok'


def approval_id(asset):
    return uuid.uuid5(uuid.NAMESPACE_URL, 'lms:tutor-wide-share:v1:' + str(asset.pk))


def approved_wide_share(asset, source_sha256):
    return approved_profile(asset, source_sha256) == WIDE_SHARE


def confirm_replacement_share(previous, replacement, task_definition):
    """Record a fresh operator review inside the locked visual rebuild transaction."""
    import hashlib
    import re
    from django.utils import timezone
    from .bunny_stream import VideoImportError
    from .models import CurriculumVideoImport
    receipt = previous.scope['tutor_video_receipt']
    if (receipt.get('layout_profile') is not None
            or previous.scope.get('live_playback_verified_video_id') != previous.video_id
            or previous.scope.get('live_playback_verified_library_id') != previous.library_id
            or not re.fullmatch(r'arn:aws:ecs:[a-z0-9-]+:\d{12}:task-definition/[\w-]+:[1-9]\d*', task_definition)
            or CurriculumVideoImport.objects.filter(pk__in=[approval_id(previous), approval_id(replacement)]).exists()):
        raise VideoImportError('The current recording cannot receive a new wide presentation review.')
    digest = receipt['source_sha256']
    CurriculumVideoImport.objects.create(pk=approval_id(replacement), target_kind=KIND,
        target_id=str(replacement.pk), component_id=replacement.component_id, status='reserved',
        fingerprint=hashlib.sha256(('lms:tutor-wide-share:v1:'+str(replacement.pk)).encode()).hexdigest(),
        title='Reviewed replacement presentation', scope={'version': 1, 'profile': WIDE_SHARE,
            'binding': binding(replacement), 'source_sha256': digest, 'task_definition': task_definition,
            'reviewed_from_import_id': str(previous.pk), 'reviewed_video_id': previous.video_id,
            'approved_at': timezone.now().isoformat()})
    if not approved_wide_share(replacement, digest):
        raise VideoImportError('The replacement presentation review could not be verified.')


def approved_profile(asset, source_sha256):
    from .models import CurriculumVideoImport
    from .tutor_video_jobs import configuration
    row = CurriculumVideoImport.objects.filter(pk=approval_id(asset), target_kind=KIND,
                                               target_id=str(asset.pk), status='reserved').first()
    if row is None or row.component_id != asset.component_id or not isinstance(row.scope, dict):
        return None
    value, config = row.scope, configuration() or {}
    if (value.get('version') == 1 and value.get('profile') in (WIDE_SHARE, DARK_SLIDES)
            and not value.get('revoked_at')
            and value.get('binding') == binding(asset) and value.get('source_sha256') == source_sha256
            and len(str(source_sha256)) == 64 and instant(value.get('approved_at')) is not None
            and config.get('enabled') is True and bool(config.get('task_definition'))
            and value.get('task_definition') == config['task_definition']):
        return value['profile']
    return None


def inherit_reviewed_layout(previous, replacement, task_definition):
    """An explicit rebuild may reuse only its already reviewed original bytes."""
    import hashlib
    import re
    from django.utils import timezone
    from .bunny_stream import VideoImportError
    from .meetings.infrastructure.live_recording_migration import checked_previous
    from .models import CurriculumVideoImport
    from .tutor_video_jobs import configuration
    from .meetings.infrastructure.tutor_video_rebuild import processed_source
    receipt = previous.scope.get('tutor_video_receipt') or {}
    profile = receipt.get('layout_profile')
    if profile not in (WIDE_SHARE, DARK_SLIDES):
        return
    review = CurriculumVideoImport.objects.filter(pk=approval_id(previous), target_kind=KIND,
        target_id=str(previous.pk), component_id=previous.component_id, status='reserved').first()
    value = review.scope if review and isinstance(review.scope, dict) else {}
    config = configuration() or {}
    owner = checked_previous(replacement)
    task_pattern = r'arn:aws:ecs:[a-z0-9-]+:\d{12}:task-definition/[\w-]+:[1-9]\d*'
    reviewed_task = value.get('task_definition') or ''
    if (not processed_source(previous) or owner is None or owner.pk != previous.pk
            or value.get('version') != 1 or value.get('profile') != profile or value.get('revoked_at')
            or value.get('binding') != binding(previous)
            or value.get('source_sha256') != receipt.get('source_sha256')
            or instant(value.get('approved_at')) is None
            or not isinstance(reviewed_task, str) or not re.fullmatch(task_pattern, reviewed_task)
            or not re.fullmatch(task_pattern, task_definition)
            or reviewed_task.rsplit(':',1)[0] != task_definition.rsplit(':',1)[0]
            or config.get('enabled') is not True or config.get('task_definition') != task_definition):
        raise VideoImportError('The wide presentation source review cannot be carried to this rebuild.')
    inherited = {'version':1, 'profile':profile, 'binding':binding(replacement),
        'source_sha256':receipt['source_sha256'], 'task_definition':task_definition,
        'inherited_from_import_id':str(previous.pk), 'approved_at':timezone.now().isoformat()}
    saved, created = CurriculumVideoImport.objects.get_or_create(pk=approval_id(replacement), defaults={
        'target_kind':KIND, 'target_id':str(replacement.pk), 'component_id':replacement.component_id,
        'fingerprint':hashlib.sha256(('lms:tutor-wide-share:v1:'+str(replacement.pk)).encode()).hexdigest(),
        'title':'Reviewed source-bound wide presentation', 'status':'reserved', 'scope':inherited})
    if not created and (saved.target_kind != KIND or saved.target_id != str(replacement.pk)
            or saved.component_id != replacement.component_id or saved.status != 'reserved'
            or not isinstance(saved.scope, dict)
            or {k:v for k,v in saved.scope.items() if k!='approved_at'} != {k:v for k,v in inherited.items() if k!='approved_at'}
            or instant(saved.scope.get('approved_at')) is None):
        raise VideoImportError('Another source review already owns this visual replacement.')
