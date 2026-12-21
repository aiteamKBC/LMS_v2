"""The coach directory the recordings and monthly reports list."""


def _normal(value):
    return str(value or '').strip().casefold()


def coaches(*, active_only=False):
    """Coach directory rows, minus excluded staff; active_only also drops disabled logins."""
    from coach_api.identities import coach_identities
    from curriculum_api.recording_identities import policy

    excluded = set(policy().get('excluded_staff_ids', []))
    rows = [row for row in coach_identities() if row.id not in excluded]
    disabled = set()
    if active_only and rows:
        from login.models import LoginAccount
        disabled = set(LoginAccount.objects.filter(
            subject_type='staff', is_active=False, subject_id__in=[row.id for row in rows],
        ).values_list('subject_id', flat=True))
    return sorted([
        {'email': row.email, 'name': row.username or row.email}
        for row in rows
        if not active_only or (row.id not in disabled and _normal(row.status) in ('', 'active', 'fulluser'))
    ], key=lambda row: (row['name'].casefold(), row['email']))
