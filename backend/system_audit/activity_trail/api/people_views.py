"""The people list and one person's activity.

Moved from system_audit/activity.py unchanged.
"""
import logging
from datetime import datetime, timedelta

from curriculum_api import quality, versioning
from curriculum_api.catalogue.domain import values as curriculum_values
from curriculum_api.catalogue.infrastructure import database_reads
from django.http import JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET
from system_audit import pages, writes
from system_audit.activity_trail.application.visit_timeline import build_visits
from system_audit.activity_trail.domain.event_rules import (
    DEFAULT_PEOPLE_PAGE_SIZE,
    DEFAULT_WINDOW_DAYS,
    MAX_PEOPLE_PAGE_SIZE,
    MAX_PERSON_EVENTS,
    NO_ROLE,
    requested_workspace,
)
from system_audit.activity_trail.infrastructure.activity_reads import (
    _attach_workspaces,
    read_account_events,
    read_person_changes,
    read_sign_ins,
)
from system_audit.activity_trail.infrastructure.activity_store import (
    activity_available,
    purge_expired_activity,
    table,
    workspace_clause,
    workspace_column_available,
)

logger = logging.getLogger('system_audit.activity')


@require_GET
@never_cache
def activity_people(request):
    """Everyone who used the LMS in the window, one row each.

    Three sources, each reported separately so the page can say which of them it
    is actually looking at, rather than letting the silence of a missing one
    read as a person who did nothing:

    * ``curriculum.activity_events`` -- pages opened and read actions.
    * ``curriculum.record_revisions`` -- what they changed.
    * ``login."Login_audit"`` -- when they signed in.

    ``?workspace=`` narrows the first of those to one workspace. The other two
    are not narrowed and say so: a sign-in is account-wide and a curriculum
    revision is curriculum's, and pretending either belonged to the workspace
    being filtered would be an invention.
    """
    purge_expired_activity()
    days = quality.parse_bounded_int(
        request.GET.get('days'), DEFAULT_WINDOW_DAYS, 1, quality.window_limit(requested_workspace(request)),
    )
    search = curriculum_values.clean_str(request.GET.get('search')).lower()
    # Answered here rather than on the client, because the client only holds one
    # page: a role filter applied there would narrow the fifty rows on screen and
    # report that as the whole answer.
    role_filter = curriculum_values.clean_str(request.GET.get('role')).lower()
    page = quality.parse_bounded_int(request.GET.get('page'), 1, 1, 10_000)
    page_size = quality.parse_bounded_int(
        request.GET.get('pageSize'), DEFAULT_PEOPLE_PAGE_SIZE, 1, MAX_PEOPLE_PAGE_SIZE,
    )
    workspace = requested_workspace(request)
    since = datetime.utcnow() - timedelta(days=days)

    people = {}

    def person(email, name='', role=''):
        key = (email or '').lower()
        row = people.get(key)
        if not row:
            row = {
                'email': key,
                'name': name or key,
                'role': role,
                'firstSeen': '',
                'lastSeen': '',
                'visits': 0,
                'pageViews': 0,
                'readActions': 0,
                'pagesOpened': 0,
                'changes': 0,
                'signIns': 0,
                'lastPageKey': '',
                'lastPageLabel': '',
                'lastWorkspace': '',
                'workspaces': [],
            }
            people[key] = row
        if name and (not row['name'] or row['name'] == key):
            row['name'] = name
        if role and not row['role']:
            row['role'] = role
        return row

    def seen(row, stamp):
        stamp = stamp if isinstance(stamp, str) else quality.iso(stamp)
        if not stamp:
            return
        if not row['firstSeen'] or stamp < row['firstSeen']:
            row['firstSeen'] = stamp
        if not row['lastSeen'] or stamp > row['lastSeen']:
            row['lastSeen'] = stamp

    scope_sql, scope_params = workspace_clause(workspace)
    scope_and = f' and {scope_sql}' if scope_sql else ''

    visits_recorded = activity_available()
    if visits_recorded:
        try:
            for row in database_reads.fetch_all(
                'select actor_email, max(actor_name) as actor_name, max(actor_role) as actor_role, '
                'sum(case when kind = %s then 1 else 0 end) as page_views, '
                'sum(case when kind <> %s then 1 else 0 end) as read_actions, '
                'count(distinct visit_id) as visits, count(distinct page_key) as pages_opened, '
                'min(occurred_at) as first_seen, max(occurred_at) as last_seen '
                f'from {table()} where occurred_at >= %s and actor_email <> %s{scope_and} '
                'group by actor_email',
                ['page_view', 'page_view', since, ''] + scope_params,
            ):
                entry = person(
                    curriculum_values.clean_str(row.get('actor_email')),
                    curriculum_values.clean_str(row.get('actor_name')),
                    curriculum_values.clean_str(row.get('actor_role')),
                )
                entry['pageViews'] = int(row.get('page_views') or 0)
                entry['readActions'] = int(row.get('read_actions') or 0)
                entry['visits'] = int(row.get('visits') or 0)
                entry['pagesOpened'] = int(row.get('pages_opened') or 0)
                seen(entry, row.get('first_seen'))
                seen(entry, row.get('last_seen'))
        except Exception:
            logger.warning('Could not read LMS activity for the people list.', exc_info=True)
            visits_recorded = False

    if visits_recorded:
        # Where each person was last. A correlated max(id) rather than
        # `distinct on`, which Postgres has and the local sqlite suites do not.
        # The workspace filter has to be applied to BOTH halves: narrowing only
        # the outer one would find the last page of all, then fail to match it
        # against the narrowed inner max and report nobody's last page at all.
        outer_sql, outer_params = workspace_clause(workspace, 'a')
        inner_sql, inner_params = workspace_clause(workspace, 'b')
        outer_and = f' and {outer_sql}' if outer_sql else ''
        inner_and = f' and {inner_sql}' if inner_sql else ''
        try:
            for row in database_reads.fetch_all(
                'select a.actor_email, a.page_key, a.page_label, a.path '
                f'from {table()} a where a.kind = %s and a.occurred_at >= %s and a.actor_email <> %s'
                f'{outer_and} '
                f'and a.id = (select max(b.id) from {table()} b '
                'where b.actor_email = a.actor_email and b.kind = %s and b.occurred_at >= %s'
                f'{inner_and})',
                ['page_view', since, ''] + outer_params + ['page_view', since] + inner_params,
            ):
                entry = people.get(curriculum_values.clean_str(row.get('actor_email')).lower())
                if entry:
                    entry['lastPageKey'] = curriculum_values.clean_str(row.get('page_key'))
                    entry['lastPageLabel'] = curriculum_values.clean_str(row.get('page_label'))
                    entry['lastWorkspace'] = pages.workspace_for(curriculum_values.clean_str(row.get('path')))
        except Exception:
            logger.warning('Could not read the last page opened per person.', exc_info=True)

    if visits_recorded:
        _attach_workspaces(people, since, workspace)

    changes_recorded = versioning.history_available()
    if changes_recorded:
        # Scoped, so the Changes column counts what this door can show. Left
        # unscoped it counted every workspace's saves against a person on
        # Curriculum Studio's own list.
        for row in quality.revision_actors(since, workspace):
            if not row['email']:
                continue
            entry = person(row['email'], row['name'])
            entry['changes'] = row['changes']

    sign_ins_recorded, sign_in_rows = read_sign_ins(since)
    for row in sign_in_rows:
        # A sign-in is account-wide, not workspace-specific (see read_sign_ins).
        # On the system-wide door that is the point: everyone who touched the
        # LMS belongs on the list. On a workspace's own scoped door it is not --
        # signing in proves nothing about Coach, so it must not be the reason
        # somebody who never opened Coach appears on Coach's People list.
        if workspace and row['email'] not in people:
            continue
        entry = person(row['email'])
        entry['signIns'] = row['count']
        seen(entry, row['firstAt'])
        seen(entry, row['lastAt'])

    matched = sorted(people.values(), key=lambda row: row['lastSeen'], reverse=True)
    if search:
        matched = [row for row in matched if search in row['email'] or search in row['name'].lower()]

    # The roles on offer are read from everyone who matched the window, the
    # workspace and the search -- deliberately before the role filter itself is
    # applied, so choosing one does not empty the list it was chosen from.
    roles = sorted({row['role'] for row in matched if row['role']})
    roles_include_blank = any(not row['role'] for row in matched)

    if role_filter == NO_ROLE:
        matched = [row for row in matched if not row['role']]
    elif role_filter:
        matched = [row for row in matched if row['role'].lower() == role_filter]

    # The totals are counted over everyone who matched, not over the page that
    # is being sent. A busy window is exactly where the headline numbers matter,
    # and exactly where summing one page would quietly report the page size
    # instead of the period.
    total = len(matched)
    # Past the last page is answered with the last page rather than with nothing:
    # a stale page number in a link should not read as "nobody used the LMS".
    pages_total = max(1, -(-total // page_size))
    page = min(page, pages_total)
    start = (page - 1) * page_size
    rows = matched[start:start + page_size]
    truncated = total > page_size

    return JsonResponse({
        'generatedAt': datetime.utcnow().isoformat(),
        'windowDays': days,
        'since': since.isoformat(),
        'workspace': workspace,
        'workspaces': pages.workspace_options(),
        'workspaceRecorded': workspace_column_available(),
        'visitsRecorded': visits_recorded,
        'changesRecorded': changes_recorded,
        # Which workspaces the Changes half can actually speak for, read from
        # what is registered rather than listed here. Named rather than implied,
        # so the page can say what it cannot yet show -- and so it stops saying
        # it the day a workspace is wired in.
        'changeWorkspaces': writes.change_workspaces(),
        'signInsRecorded': sign_ins_recorded,
        'truncated': truncated,
        'limit': page_size,
        'shown': len(rows),
        'page': page,
        'pageSize': page_size,
        'pages': pages_total,
        'total': total,
        # The roles present in this window, for the Role filter. Sent rather than
        # derived on the client for the same reason the filter is applied here:
        # one page cannot name the roles held by the people on the other pages.
        'roles': roles,
        'rolesIncludeBlank': roles_include_blank,
        'totals': {
            'people': total,
            'visits': sum(row['visits'] for row in matched),
            'pageViews': sum(row['pageViews'] for row in matched),
            'readActions': sum(row['readActions'] for row in matched),
            'changes': sum(row['changes'] for row in matched),
            'signIns': sum(row['signIns'] for row in matched),
        },
        'people': rows,
    })


@require_GET
@never_cache
def activity_person(request, email):
    """One person: their visits, the pages in each, and what they did there.

    The visits are assembled here rather than in SQL because the shape wanted is
    a nesting -- visit, then page, then the actions taken on that page -- and
    the ordering that produces it is the same single ordered scan either way.

    Their recorded changes are read from the revision log and attached to the
    page that was open when each was saved, matched on time inside the visit. A
    change that cannot be placed on a page is still listed separately: dropping
    it would hide a real edit because the navigation around it was not recorded.
    """
    email = curriculum_values.clean_str(email).lower()[:160]
    if not email:
        return JsonResponse({'error': 'An email is required'}, status=400)
    workspace = requested_workspace(request)
    days = quality.parse_bounded_int(
        request.GET.get('days'), DEFAULT_WINDOW_DAYS, 1, quality.window_limit(workspace),
    )
    since = datetime.utcnow() - timedelta(days=days)

    person = {'email': email, 'name': email, 'role': '', 'firstSeen': '', 'lastSeen': ''}

    scope_sql, scope_params = workspace_clause(workspace)
    scope_and = f' and {scope_sql}' if scope_sql else ''

    visits_recorded = activity_available()
    events = []
    if visits_recorded:
        try:
            events = database_reads.fetch_all(
                'select id, occurred_at, actor_name, actor_role, visit_id, kind, path, page_key, '
                'page_label, target_type, target_id, target_label, detail, duration_ms, '
                'ip_address, user_agent '
                f'from {table()} where actor_email = %s and occurred_at >= %s{scope_and} '
                f'order by occurred_at asc, id asc limit {MAX_PERSON_EVENTS}',
                [email, since] + scope_params,
            )
        except Exception:
            logger.warning("Could not read one person's LMS activity.", exc_info=True)
            visits_recorded = False
            events = []

    for row in events:
        person['name'] = curriculum_values.clean_str(row.get('actor_name')) or person['name']
        person['role'] = curriculum_values.clean_str(row.get('actor_role')) or person['role']

    changes_recorded = versioning.history_available()
    changes = read_person_changes(email, since, workspace) if changes_recorded else []
    for change in changes:
        if change.get('actorName') and person['name'] == email:
            person['name'] = change['actorName']

    visits = build_visits(events, changes)
    sign_ins_recorded, sign_ins = read_sign_ins(since, email=email)
    account_events_recorded, account_events, account_events_truncated = read_account_events(since, email)

    stamps = [visit['startedAt'] for visit in visits] + [visit['endedAt'] for visit in visits]
    stamps += [change['at'] for change in changes] + [row['at'] for row in sign_ins]
    stamps = sorted(stamp for stamp in stamps if stamp)
    if stamps:
        person['firstSeen'] = stamps[0]
        person['lastSeen'] = stamps[-1]

    return JsonResponse({
        'generatedAt': datetime.utcnow().isoformat(),
        'windowDays': days,
        'since': since.isoformat(),
        'workspace': workspace,
        'workspaces': pages.workspace_options(),
        'visitsRecorded': visits_recorded,
        'changesRecorded': changes_recorded,
        'changeWorkspaces': writes.change_workspaces(),
        'signInsRecorded': sign_ins_recorded,
        'person': person,
        'counts': {
            'visits': len(visits),
            'pageViews': sum(1 for row in events if curriculum_values.clean_str(row.get('kind')) == 'page_view'),
            'readActions': sum(1 for row in events if curriculum_values.clean_str(row.get('kind')) != 'page_view'),
            'changes': len(changes),
            'changesOnAPage': sum(1 for change in changes if change.get('placed')),
            'signIns': len(sign_ins),
        },
        'visits': visits,
        'signIns': sign_ins,
        'accountEventsRecorded': account_events_recorded,
        'accountEvents': account_events,
        'accountEventsTruncated': account_events_truncated,
        'changes': changes,
    })
