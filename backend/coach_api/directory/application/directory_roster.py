"""Coach directory identities, including grants, from curriculum.coaches."""
from coach_api.identities import coach_identities


def directory_staff_rows(database):
    return [{'id': row.id, 'username': row.username, 'email': row.email, 'staff_email_key': row.email}
            for row in coach_identities(directory_only=True, using=database)]
