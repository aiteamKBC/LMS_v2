"""Explicit recording-owner confirmation; never a general guest-name grant."""
import json
import hashlib
import uuid

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from curriculum_api.models import CurriculumVideoImport
from curriculum_api.tutor_video_evidence import APPROVAL_KIND, confirmed_guest_ids, guest_approval_id
from curriculum_api.tutor_video_policy import binding, name_key
from curriculum_api.meetings.infrastructure.tutor_video_rebuild import processed_source


class Command(BaseCommand):
    help = 'Bind an owner-confirmed teaching guest to one completed recording; does not queue or publish video.'

    def add_arguments(self, parser):
        parser.add_argument('--import-id', required=True)
        parser.add_argument('--expected-video-id', required=True)
        parser.add_argument('--source-sha256', required=True)
        parser.add_argument('--staff-id', required=True, type=int)
        parser.add_argument('--participant-id', required=True)
        parser.add_argument('--participant-name', required=True)

    def handle(self, *args, **options):
        from learner_api.models import StaffUser
        from curriculum_api.tutor_video_evidence import current_recording, evidence
        from curriculum_api.tutor_video_staff import trusted_teaching_addresses
        from curriculum_api.meetings.infrastructure.live_recording_migration import REPLACEMENT
        try:
            uuid.UUID(options['import_id'])
            uuid.UUID(options['participant_id'])
            if options['staff_id'] <= 0 or not name_key(options['participant_name']):
                raise ValueError()
            asset = CurriculumVideoImport.objects.get(pk=options['import_id'], target_kind='live_session')
            if (not processed_source(asset) or asset.video_id != options['expected_video_id']
                    or asset.scope['tutor_video_receipt']['source_sha256'] != options['source_sha256']):
                raise ValueError()
            recording = current_recording(asset)
            people = evidence(asset, recording)['people']
            matches = [person for person in people if person['id'] == options['participant_id']
                       and name_key(person['name']) == name_key(options['participant_name'])]
            if len(matches) != 1 or matches[0].get('email') or matches[0].get('service_account'):
                raise ValueError()
            staff = StaffUser.objects.using('enrolment').filter(pk=options['staff_id']).only('id', 'email').first()
            addresses, reason = trusted_teaching_addresses()
            if reason or staff is None:
                raise ValueError()
            approval = {'version': 1, 'binding': binding(asset), 'source_sha256': options['source_sha256'],
                        'video_id': asset.video_id, 'participant_id': matches[0]['id'],
                        'participant_name': matches[0]['name'], 'role': matches[0]['role'],
                        'staff_id': staff.id, 'staff_email': str(staff.email or '').strip().casefold(),
                        'approved_at': timezone.now().isoformat()}
            with transaction.atomic():
                locked = CurriculumVideoImport.objects.select_for_update().get(pk=asset.pk)
                if (binding(locked) != binding(asset) or locked.video_id != asset.video_id
                        or (locked.scope.get('tutor_video_receipt') or {}).get('source_sha256') != options['source_sha256']):
                    raise ValueError()
                identifier = guest_approval_id(locked)
                journal = CurriculumVideoImport.objects.filter(pk=identifier).first()
                unchanged = journal is not None
                if journal is None and locked.scope.get(REPLACEMENT):
                    raise ValueError()  # A fresh confirmation must target the current render head.
                if journal is not None:
                    if (journal.target_kind != APPROVAL_KIND or journal.status != 'reserved'
                            or journal.target_id != str(locked.pk) or journal.component_id != locked.component_id
                            or not isinstance(journal.scope, dict)
                            or {k:v for k,v in journal.scope.items() if k != 'approved_at'}
                               != {k:v for k,v in approval.items() if k != 'approved_at'}):
                        raise ValueError()
                    approval = journal.scope  # Exact replay retains the first timestamp and audit record.
                if confirmed_guest_ids(locked, people, staff, addresses, approval) != {matches[0]['id']}:
                    raise ValueError()
                if journal is None:
                    CurriculumVideoImport.objects.create(id=identifier, target_kind=APPROVAL_KIND,
                        target_id=str(locked.pk), component_id=locked.component_id, status='reserved',
                        fingerprint=hashlib.sha256(str(identifier).encode()).hexdigest(),
                        title='Recording-scoped teaching guest confirmation', scope=approval)
        except (ValueError, TypeError, CurriculumVideoImport.DoesNotExist):
            raise CommandError('The recording, active teaching identity or confirmed guest no longer matches.') from None
        self.stdout.write(json.dumps({'approved': True, 'recording_scoped': True,
                                      'unchanged': unchanged, 'queued': False, 'media_operations': 0, 'login_changes': 0}))
