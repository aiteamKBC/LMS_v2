"""Reads behind the audit trail: the actor's role, workspaces per person, sign-ins, account access history and recorded changes.

Moved from system_audit/activity.py unchanged.
"""
import logging

from curriculum_api import quality, versioning
from curriculum_api.catalogue.domain import values as curriculum_values
from curriculum_api.catalogue.infrastructure import database_reads
from system_audit import pages, writes
from system_audit.activity_trail.domain.event_rules import MAX_PERSON_CHANGES, MAX_USER_AGENT, clean
from system_audit.activity_trail.infrastructure.activity_store import (
    table,
    workspace_clause,
    workspace_column_available,
)

logger = logging.getLogger('system_audit.activity')


def actor_role(account):
    """The Role column, read from ``enrolment."Staff_users"`` and nowhere else.

    One source, deliberately. The role this trail files somebody under is the
    access grant the enrolment directory holds for them -- ``Access`` first,
    and ``Type`` when no grant has been recorded, which is the same row saying
    what kind of account it is. Both columns, one table, one read.

    What it specifically does NOT do is fall back to ``account.role``. That is
    the coarse sign-in gate ``login.identity.role_for_staff`` derives, and it
    only ever says ``admin`` or ``staff`` -- it cannot tell a coach from a
    tutor from an enrolment officer, which is the whole question this column
    exists to answer. A fallback to it would fill the column with a second,
    quieter meaning of the word "role" that reads exactly like the first, so a
    row saying ``staff`` would be indistinguishable from a person whose grant
    genuinely is staff-level. Better an empty cell, which the list draws as
    "No role recorded", than a confident wrong one.

    An account with no staff row -- a learner, an employer -- has no grant to
    read, so it files under nothing.
    """
    subject_id = getattr(account, 'subject_id', None)
    if not subject_id:
        return ''
    try:
        from learner_api.models import StaffUser
        from login.models import SUBJECT_STAFF

        if getattr(account, 'subject_type', '') != SUBJECT_STAFF:
            return ''
        row = StaffUser.objects.filter(pk=subject_id).only('access', 'type').first()
    except Exception:  # noqa: BLE001 - recording must never break a page
        # Unreadable is not the same as unset, and neither is a guess: the
        # column stays empty rather than inheriting a role from somewhere else.
        logger.warning('Could not read the staff access grant for the audit trail.', exc_info=True)
        return ''
    if row is None:
        return ''
    return clean(row.access, 60).lower() or clean(row.type, 60).lower()


def _attach_workspaces(people, since, workspace):
    """Which workspaces each person was in, newest activity first.

    Grouped by page_key rather than by path so the row count stays bounded by
    the route table rather than by the number of records anybody opened, then
    folded into workspaces here. With the ``workspace`` column present this is
    one grouped query; without it the page keys are mapped through the route
    table, which gives the same answer from the data already stored.
    """
    scope_sql, scope_params = workspace_clause(workspace)
    scope_and = f' and {scope_sql}' if scope_sql else ''
    column = 'workspace' if workspace_column_available() else 'path'
    try:
        rows = database_reads.fetch_all(
            f'select actor_email, {column} as bucket, count(*) as hits, max(occurred_at) as last_at '
            f'from {table()} where occurred_at >= %s and actor_email <> %s{scope_and} '
            f'group by actor_email, {column}',
            [since, ''] + scope_params,
        )
    except Exception:
        logger.warning('Could not read which workspaces each person used.', exc_info=True)
        return
    tally = {}
    for row in rows:
        email = curriculum_values.clean_str(row.get('actor_email')).lower()
        if email not in people:
            continue
        bucket = curriculum_values.clean_str(row.get('bucket'))
        key = bucket if column == 'workspace' else pages.workspace_for(bucket)
        if not key:
            continue
        entry = tally.setdefault(email, {})
        used = entry.setdefault(key, {
            'workspace': key,
            'label': pages.WORKSPACES.get(key, key.title()),
            'hits': 0,
            'lastAt': '',
        })
        used['hits'] += int(row.get('hits') or 0)
        stamp = quality.iso(row.get('last_at'))
        if stamp and stamp > used['lastAt']:
            used['lastAt'] = stamp
    for email, entry in tally.items():
        people[email]['workspaces'] = sorted(
            entry.values(), key=lambda item: (item['lastAt'], item['hits']), reverse=True,
        )


