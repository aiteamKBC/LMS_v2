"""Queue one reviewed visual replacement on the existing recording worker."""
import json
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = 'Retain the current tutor player while a verified full-speaker replacement is prepared.'

    def add_arguments(self, parser):
        parser.add_argument('--import-id', required=True)
        parser.add_argument('--expected-video-id', required=True)
        parser.add_argument('--source-sha256', required=True)
        parser.add_argument('--task-definition', required=True)
        parser.add_argument('--confirm-wide-share', action='store_true',
            help='Confirm a newly reviewed wide presentation on this exact replacement only.')

    def handle(self, *args, **options):
        from curriculum_api.models import CurriculumVideoImport
        from curriculum_api.meetings.infrastructure.tutor_video_rebuild import queue_visual_upgrade
        from curriculum_api.bunny_stream import VideoImportError
        try:
            asset = CurriculumVideoImport.objects.get(pk=options['import_id'], target_kind='live_session')
            replacement = queue_visual_upgrade(asset, expected_video_id=options['expected_video_id'],
                source_sha256=options['source_sha256'], task_definition=options['task_definition'],
                confirm_wide_share=options['confirm_wide_share'])
        except (CurriculumVideoImport.DoesNotExist, ValueError, TypeError, ValidationError, VideoImportError):
            raise CommandError('The selected completed tutor recording or visual upgrade needs review.') from None
        self.stdout.write(json.dumps({'previous_import_id': str(asset.pk), 'replacement_import_id': str(replacement.pk),
            'library_id': replacement.library_id, 'collection_id': replacement.collection_id,
            'queued_only': True, 'current_player_retained': True, 'microsoft_writes': 0, 'video_deletions': 0}))
