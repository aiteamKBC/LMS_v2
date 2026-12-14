"""Coach account identities from curriculum.coaches; no Staff table reads.

The numeric id is the existing shared-account subject id, not the curriculum
primary key. Keep both explicit so audit records and old API ids stay stable.
"""
from dataclasses import dataclass
from django.db import DatabaseError, connections


@dataclass(frozen=True)
class CoachIdentity:
    id: int
    coach_id: str
    username: str
    email: str
    uuid: str | None
    status: str | None
    directory_visible: bool
    access: str = 'coach'
    access_extra: str = ''


def coach_identities(*, staff_id=None, email=None, directory_only=False, using='enrolment'):
    where = ['coach_access_enabled', 'staff_user_id IS NOT NULL']
    params = []
    if staff_id is not None:
        where.append('staff_user_id=%s')
        params.append(staff_id)
    if email is not None:
        where.append('lower(trim(email))=%s')
        params.append(str(email or '').strip().lower())
    if directory_only:
        where.append('directory_visible')
    with connections[using].cursor() as cursor:
        cursor.execute('''SELECT staff_user_id,id,name,lower(trim(email)),staff_uuid,staff_status,directory_visible
            FROM curriculum.coaches WHERE ''' + ' AND '.join(where) + ' ORDER BY name,staff_user_id', params)
        rows = cursor.fetchall()
    seen = set()
    result = []
    for row in rows:
        if not row[3] or row[3] in seen:
            raise DatabaseError('Coach identity is missing or ambiguous.')
        seen.add(row[3])
        result.append(CoachIdentity(*row))
    return result


def coach_for_staff(staff_id, *, using='enrolment'):
    if type(staff_id) is not int or staff_id <= 0:
        return None
    rows = coach_identities(staff_id=staff_id, using=using)
    if len(rows)>1:
        raise DatabaseError('Coach account identity is ambiguous.')
    return rows[0] if rows else None


def coach_for_email(email, *, using='enrolment'):
    if not str(email or '').strip():
        return None
    rows = coach_identities(email=email, using=using)
    if len(rows)>1:
        raise DatabaseError('Coach account identity is ambiguous.')
    return rows[0] if rows else None
