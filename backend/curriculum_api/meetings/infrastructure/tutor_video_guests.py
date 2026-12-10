"""Operator-confirmed visiting teachers, bound to one reviewed original recording."""
from ...tutor_video_policy import ELIGIBLE_ROLES, binding, instant, name_key


def guest_approver_allowed(staff, accounts):
    from login.identity import access_for_staff, parse_access_list
    if staff is None or not str(staff.email or '').strip():
        return False
    grants = {access_for_staff(staff), *parse_access_list(staff.access_extra)}
    return (str(staff.status or '').strip().casefold() in ('', 'active', 'fulluser')
            and bool(grants & {'super-admin', 'curriculum'})
            and bool(accounts) and all(row['is_active'] is True for row in accounts))


def guest_approver(identifier):
    from learner_api.models import StaffUser
    from login.models import LoginAccount
    if type(identifier) is not int or identifier <= 0:
        return None, []
    staff = StaffUser.objects.using('enrolment').filter(pk=identifier).only(
        'id', 'email', 'access', 'access_extra', 'status').first()
    accounts = list(LoginAccount.objects.using('enrolment').filter(
        subject_type='staff', subject_id=identifier).values('is_active')) if staff else []
    return staff, accounts


def confirmed_guest_group(owner, people, staff, accounts, approval):
    """An explicit reviewed list, never a name-only or global teaching grant."""
    from .tutor_video_rebuild import processed_source
    if not isinstance(approval, dict) or staff is None:
        return set()
    receipt = (owner.scope or {}).get('tutor_video_receipt') or {}
    if (approval.get('version') != 2 or approval.get('revoked_at')
            or approval.get('source_reviewed') is not True or not processed_source(owner)
            or not guest_approver_allowed(staff, accounts)
            or type(approval.get('approved_by_staff_id')) is not int
            or approval.get('approved_by_staff_id') != staff.id
            or approval.get('approved_by_email') != str(staff.email or '').strip().casefold()
            or approval.get('binding') != binding(owner)
            or approval.get('source_sha256') != receipt.get('source_sha256')
            or approval.get('video_id') != owner.video_id
            or instant(approval.get('approved_at')) is None):
        return set()
    confirmed = approval.get('participants')
    if not isinstance(confirmed, list) or not 1 <= len(confirmed) <= 8:
        return set()
    if any(not isinstance(row, dict) for row in confirmed):
        return set()
    ids = [row.get('id') for row in confirmed]
    if (any(not isinstance(identifier, str) or not identifier or len(identifier) > 512 for identifier in ids)
            or len(set(ids)) != len(ids)):
        return set()
    expected = name_key(approval.get('participant_name'))
    if not expected or any(name_key(row.get('name')) != expected for row in confirmed):
        return set()
    matched = [person for person in people if name_key(person.get('name')) == expected]
    # A third same-name attendee must not inherit the confirmed teacher's speech.
    if len(matched) != len(ids) or {person.get('id') for person in matched} != set(ids):
        return set()
    for person in matched:
        saved = next(row for row in confirmed if row['id'] == person['id'])
        if (person.get('email') or person.get('service_account')
                or person.get('role') not in ELIGIBLE_ROLES or person.get('role') != saved.get('role')):
            return set()
    return set(ids)
