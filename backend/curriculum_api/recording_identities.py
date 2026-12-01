"""Explicit Microsoft aliases for recording reads; never change LMS login identity."""
import json
import os
import re
import uuid

POLICY_ID = uuid.uuid5(uuid.NAMESPACE_URL, 'lms:recording-identity-policy:v1')
POLICY_KIND = 'recording_config'
ADDRESS = re.compile(r'[^@\s/]+@[^@\s/]+')


def normal(value):
    return str(value or '').strip().casefold()


def validate_policy(value):
    if not isinstance(value, dict) or value.get('version', 1) != 1:
        raise ValueError('The recording identity policy needs review.')
    excluded = value.get('excluded_staff_ids', [])
    identities = value.get('microsoft_identities', [])
    if (not isinstance(excluded, list) or any(type(item) is not int or item <= 0 for item in excluded)
            or not isinstance(identities, list)):
        raise ValueError('The recording identity policy needs review.')
    seen, users, addresses = set(), set(), set()
    for item in identities:
        if (not isinstance(item, dict) or type(item.get('staff_id')) is not int or item['staff_id'] <= 0
                or not ADDRESS.fullmatch(normal(item.get('staff_email')))
                or not ADDRESS.fullmatch(normal(item.get('email')))
                or item['staff_id'] in seen):
            raise ValueError('A verified recording identity needs review.')
        try:
            uuid.UUID(item.get('user_id', ''))
            uuid.UUID(item.get('tenant_id', ''))
        except (TypeError, AttributeError, ValueError):
            raise ValueError('A verified recording identity needs review.') from None
        user = str(uuid.UUID(item['user_id']))
        extra = item.get('attendance_emails', [])
        if (not isinstance(extra, list) or any(not isinstance(address, str)
                or not ADDRESS.fullmatch(normal(address)) for address in extra)):
            raise ValueError('A recording attendance alias needs review.')
        selected = [normal(item['email']), *(normal(address) for address in extra)]
        if user in users or len(set(selected)) != len(selected) or addresses.intersection(selected):
            raise ValueError('A Microsoft recording identity cannot belong to two staff records.')
        seen.add(item['staff_id'])
        users.add(user)
        addresses.update(selected)
    return value


def policy():
    # An explicit override also lets isolated tests exercise consumers without
    # touching their source database. Production normally reads the durable row.
    override = os.environ.get('RECORDING_IDENTITY_POLICY')
    if override is not None:
        return validate_policy(json.loads(override))
    from django.conf import settings
    if not settings.configured and not os.environ.get('DJANGO_SETTINGS_MODULE'):
        return validate_policy({})  # Pure calendar readers can run without a Django application.
    configured = getattr(settings, 'RECORDING_IDENTITY_POLICY', None)
    if configured is not None:
        return validate_policy(configured)
    from .models import CurriculumVideoImport
    row = CurriculumVideoImport.objects.filter(pk=POLICY_ID).first()
    if row is None:
        return validate_policy({})
    if row.target_kind != POLICY_KIND or row.status != 'reserved':
        raise ValueError('The saved recording identity policy needs review.')
    return validate_policy(row.scope)


def microsoft_user(owner):
    """Resolve only an administrator-verified alias of this exact staff record."""
    owner = normal(owner)
    matches = [item for item in policy().get('microsoft_identities', [])
               if normal(item['staff_email']) == owner]
    if not matches:
        return owner
    if len(matches) != 1:
        raise ValueError('The recording mailbox identity is ambiguous.')
    item = matches[0]
    tenant = normal(os.environ.get('MICROSOFT_GRAPH_TENANT_ID')
                    or os.environ.get('MICROSOFT_TENANT_ID') or os.environ.get('TENANTID'))
    if normal(item['tenant_id']) != tenant:
        raise ValueError('The recording mailbox belongs to another Microsoft tenant.')
    from learner_api.models import StaffUser
    staff = StaffUser.objects.using('enrolment').filter(pk=item['staff_id']).only('email').first()
    if staff is None or normal(staff.email) != owner:
        raise ValueError('The verified recording mailbox owner changed.')
    return str(uuid.UUID(item['user_id']))


def teaching_aliases(staff, value):
    people = {person.id: person for person in staff}
    tenant = normal(os.environ.get('MICROSOFT_GRAPH_TENANT_ID')
                    or os.environ.get('MICROSOFT_TENANT_ID') or os.environ.get('TENANTID'))
    return [{'subject_id': item['staff_id'], 'email': normal(address), 'is_active': True}
            for item in value.get('microsoft_identities', [])
            if item['staff_id'] in people and normal(item['staff_email']) == normal(people[item['staff_id']].email)
            and normal(item['tenant_id']) == tenant
            for address in [item['email'], *item.get('attendance_emails', [])]]
