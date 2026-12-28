"""Mark one manually confirmed announcement for the normal exclusion publisher."""
import hashlib
import re

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from curriculum_api.models import CurriculumVideoImport
from curriculum_api.tutor_video_evidence import (
    PART_KIND, current_recording, prelecture_review_id, reviewed_part_exclusion,
)
from curriculum_api.tutor_video_policy import binding, instant


class Command(BaseCommand):
    help = 'Retain one reviewed cancellation announcement without changing the meeting or attendance.'

    def add_arguments(self, parser):
        parser.add_argument('--import-id', required=True)
        parser.add_argument('--occurrence-id', required=True)
        parser.add_argument('--source-sha256', required=True)
        parser.add_argument('--source-reviewed', action='store_true')
        parser.add_argument('--cancellation-confirmed', action='store_true')
        parser.add_argument('--no-teaching-confirmed', action='store_true')

    @transaction.atomic
    def handle(self, *args, **options):
        if (not all(options[key] for key in ('source_reviewed', 'cancellation_confirmed', 'no_teaching_confirmed'))
                or not re.fullmatch('[a-f0-9]{64}', options['source_sha256'])):
            raise CommandError('Review this exact source and confirm cancellation with no teaching first.')
        locked = CurriculumVideoImport.objects.select_for_update()
        job = locked.get(target_kind='tutor_video_job', target_id=options['import_id'])
        asset = locked.get(pk=options['import_id'], target_kind='live_session')
        now = timezone.now()
        expected = binding(asset)
        if (not options['occurrence_id'] or asset.scope.get('occurrence_id') != options['occurrence_id']
                or asset.video_id or not asset.source_at_start or asset.source_url != asset.source_at_start
                or asset.scope.get('tutor_video_binding') != expected or job.scope.get('binding') != expected
                or job.component_id != asset.component_id or job.status != 'reserved'
                or job.scope.get('state') != 'review_required'
                or job.scope.get('reason') != 'shared_content_not_confirmed'
                or any(item.lease_until and item.lease_until > now for item in (asset, job))):
            raise CommandError('The held source, occurrence or review changed. No notice was classified.')
        value = {'version': 1, 'binding': expected, 'source_sha256': options['source_sha256'],
                 'reason': 'cancellation_notice', 'occurrence_id': options['occurrence_id'],
                 'source_reviewed': True, 'cancellation_confirmed': True, 'no_teaching_confirmed': True}
        identifier = prelecture_review_id(asset)
        if locked.filter(pk=identifier).exists():
            previous = reviewed_part_exclusion(asset)
            if previous and all(previous.get(key) == v for key, v in value.items()):
                self.stdout.write('This notice was already reviewed.')
                return
            raise CommandError('Another review already owns this source.')
        if asset.status not in ('failed', 'queued'):
            raise CommandError('Only an unprocessed held recording can be reviewed.')
        row = current_recording(asset)
        start, end = instant(row.get('created_datetime')), instant(row.get('end_datetime'))
        if not start or not end or end <= start:
            raise CommandError('The recording needs valid start and end times.')
        CurriculumVideoImport.objects.create(
            pk=identifier, target_kind=PART_KIND, target_id=str(asset.pk), component_id=asset.component_id,
            status='reserved', fingerprint=hashlib.sha256(str(identifier).encode()).hexdigest(),
            scope={**value, 'approved_at': now.isoformat()})
        if not reviewed_part_exclusion(asset):
            raise CommandError('The notice review did not validate.')
        retry = dict(asset.scope.get('recording_retry') or {})
        asset.scope = {**asset.scope, 'recording_retry': {**retry, 'next_at': now.isoformat()}}
        asset.save(update_fields=['scope', 'updated_at'])
        self.stdout.write('Notice queued for review publication. The original recording is retained.')
