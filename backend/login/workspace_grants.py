"""Resolve Coach grants from their own table while retaining shared login."""


def with_coach_grants(queryset):
    """Project the Coach grant in the existing staff query, including lists."""
    from django.db.models import Exists, OuterRef
    from learner_api.models import PlacementCoach
    return queryset.annotate(_coach_access_enabled=Exists(PlacementCoach.objects.filter(
        staff_user_id=OuterRef('pk'), coach_access_enabled=True)))


def staff_accesses(subject):
    from .identity import accesses_for_staff
    from coach_api.identities import coach_for_staff

    grants = accesses_for_staff(subject)
    # Super Admin is the shared platform override, not a Coach profile grant.
    if 'super-admin' in grants:
        return grants
    grants = grants - {'coach'}
    enabled = getattr(subject, '_coach_access_enabled', None)
    if type(enabled) is not bool:
        enabled = coach_for_staff(subject.pk) is not None
    if enabled:
        grants = grants | {'coach'}
    return frozenset(grants)


def staff_actor(account):
    """Shared caller grants, with Coach display/ownership from its own table."""
    from types import SimpleNamespace
    from .permissions import _accesses_of
    from learner_api.models import StaffUser
    from coach_api.identities import coach_for_staff

    if account.subject_type != 'staff':
        return None
    grants = _accesses_of(account)
    if not grants:
        return None
    if 'coach' in grants:
        row = coach_for_staff(account.subject_id)
    else:
        # Admin/Curriculum actors keep their shared identity. They are not
        # presented as the coach whose workspace they are inspecting.
        row = StaffUser.objects.filter(pk=account.subject_id).only('id', 'email', 'username').first()
    if row is None:
        return None
    primary = 'super-admin' if 'super-admin' in grants else 'coach' if 'coach' in grants else sorted(grants)[0]
    return SimpleNamespace(id=row.id, pk=row.id, username=row.username, email=row.email,
                           access=primary, access_extra=','.join(sorted(grants-{primary})))
