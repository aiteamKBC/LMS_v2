"""Confirm an unregistered visiting teacher after an authorized source review."""
import hashlib
import json
import uuid

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from curriculum_api.models import CurriculumVideoImport
from curriculum_api.tutor_video_evidence import APPROVAL_KIND, guest_approval_id
from curriculum_api.meetings.infrastructure.tutor_video_guests import confirmed_guest_group
from curriculum_api.tutor_video_policy import binding, name_key
from curriculum_api.meetings.infrastructure.tutor_video_rebuild import processed_source


class Command(BaseCommand):
    help = 'Confirm a reviewed visiting teacher for one recording, without granting LMS access or publishing media.'

    def add_arguments(self, parser):
        parser.add_argument('--import-id', required=True)
        parser.add_argument('--expected-video-id', required=True)
        parser.add_argument('--source-sha256', required=True)
        parser.add_argument('--approved-by-staff-id', type=int, required=True)
        parser.add_argument('--participant-id', action='extend', nargs='+', required=True)
        parser.add_argument('--participant-name', required=True)
        parser.add_argument('--source-reviewed', action='store_true', required=True)

    def handle(self, *args, **options):
        from curriculum_api.meetings.infrastructure.live_recording_migration import REPLACEMENT
        from curriculum_api.tutor_video_evidence import current_recording, evidence
        from curriculum_api.meetings.infrastructure.tutor_video_guests import guest_approver
        try:
            uuid.UUID(options['import_id'])
            ids = options['participant_id']
            if (not isinstance(ids, list) or not ids or not options['source_reviewed']
                    or not name_key(options['participant_name'])):
                raise ValueError()
            asset = CurriculumVideoImport.objects.get(pk=options['import_id'], target_kind='live_session')
            if (not processed_source(asset) or asset.video_id != options['expected_video_id']
                    or asset.scope['tutor_video_receipt']['source_sha256'] != options['source_sha256']):
                raise ValueError()
            people = evidence(asset, current_recording(asset))['people']
            selected = sorted((person for person in people if person['id'] in ids), key=lambda row: row['id'])
            staff, accounts = guest_approver(options['approved_by_staff_id'])
            if staff is None:
                raise ValueError()
            approval = {
                'version': 2, 'binding': binding(asset), 'source_sha256': options['source_sha256'],
                'video_id': asset.video_id, 'participant_name': options['participant_name'],
                'participants': [{key: person[key] for key in ('id', 'name', 'role')} for person in selected],
                'approved_by_staff_id': staff.id, 'approved_by_email': str(staff.email or '').strip().casefold(),
                'source_reviewed': True, 'approved_at': timezone.now().isoformat(),
            }
            if len(set(ids)) != len(ids) or set(ids) != {person['id'] for person in selected}:
                raise ValueError()
            with transaction.atomic():
                locked = CurriculumVideoImport.objects.select_for_update().get(pk=asset.pk)
                if (binding(locked) != binding(asset) or locked.video_id != asset.video_id
                        or (locked.scope.get('tutor_video_receipt') or {}).get('source_sha256') != options['source_sha256']):
                    raise ValueError()
                identifier = guest_approval_id(locked)
                journal = CurriculumVideoImport.objects.filter(pk=identifier).first()
                unchanged = journal is not None
                if journal is None and locked.scope.get(REPLACEMENT):
                    raise ValueError()
                if journal is not None:
                    if (journal.target_kind != APPROVAL_KIND or journal.status != 'reserved'
                            or journal.target_id != str(locked.pk) or journal.component_id != locked.component_id
                            or not isinstance(journal.scope, dict)
                            or {k: v for k, v in journal.scope.items() if k != 'approved_at'}
                               != {k: v for k, v in approval.items() if k != 'approved_at'}):
                        raise ValueError()
                    approval = journal.scope
                staff, accounts = guest_approver(options['approved_by_staff_id'])
                if confirmed_guest_group(locked, people, staff, accounts, approval) != set(ids):
                    raise ValueError()
                if journal is None:
                    CurriculumVideoImport.objects.create(id=identifier, target_kind=APPROVAL_KIND,
                        target_id=str(locked.pk), component_id=locked.component_id, status='reserved',
                        fingerprint=hashlib.sha256(str(identifier).encode()).hexdigest(),
                        title='Reviewed visiting teacher confirmation', scope=approval)
        except (ValueError, TypeError, CurriculumVideoImport.DoesNotExist):
            raise CommandError('The reviewed recording, authorized approver or exact guest identities no longer match.') from None
        self.stdout.write(json.dumps({'approved': True, 'recording_scoped': True, 'unchanged': unchanged,
                                      'queued': False, 'media_operations': 0, 'login_changes': 0}))
