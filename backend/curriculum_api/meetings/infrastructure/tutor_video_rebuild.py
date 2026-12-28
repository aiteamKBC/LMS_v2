"""Explicit, reversible visual upgrades; retain the current player until ready."""
import hashlib
import re
import uuid

from ...bunny_stream import VideoImportError
from ...tutor_video_policy import VERSION, binding
from ...tutor_video_speaker import VISUAL_REVISION, SUPPORTED_VISUAL_REVISIONS

SCOPE_FIELDS = ('programme_id', 'programme_name', 'cohort_id', 'cohort_name', 'group_id', 'group_name',
    'module_id', 'module_title', 'series_id', 'occurrence_id', 'artifact_id', 'graph_artifact_id',
    'session_number', 'content_correlation_id', 'call_id', 'component_ids', 'week_ids', 'recording_identity')


def processed_source(asset):
    receipt = asset.scope.get('tutor_video_receipt') or {}
    return (asset.target_kind == 'live_session' and asset.status == 'ready' and bool(asset.video_id)
            and bool(asset.library_id) and bool(asset.collection_id)
            and asset.scope.get('tutor_video_version') == VERSION
            and receipt.get('version') == VERSION and receipt.get('decode_verified') is True
            and receipt.get('binding') == binding(asset)
            and receipt.get('video_id') == asset.video_id
            and receipt.get('library_id') == asset.library_id
            and receipt.get('collection_id') == asset.collection_id
            and re.fullmatch(r'[0-9a-f]{64}', str(receipt.get('source_sha256', ''))) is not None
            and re.fullmatch(r'[0-9a-f]{64}', str(receipt.get('output_sha256', ''))) is not None)


def same_library_upgrade(asset, previous):
    return (asset.scope.get('tutor_render_revision') in SUPPORTED_VISUAL_REVISIONS and processed_source(previous)
            and asset.library_id == previous.library_id and asset.collection_id == previous.collection_id)


def is_visual_upgrade(asset):
    return bool(asset.scope.get('previous_live_import_id') and asset.scope.get('tutor_render_revision') in SUPPORTED_VISUAL_REVISIONS)


def verify_visual_source(asset, source_sha256):
    if not is_visual_upgrade(asset):
        return
    from .live_recording_migration import checked_previous
    from ...tutor_video_vision import PrivacyReview
    previous = checked_previous(asset)
    if previous.scope['tutor_video_receipt']['source_sha256'] != source_sha256:
        raise PrivacyReview('visual_upgrade_source_hash_changed')


def queue_visual_upgrade(asset, *, expected_video_id, source_sha256, task_definition, confirm_wide_share=False):
    from django.db import transaction
    from ...models import CurriculumVideoImport
    from .live_recording_migration import PREVIOUS, REPLACEMENT, checked_previous, replacement_import
    from curriculum_api.tutor_video_jobs import configuration, POLICY_ID, POLICY_KIND
    from curriculum_api.tutor_video_evidence import current_recording, has_new_guest_confirmation
    from curriculum_api.tutor_video_layouts import approved_wide_share

    def existing(parent):
        replacement = replacement_import(parent)
        if (replacement.scope.get('tutor_render_revision') != VISUAL_REVISION
                or (confirm_wide_share and (replacement.scope.get(PREVIOUS) != str(parent.pk)
                    or not approved_wide_share(replacement, source_sha256)))):
            raise VideoImportError('Another replacement already owns this recording.')
        return replacement

    config = configuration() or {}
    if not config.get('enabled') or config.get('task_definition') != task_definition:
        raise VideoImportError('The reviewed visual processor must be active before queuing this upgrade.')
    if (not processed_source(asset) or asset.video_id != expected_video_id
            or asset.scope['tutor_video_receipt'].get('source_sha256') != source_sha256
            or not re.fullmatch(r'[0-9a-f]{64}', str(source_sha256))
            or (asset.scope['tutor_video_receipt'].get('visual_revision') == VISUAL_REVISION
                and not has_new_guest_confirmation(asset))):
        raise VideoImportError('The completed tutor render changed or does not need this visual upgrade.')
    if asset.scope.get(PREVIOUS):
        previous = checked_previous(asset)
        if not is_visual_upgrade(asset) or previous.scope.get(REPLACEMENT) != str(asset.pk):
            raise VideoImportError('The completed tutor render is not the verified replacement head.')
    if asset.scope.get(REPLACEMENT):
        return existing(asset)
    current_recording(asset)  # Active occurrence, original Microsoft source and owner scope.
    identity = hashlib.sha256(('tutor-visual-upgrade-v1:' + str(asset.pk) + ':' + VISUAL_REVISION).encode()).hexdigest()
    with transaction.atomic():
        active_policy = CurriculumVideoImport.objects.select_for_update().get(pk=POLICY_ID, target_kind=POLICY_KIND)
        if not active_policy.scope.get('enabled') or active_policy.scope.get('task_definition') != task_definition:
            raise VideoImportError('The reviewed visual processor changed while the upgrade was being queued.')
        previous = CurriculumVideoImport.objects.select_for_update().get(pk=asset.pk)
        if previous.scope.get(REPLACEMENT):
            return existing(previous)
        if (not processed_source(previous) or previous.video_id != expected_video_id
                or previous.scope['tutor_video_receipt'].get('source_sha256') != source_sha256
                or previous.source_url != asset.source_url or previous.source_at_start != asset.source_at_start):
            raise VideoImportError('The current tutor render changed while the upgrade was being queued.')
        if previous.scope.get(PREVIOUS):
            ancestor = checked_previous(previous)
            if not is_visual_upgrade(previous) or ancestor.scope.get(REPLACEMENT) != str(previous.pk):
                raise VideoImportError('The completed tutor render is not the verified replacement head.')
        # Rebuild source scope, not transfer state, cached bytes or caption claims.
        scope = {key: previous.scope[key] for key in SCOPE_FIELDS if key in previous.scope}
        scope.update({PREVIOUS: str(previous.pk), 'tutor_render_revision': VISUAL_REVISION,
                      'recording_identity': previous.scope.get('recording_identity') or previous.fingerprint})
        replacement, created = CurriculumVideoImport.objects.get_or_create(fingerprint=identity, defaults={
            'id': uuid.uuid5(uuid.NAMESPACE_URL, identity), 'target_kind': 'live_session',
            'target_id': previous.target_id, 'component_id': previous.component_id,
            'title': previous.title, 'source_url': previous.source_url, 'source_at_start': previous.source_at_start,
            'scope': scope, 'library_id': previous.library_id, 'collection_id': previous.collection_id,
            'status': 'queued'})
        if checked_previous(replacement).pk != previous.pk:
            raise VideoImportError('A different source owns the visual replacement.')
        from curriculum_api.tutor_video_layouts import confirm_replacement_share, inherit_reviewed_layout
        if confirm_wide_share:
            if not created or confirm_wide_share is not True:
                raise VideoImportError('A new source review requires a fresh replacement.')
            confirm_replacement_share(previous, replacement, task_definition)
        else:
            inherit_reviewed_layout(previous, replacement, task_definition)
        previous.scope = {**previous.scope, REPLACEMENT: str(replacement.pk)}
        previous.save(update_fields=['scope', 'updated_at'])
        return replacement
