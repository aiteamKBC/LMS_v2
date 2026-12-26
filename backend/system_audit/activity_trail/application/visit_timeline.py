"""Turn one person's ordered events and changes into visits, each holding its pages and what happened on them.

Moved from system_audit/activity.py unchanged.
"""
from curriculum_api import quality, versioning
from curriculum_api.catalogue.domain import values as curriculum_values
from system_audit import pages
from system_audit.activity_trail.domain.event_rules import EVENT_KINDS, MAX_USER_AGENT


def build_visits(events, changes):
    """Ordered events as visits, each holding its pages and what happened on them.

    A read action arriving before any page view in its visit still has to go
    somewhere, so it opens a page entry that says the page was not recorded
    rather than being dropped: the action happened, and an honest gap beats
    silence.
    """
    by_visit = []
    index = {}
    for row in events:
        visit_id = curriculum_values.clean_str(row.get('visit_id')) or 'unknown'
        visit = index.get(visit_id)
        if not visit:
            visit = {
                'id': visit_id,
                'startedAt': '',
                'endedAt': '',
                'ip': curriculum_values.clean_str(row.get('ip_address')),
                'userAgent': curriculum_values.clean_str(row.get('user_agent'))[:MAX_USER_AGENT],
                'pages': [],
                'pageCount': 0,
                'actionCount': 0,
                'changeCount': 0,
                'workspaces': [],
            }
            index[visit_id] = visit
            by_visit.append(visit)
        stamp = quality.iso(row.get('occurred_at'))
        if not visit['startedAt']:
            visit['startedAt'] = stamp
        visit['endedAt'] = stamp
        path = curriculum_values.clean_str(row.get('path'))
        workspace = pages.workspace_for(path)
        kind = curriculum_values.clean_str(row.get('kind'))
        if kind == 'page_view':
            visit['pages'].append({
                'id': f'ev:{row.get("id")}',
                'at': stamp,
                'endedAt': stamp,
                'path': path,
                'workspace': workspace,
                'workspaceLabel': pages.WORKSPACES.get(workspace, workspace.title()),
                'pageKey': curriculum_values.clean_str(row.get('page_key')),
                'pageLabel': curriculum_values.clean_str(row.get('page_label')),
                'targetType': curriculum_values.clean_str(row.get('target_type')),
                'targetId': curriculum_values.clean_str(row.get('target_id')),
                'targetLabel': curriculum_values.clean_str(row.get('target_label')),
                'durationMs': int(row['duration_ms']) if row.get('duration_ms') is not None else None,
                'actions': [],
                'changes': [],
            })
            visit['pageCount'] += 1
            if workspace not in visit['workspaces']:
                visit['workspaces'].append(workspace)
            continue
        page = visit['pages'][-1] if visit['pages'] else None
        if page is None:
            page = {
                'id': f'gap:{visit_id}',
                'at': stamp,
                'endedAt': stamp,
                'path': path,
                'workspace': workspace,
                'workspaceLabel': pages.WORKSPACES.get(workspace, workspace.title()),
                'pageKey': curriculum_values.clean_str(row.get('page_key')),
                'pageLabel': curriculum_values.clean_str(row.get('page_label')) or 'Page not recorded',
                'targetType': '',
                'targetId': '',
                'targetLabel': '',
                'durationMs': None,
                'actions': [],
                'changes': [],
            }
            visit['pages'].append(page)
            visit['pageCount'] += 1
            if workspace not in visit['workspaces']:
                visit['workspaces'].append(workspace)
        page['endedAt'] = stamp
        page['actions'].append({
            'id': f'ev:{row.get("id")}',
            'at': stamp,
            'kind': kind,
            'label': EVENT_KINDS.get(kind, kind.replace('_', ' ').title()),
            'targetType': curriculum_values.clean_str(row.get('target_type')),
            'targetId': curriculum_values.clean_str(row.get('target_id')),
            'targetLabel': curriculum_values.clean_str(row.get('target_label')),
            'detail': versioning.as_dict(row.get('detail')),
        })
        visit['actionCount'] += 1

    # Each change goes on the page that was open when it was saved. Matching on
    # the page's own span rather than on the visit alone is what makes "what did
    # they do on this page" answerable; a change outside every span stays in the
    # separate list, still reported.
    for change in changes:
        stamp = change.get('at') or ''
        recorded_path = (change.get('metadata') or {}).get('page_path')
        if not stamp or not recorded_path:
            continue
        for visit in by_visit:
            if not visit['startedAt'] <= stamp <= visit['endedAt']:
                continue
            target = None
            for page in visit['pages']:
                if page['path'] == recorded_path and page['at'] <= stamp <= page['endedAt']:
                    target = page
            if target is None and visit['pages']:
                # Inside the visit but after the last recorded page view: that
                # page was still open, nothing new was navigated to.
                last = visit['pages'][-1]
                if last['path'] == recorded_path and stamp >= last['at']:
                    target = last
            if target is not None:
                target['changes'].append(change)
                visit['changeCount'] += 1
                change['placed'] = True
            break

    by_visit.reverse()
    for visit in by_visit:
        visit['pages'].reverse()
    return by_visit
