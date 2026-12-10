"""Staff entitlement to the installer only; grants no mobile data or chat access."""


def staff_download_allowed(account):
    if not account or not getattr(account, "is_active", False):
        return False
    if account.role == "admin":
        return True
    if account.role != "staff" or account.subject_type != "staff":
        return False
    from coach_api.identities import coach_for_staff
    return coach_for_staff(account.subject_id) is not None
