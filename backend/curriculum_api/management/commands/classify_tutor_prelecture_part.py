"""Queue a source review; only the normal worker publishes the exclusion."""
import hashlib
import re
from datetime import timedelta
from urllib.parse import urlsplit

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from curriculum_api.models import CurriculumVideoImport
from curriculum_api.tutor_video_evidence import (PART_KIND, current_recording, evidence,
    prelecture_exclusion, prelecture_review_id)
from curriculum_api.tutor_video_policy import binding, instant, lecturer_plan, speaker_evidence
from curriculum_api.meetings.infrastructure.tutor_video_rebuild import processed_source


class Command(BaseCommand):
    help = 'Review a short opening, retain its original and wake only its normal worker.'

    def add_arguments(self, parser):
        parser.add_argument('--import-id', required=True)
        parser.add_argument('--source-sha256', required=True)
        parser.add_argument('--following-import-id', required=True)
        parser.add_argument('--expected-following-video-id', required=True)
        parser.add_argument('--source-reviewed', action='store_true')
        parser.add_argument('--approved-opening-ms', type=int,
                            help='Explicit owner exception for this reviewed source at its exact duration only.')

    def handle(self, *args, **options):
        if not options['source_reviewed'] or not re.fullmatch('[a-f0-9]{64}', options['source_sha256']):
            raise CommandError('Review the actual source and provide its exact SHA256 first.')
        asset = CurriculumVideoImport.objects.get(pk=options['import_id'], target_kind='live_session')
        following = CurriculumVideoImport.objects.get(pk=options['following_import_id'], target_kind='live_session')
        previous = prelecture_exclusion(asset)
        if previous:
            if (previous['source_sha256'] != options['source_sha256']
                    or previous['following_import_id'] != str(following.pk)
                    or previous['following_video_id'] != options['expected_following_video_id']):
                raise CommandError('A different review already owns this source; preserve it.')
            self.stdout.write('The same source review is already recorded; no change was made.')
            return
        if (not processed_source(following) or following.video_id != options['expected_following_video_id']
                or asset.target_id != following.target_id or any(asset.scope.get(key) != following.scope.get(key)
                    for key in ('occurrence_id','module_id','programme_id','cohort_id','group_id'))):
            raise CommandError('The following verified lesson must belong to this exact occurrence.')
        base = lambda source: urlsplit(source).path.rsplit('/recordings/', 1)[0]
        if base(asset.source_at_start) != base(following.source_at_start):
            raise CommandError('The parts belong to different Microsoft meetings.')
        part_row, lesson_row = current_recording(asset), current_recording(following)
        begin, end = instant(part_row['created_datetime']), instant(part_row['end_datetime'])
        lesson_begin = instant(lesson_row['created_datetime'])
        if not begin or not end or not lesson_begin or end <= begin:
            raise CommandError('The opening needs valid start and end times.')
        approved = options['approved_opening_ms']
        if approved is not None:
            if approved <= 600000 or end-begin != timedelta(milliseconds=approved):
                raise CommandError('The approved duration must match this extended opening exactly.')
        elif end-begin > timedelta(minutes=10):
            raise CommandError('An opening over ten minutes requires explicit source-specific approval.')
        if not end <= lesson_begin <= end + timedelta(minutes=30):
            raise CommandError('The verified lesson must follow the reviewed opening without overlap.')
        part_data, lesson_data = evidence(asset, part_row), evidence(following, lesson_row)
        if not part_data['staff_verified'] or not lesson_data['staff_verified'] or part_data['reason'] or lesson_data['reason']:
            raise CommandError('The evidence is incomplete; retain review instead of excluding it.')
        scores, reason = speaker_evidence(part_data['people'], part_data['cues'], 0, (end-begin).total_seconds())
        if reason not in ('', 'teaching_identity_unverified') or any(row['eligible'] and row['speech_seconds'] > 0 for row in scores):
            raise CommandError('A verified teacher speaks in this part; retain it for rendering.')
        duration = (instant(lesson_row['end_datetime'])-lesson_begin).total_seconds()
        if not lecturer_plan(lesson_data['people'], lesson_data['cues'], duration).get('primary_id'):
            raise CommandError('The following part has no verified teaching speaker.')
        with transaction.atomic():
            job = CurriculumVideoImport.objects.select_for_update().get(target_kind='tutor_video_job', target_id=str(asset.pk))
            locked = CurriculumVideoImport.objects.select_for_update().get(pk=asset.pk)
            if (binding(locked) != binding(asset) or locked.video_id or locked.status not in ('failed', 'queued')
                    or job.scope.get('binding') != binding(locked)
                    or job.scope.get('state') != 'review_required' or job.scope.get('reason') != 'shared_content_not_confirmed'
                    or (locked.lease_until and locked.lease_until > timezone.now())
                    or (job.lease_until and job.lease_until > timezone.now())):
                raise CommandError('The held opening changed; no classification was written.')
            identifier = prelecture_review_id(locked)
            value = {'version':1,'binding':binding(locked),'source_sha256':options['source_sha256'],
                'reason':'before_verified_teaching','source_reviewed':True,'approved_at':timezone.now().isoformat(),
                'following_import_id':str(following.pk),'following_video_id':following.video_id,
                'following_binding':binding(following)}
            if approved is not None:
                value['approved_opening_ms'] = approved
            journal, created = CurriculumVideoImport.objects.get_or_create(pk=identifier, defaults={
                'target_kind':PART_KIND,'target_id':str(locked.pk),'component_id':locked.component_id,
                'status':'reserved','fingerprint':hashlib.sha256(str(identifier).encode()).hexdigest(),'scope':value})
            if not created and any(journal.scope.get(key) != value[key] for key in value if key != 'approved_at'):
                raise CommandError('A different review already owns this source; preserve it.')
            if not prelecture_exclusion(locked):
                raise CommandError('The reviewed source binding did not validate.')
            retry = dict(locked.scope.get('recording_retry') or {})
            retry['next_at'] = timezone.now().isoformat()
            locked.scope = {**locked.scope,'recording_retry':retry}
            locked.save(update_fields=['scope','updated_at'])
        self.stdout.write('Opening review queued. The normal worker owns publication; no media was uploaded.')
