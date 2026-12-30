"""Which page and workspace a stored path belongs to, read from ``system_audit.pages``.

Moved from system_audit/activity.py unchanged.
"""
from curriculum_api.catalogue.domain import values as curriculum_values
from system_audit import pages


def resolve_page(path):
    """A URL as the page it is, plus whatever record the URL itself names.

    Delegates to ``system_audit.pages`` so the audit trail and the route table
    can never disagree about what a page is called or which workspace it is in.
    """
    return pages.resolve(path)


def workspace_roots(workspace):
    """Every path prefix that belongs to one workspace, read from the route table.

    One segment is enough for an ordinary route -- ``/coach/caseload`` belongs to
    coach because it starts ``/coach``. The exception is ``/workspace/...``,
    where the first segment says nothing and the second names the workspace: a
    root of ``/workspace`` would hand Audit every other workspace's dashboard.

    Only used while the ``workspace`` column does not exist. Once it does, the
    filter is an equality test on the column and none of this runs.
    """
    roots = set()
    templates = list(pages.PAGES_BY_WORKSPACE.get(workspace, ()))
    templates.append((f'/workspace/{workspace}', '', '', '', ''))
    for template, _key, _label, _target_type, _param in templates:
        segments = [part for part in template.split('/{', 1)[0].split('/') if part]
        if not segments:
            continue
        depth = 2 if segments[0] == 'workspace' and len(segments) > 1 else 1
        roots.add('/' + '/'.join(segments[:depth]))
    # `platform` is the shell around everything and owns no prefix of its own:
    # its routes are a fixed list of roots, which the loop above has collected.
    return sorted(roots)


def derived_workspace(row):
    """The workspace for a stored row: its own column when there is one, else its path."""
    stored = curriculum_values.clean_str(row.get('workspace')) if 'workspace' in row else ''
    if stored:
        return stored
    return pages.workspace_for(curriculum_values.clean_str(row.get('path')))