def read_sign_ins(since, email=''):
    """Successful sign-ins from ``login."Login_audit"``, grouped or listed.

    Account-wide, not workspace-specific: the sign-in is what got somebody into
    the LMS at all, and for a sitting that predates the activity table it is the
    only thing either history can still say. The page labels it as a sign-in
    rather than passing it off as a visit to any particular workspace.
    """
    try:
        from login.models import EVENT_LOGIN, LoginAudit

        query = LoginAudit.objects.filter(created_at__gte=since, event=EVENT_LOGIN, succeeded=True)
        if email:
            return True, [
                {
                    'at': quality.iso(row.created_at),
                    'ip': curriculum_values.clean_str(row.ip_address),
                    'userAgent': curriculum_values.clean_str(row.user_agent)[:MAX_USER_AGENT],
                }
                for row in query.filter(email__iexact=email).order_by('-created_at')[:200]
            ]
        grouped = {}
        for row in query.only('email', 'created_at').order_by('-created_at')[:5000]:
            key = curriculum_values.clean_str(row.email).lower()
            if not key:
                continue
            entry = grouped.setdefault(key, {'email': key, 'count': 0, 'firstAt': '', 'lastAt': ''})
            entry['count'] += 1
            stamp = quality.iso(row.created_at)
            if stamp and (not entry['lastAt'] or stamp > entry['lastAt']):
                entry['lastAt'] = stamp
            if stamp and (not entry['firstAt'] or stamp < entry['firstAt']):
                entry['firstAt'] = stamp
        return True, list(grouped.values())
    except Exception:
        logger.warning('Could not read the sign-in history.', exc_info=True)
        return False, []


def read_account_events(since, email):
    """Account-wide login/logout, including failed attempts; never credentials."""
    try:
        from login.models import EVENT_LOGIN, EVENT_LOGOUT, LoginAudit

        rows = list(LoginAudit.objects.filter(
            created_at__gte=since, email__iexact=email,
            event__in=(EVENT_LOGIN, EVENT_LOGOUT),
        ).order_by('-created_at', '-pk')[:201])
        return True, [{
            'id': row.pk,
            'at': quality.iso(row.created_at),
            'event': row.event,
            'succeeded': row.succeeded,
        } for row in rows[:200]], len(rows) > 200
    except Exception:
        logger.warning('Could not read account access history.', exc_info=True)
        return False, [], False


def read_person_changes(email, since, workspace=''):
    """This person's recorded writes in this workspace, newest first.

    Scoped the same way the Changes feed is, and for the same reason: one
    revision log now holds curriculum, learner, staff, employer and coaching
    saves, so a person's page opened from Curriculum Studio's own door would
    otherwise list their coaching saves under a Curriculum heading. The
    workspace narrows the record types rather than the page filtering
    afterwards and reporting a count of what it hid.

    Each change carries the workspace it actually belongs to, rather than every
    row being stamped ``curriculum`` -- on the system-wide door they are not all
    from one workspace, and saying they are is the kind of quiet untruth an
    audit page cannot afford.
    """
    revisions = versioning.qualified(versioning.REVISIONS_TABLE)
    columns = (
        'id, entity_type, entity_id, revision_no, action, module_catalogue_id, parent_id, '
        'title, version_label, content_status, changed_fields, snapshot, actor_name, actor_email, '
        'reason, created_at'
    )
    if versioning.metadata_columns_available():
        columns += ', actor_type, triggered_by_email, triggered_by_name, source, metadata'
    where = ['lower(actor_email) = %s', 'created_at >= %s']
    params = [email, since]
    clause, scope_params = writes.revision_workspace_clause(workspace)
    where.append(clause)
    params.extend(scope_params)
    try:
        rows = database_reads.fetch_all(
            f'select {columns} from {revisions} '
            f'where {" and ".join(where)} '
            f'order by created_at desc, id desc limit {MAX_PERSON_CHANGES}',
            params,
        )
    except Exception:
        logger.warning("Could not read one person's recorded changes.", exc_info=True)
        return []
    changes = []
    for row in rows:
        event = quality.revision_event(row)
        event['placed'] = False
        event['workspace'] = event.get('metadata', {}).get('page_workspace') or writes.workspace_for_entity(event.get('entity', ''))
        changes.append(event)
    return changes
