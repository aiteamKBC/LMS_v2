"""Source-bound approval for a share pane indistinguishable from a speaker pane.

Geometry alone cannot authorize source pixels in this Teams view. An operator
reviews the share, binds the approval to its original hash and fixed processor,
and the ordinary worker still verifies every layout and lecturer camera.
"""
import uuid

from .tutor_video_policy import binding, instant

WIDE_SHARE = 'wide-share-column-v1'
KIND = 'tutor_layout_ok'


def approval_id(asset):
    return uuid.uuid5(uuid.NAMESPACE_URL, 'lms:tutor-wide-share:v1:' + str(asset.pk))


def approved_wide_share(asset, source_sha256):
    from .models import CurriculumVideoImport
    from .tutor_video_jobs import configuration
    row = CurriculumVideoImport.objects.filter(pk=approval_id(asset), target_kind=KIND,
                                               target_id=str(asset.pk), status='reserved').first()
    if row is None:
        return False
    value, config = row.scope, configuration() or {}
    return (value.get('version') == 1 and value.get('profile') == WIDE_SHARE
            and value.get('binding') == binding(asset) and value.get('source_sha256') == source_sha256
            and len(str(source_sha256)) == 64 and instant(value.get('approved_at')) is not None
            and config.get('enabled') is True and bool(config.get('task_definition'))
            and value.get('task_definition') == config['task_definition'])
