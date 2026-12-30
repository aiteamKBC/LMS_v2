"""Owner-operated recording identity configuration; no login or meeting writes."""
import hashlib
import json
import uuid
from urllib.parse import quote

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from curriculum_api.models import CurriculumVideoImport
from curriculum_api.recording_identities import POLICY_ID, POLICY_KIND, normal, validate_policy


class Command(BaseCommand):
    help = 'Exclude explicit test staff or bind a verified Microsoft mailbox for recording reads only.'

    def add_arguments(self, parser):
        parser.add_argument('--exclude-staff-id', action='append', type=int, default=[])
        parser.add_argument('--include-staff-id', action='append', type=int, default=[])
        parser.add_argument('--staff-id', type=int)
        parser.add_argument('--microsoft-user-id')
        parser.add_argument('--verified-email')
        parser.add_argument('--attendance-email', action='append', default=[],
                            help='Explicitly selected teaching address in this member\'s Microsoft otherMails; never a login alias.')

    def handle(self, *args, **options):
        from learner_api.models import StaffUser
        exclusions = options['exclude_staff_id']
        inclusions = options['include_staff_id']
        binding = (any(options.get(k) is not None for k in ('staff_id', 'microsoft_user_id', 'verified_email'))
                   or bool(options['attendance_email']))
        if not exclusions and not inclusions and not binding:
            raise CommandError('Supply a staff exclusion, inclusion, or explicit verified mailbox binding.')
        if any(identifier <= 0 for identifier in exclusions + inclusions):
            raise CommandError('Staff identifiers must be positive.')
        requested = set(exclusions + inclusions)
        if set(StaffUser.objects.using('enrolment').filter(pk__in=requested).values_list('id', flat=True)) != requested:
            raise CommandError('Every excluded/included staff identity must already exist.')
        identity = None
        if binding:
            if not all(options.get(k) for k in ('staff_id', 'microsoft_user_id', 'verified_email')):
                raise CommandError('The staff ID, Microsoft object ID and verified email are required together.')
            try:
                user_id = str(uuid.UUID(options['microsoft_user_id']))
            except (ValueError, TypeError):
                raise CommandError('A Microsoft object ID is required.') from None
            staff = StaffUser.objects.using('enrolment').filter(pk=options['staff_id']).first()
            from login.identity import accesses_for_staff
            from login.models import LoginAccount
            if (staff is None or not normal(staff.email) or not (accesses_for_staff(staff) & {'tutor', 'coach'})
                    or normal(staff.status) not in ('', 'active', 'fulluser')
                    or LoginAccount.objects.using('enrolment').filter(subject_type='staff', subject_id=staff.id, is_active=False).exists()):
                raise CommandError('The staff identity must have active Tutor/Coach access.')
            from coach_api.shared.infrastructure.graph_client import get_graph_settings, microsoft_graph_request
            tenant_id = get_graph_settings().get('tenant_id')
            try:
                tenant_id = str(uuid.UUID(tenant_id))
            except (ValueError, TypeError, AttributeError):
                raise CommandError('The Microsoft tenant identity is not configured.') from None
            user = microsoft_graph_request('GET', f'users/{quote(user_id, safe="")}?$select=id,mail,userPrincipalName,otherMails,accountEnabled,userType')
            address = normal(options['verified_email'])
            addresses = {normal(user.get('mail')), normal(user.get('userPrincipalName'))} - {''}
            if (user.get('id') != user_id or user.get('accountEnabled') is not True
                    or user.get('userType') != 'Member' or address not in addresses):
                raise CommandError('Microsoft did not confirm the selected enabled member and email.')
            # otherMails is directory data, not proof of mailbox ownership. Only
            # an operator-selected address is enabled, after the primary member
            # and explicit LMS teaching grant have both passed verification.
            extra = sorted({normal(item) for item in options['attendance_email']} - {address})
            other_mails = {normal(item) for item in user.get('otherMails', [])}
            if any(item not in other_mails for item in extra):
                raise CommandError('Microsoft did not confirm the selected attendance address on this member.')
            for selected in [address, *extra]:
                if StaffUser.objects.using('enrolment').filter(email__iexact=selected).exclude(pk=staff.id).exists():
                    raise CommandError('The selected Microsoft email already belongs to another LMS staff identity.')
                if LoginAccount.objects.using('enrolment').filter(email__iexact=selected).exclude(
                        subject_type='staff', subject_id=staff.id).exists():
                    raise CommandError('The selected Microsoft email already belongs to another LMS login identity.')
            microsoft_graph_request('GET', f'users/{quote(user_id, safe="")}/calendar?$select=id')
            identity = {'staff_id': staff.id, 'staff_email': normal(staff.email), 'email': address,
                        'user_id': user_id, 'tenant_id': tenant_id, 'verified_at': timezone.now().isoformat()}
            if extra:
                identity.update(attendance_emails=extra,
                                attendance_verification='operator_selected_microsoft_other_mails')
        with transaction.atomic():
            row = CurriculumVideoImport.objects.select_for_update().filter(pk=POLICY_ID).first()
            if row is not None and (row.target_kind != POLICY_KIND or row.status != 'reserved'):
                raise CommandError('The saved recording identity configuration needs review.')
            value = dict(validate_policy(row.scope if row else {}))
            value['version'] = 1
            value['excluded_staff_ids'] = sorted((set(value.get('excluded_staff_ids', [])) | set(exclusions)) - set(inclusions))
            if identity:
                if identity['staff_id'] in value['excluded_staff_ids']:
                    raise CommandError('An excluded test identity cannot be enabled as a recording mailbox.')
                value['microsoft_identities'] = [item for item in value.get('microsoft_identities', [])
                                                if item['staff_id'] != identity['staff_id']] + [identity]
                if 'pending_microsoft_identities' in value:
                    value['pending_microsoft_identities'] = [item for item in value['pending_microsoft_identities']
                                                            if item.get('staff_id') != identity['staff_id']]
            validate_policy(value)
            row, _ = CurriculumVideoImport.objects.update_or_create(pk=POLICY_ID, defaults={
                'target_kind': POLICY_KIND, 'target_id': '', 'component_id': '', 'library_id': '',
                'fingerprint': hashlib.sha256(b'lms:recording-identity-policy:v1').hexdigest(),
                'title': 'Verified recording identities', 'status': 'reserved', 'scope': value})
            if row.scope != value:
                raise CommandError('The recording identity configuration could not be verified.')
        self.stdout.write(json.dumps({'excluded_staff_ids': value['excluded_staff_ids'],
                                     'bound_staff_ids': [item['staff_id'] for item in value.get('microsoft_identities', [])],
                                     'login_changes': 0, 'microsoft_writes': 0}))
