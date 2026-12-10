"""Inspect the private smoke receipt without projecting an LMS player."""
import json

from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = 'Show safe job metrics; optionally verify the isolated TEST player.'

    def add_arguments(self, parser):
        parser.add_argument('--job-id', required=True)
        parser.add_argument('--verify-smoke', action='store_true')

    def handle(self, *args, **options):
        from curriculum_api.models import CurriculumVideoImport
        from curriculum_api.tutor_video_jobs import JOB_KIND, JOURNAL_STATUS, media_for
        from curriculum_api.tutor_video_pipeline import _verified_remote
        from curriculum_api.bunny_stream import BunnyStream
        from curriculum_api.meetings.infrastructure.live_recording_migration import verify_live_playback
        job = CurriculumVideoImport.objects.get(pk=options['job_id'], target_kind=JOB_KIND)
        receipt = job.scope.get('receipt', {})
        result = {'job_id': str(job.pk), 'state': job.scope.get('state'), 'reason': job.scope.get('reason', ''),
                  'receipt': receipt}
        if options['verify_smoke']:
            asset = CurriculumVideoImport.objects.get(pk=job.target_id, target_kind='tutor_smoke', status=JOURNAL_STATUS)
            if asset.scope.get('tutor_video_smoke') is not True or job.scope.get('state') != 'uploaded':
                raise CommandError('The isolated TEST job is not uploaded.')
            client = BunnyStream(asset.library_id)
            media = media_for(asset)
            asset.video_id = media.video_id
            if not _verified_remote(asset, client, receipt):
                raise CommandError('The TEST receipt is not verified at Bunny.')
            video = client.video(asset.video_id)
            if video.get('status') != 4:
                raise CommandError('The TEST video is still encoding.')
            asset.status = 'ready'  # In memory only. The TEST journal stays reserved.
            verify_live_playback(asset, client)
            if CurriculumVideoImport.objects.get(pk=asset.pk).status != JOURNAL_STATUS:
                raise CommandError('The TEST publication boundary changed.')
            result['protected_playback_verified'] = True
        self.stdout.write(json.dumps(result, sort_keys=True))
