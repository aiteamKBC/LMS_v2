"""Global, explicit teaching grants; no scheduled-tutor or module assignment."""
from collections import defaultdict


def teaching_addresses(staff, accounts, *, excluded_staff_ids=()):
    """Return addresses owned entirely by an active teaching identity.

    A generic staff/admin position is not a teaching identity. Disabled sign-in
    accounts and archived staff cannot seed a camera. Addresses stay in memory.
    """
    from login.identity import access_for_staff, parse_access_list
    owners, eligible, disabled = defaultdict(set), set(), set()
    primary = {}
    for account in accounts:
        if not account['is_active']:
            disabled.add(account['subject_id'])
    for person in staff:
        address = str(person.email or '').strip().casefold()
        primary[person.id] = address
        if address:
            owners[address].add(person.id)
        grants = {access_for_staff(person), *parse_access_list(person.access_extra)}
        status = str(person.status or '').strip().casefold()
        if (grants & {'tutor', 'coach'} and person.id not in excluded_staff_ids and status in ('', 'active', 'fulluser')
                and person.id not in disabled):
            eligible.add(person.id)
    for account in accounts:
        address = str(account['email'] or '').strip().casefold()
        if address:
            owners[address].add(account['subject_id'])

    def teaching_identity(ids):
        if not ids or not ids <= eligible:
            return False
        if len(ids) == 1:
            return True
        # A person can have separate Tutor and Coach rows for the same mailbox.
        # Only that exact common primary mailbox reconciles those rows. A login
        # alias crossing different primary identities remains ambiguous, and an
        # inactive, excluded or non-teaching owner rejects the entire address.
        addresses = {primary.get(identifier, '') for identifier in ids}
        return len(addresses) == 1 and '' not in addresses

    return {address for address, ids in owners.items() if teaching_identity(ids)}


def trusted_teaching_addresses():
    from django.db import DatabaseError
    from learner_api.models import StaffUser
    from login.models import LoginAccount
    from .recording_identities import policy, teaching_aliases
    try:
        staff = list(StaffUser.objects.using('enrolment').only(
            'id', 'email', 'access', 'access_extra', 'status'))
        accounts = list(LoginAccount.objects.using('enrolment').filter(subject_type='staff',
            subject_id__in=[person.id for person in staff]).values('subject_id', 'email', 'is_active'))
        value = policy()
        return teaching_addresses(staff, accounts + teaching_aliases(staff, value),
                                  excluded_staff_ids=set(value.get('excluded_staff_ids', []))), ''
    except (DatabaseError, ValueError, TypeError):
        return set(), 'teaching_identity_unavailable'
