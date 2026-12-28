"""Approve a single reviewed layout. The worker alone renders and publishes it."""
import hashlib
import re

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone


class Command(BaseCommand):
    def add_arguments(self, parser):
        parser.add_argument('--import-id', required=True)
        parser.add_argument('--source-sha256', required=True)
        parser.add_argument('--task-definition', required=True)
        layout = parser.add_mutually_exclusive_group(required=True)
        layout.add_argument('--confirm-wide-share', action='store_true')
        layout.add_argument('--confirm-dark-slides', action='store_true')

    def handle(self, **options):
        from curriculum_api.models import CurriculumVideoImport
        from curriculum_api.tutor_video_evidence import current_recording
        from curriculum_api.tutor_video_jobs import POLICY_ID, POLICY_KIND, JOB_KIND, configuration
        from curriculum_api.tutor_video_layouts import DARK_SLIDES, WIDE_SHARE, KIND, approval_id
        from curriculum_api.tutor_video_policy import binding
        digest = options['source_sha256']
        if bool(options.get('confirm_wide_share')) == bool(options.get('confirm_dark_slides')) or not re.fullmatch('[a-f0-9]{64}', digest):
            raise CommandError('Review one presentation layout and provide its exact source SHA-256.')
        profile = DARK_SLIDES if options.get('confirm_dark_slides') else WIDE_SHARE
        config = configuration() or {}
        if config.get('enabled') is not True or config.get('task_definition') != options['task_definition']:
            raise CommandError('The reviewed fixed processor must be active first.')
        with transaction.atomic():
            policy = CurriculumVideoImport.objects.select_for_update().get(pk=POLICY_ID, target_kind=POLICY_KIND)
            if policy.scope != config:
                raise CommandError('The active processor changed; retry the approval.')
            asset = CurriculumVideoImport.objects.select_for_update().get(pk=options['import_id'], target_kind='live_session')
            current_recording(asset)
            held = CurriculumVideoImport.objects.filter(target_kind=JOB_KIND, target_id=str(asset.pk),
                scope__binding=binding(asset), scope__state='review_required',
                scope__reason='shared_content_not_confirmed').exists()
            if not held:
                raise CommandError('No matching held layout review exists for this recording.')
            value = {'version': 1, 'profile': profile, 'binding': binding(asset),
                'source_sha256': digest, 'task_definition': options['task_definition'],
                'approved_at': timezone.now().isoformat()}
            identifier = approval_id(asset)
            previous = CurriculumVideoImport.objects.filter(pk=identifier).first()
            if previous and previous.scope.get('profile') != profile:
                raise CommandError('An existing source review covers a different layout.')
            if previous and {k:v for k,v in previous.scope.items() if k!='approved_at'} == {k:v for k,v in value.items() if k!='approved_at'}:
                value = previous.scope
            CurriculumVideoImport.objects.update_or_create(pk=identifier, defaults={
                'target_kind': KIND, 'target_id': str(asset.pk), 'component_id': asset.component_id,
                'fingerprint': hashlib.sha256(('lms:tutor-wide-share:v1:'+str(asset.pk)).encode()).hexdigest(),
                'title': 'Reviewed source-bound presentation', 'status': 'reserved', 'scope': value})
        self.stdout.write('Presentation approval saved. Normal worker privacy, camera and publication checks still apply.')
