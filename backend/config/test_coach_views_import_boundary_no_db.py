"""Keep coach_api.views out of other apps' import-time graph.

Outside coach_api, code reaches coach_api.views through imports made inside a
function, at call time. That is deliberate: tests patch names such as
``coach_api.views.microsoft_graph_request`` and the deferred import is what lets
those patches intercept every caller, so no test reaches Microsoft Graph. It
also keeps the static coupling from turning into an import-order cycle (today
there is none at module level).

This test fails when a new production module outside coach_api imports
coach_api.views at module level. The allowlist records the ones that already
did when the check was added; shrink it, never grow it.
"""
import ast
from pathlib import Path

from django.test import SimpleTestCase

BACKEND = Path(__file__).resolve().parents[1]
SKIPPED_DIRS = {'migrations', '__pycache__', 'node_modules', 'media', 'logs'}

# Module-level imports that existed on 2026-12-10. Do not add to this list:
# import coach_api.views inside the function that needs it instead.
EXISTING = frozenset({
    'curriculum_api/management/commands/reapply_teams_meeting_options.py',
    'curriculum_api/management/commands/sync_teams_meeting_artifacts.py',
    'curriculum_api/meetings/application/session_recordings_audit.py',
    'learner_api/management/commands/sync_aptem_schedule.py',
    'scripts/profile_bulk_attendance_context.py',
})


def _module_level_statements(tree):
    """Top-level statements, including those nested in module-level if/try."""
    pending = list(tree.body)
    while pending:
        node = pending.pop()
        yield node
        if isinstance(node, (ast.If, ast.Try)):
            for field in ('body', 'orelse', 'finalbody'):
                pending.extend(getattr(node, field, []) or [])
            for handler in getattr(node, 'handlers', []) or []:
                pending.extend(handler.body)


def _imports_coach_views(node):
    if isinstance(node, ast.Import):
        return any(alias.name == 'coach_api.views' or alias.name.startswith('coach_api.views.')
                   for alias in node.names)
    if isinstance(node, ast.ImportFrom) and node.level == 0:
        if node.module == 'coach_api.views':
            return True
        return node.module == 'coach_api' and any(alias.name == 'views' for alias in node.names)
    return False


def _production_files():
    for path in BACKEND.rglob('*.py'):
        relative = path.relative_to(BACKEND)
        if SKIPPED_DIRS.intersection(relative.parts) or relative.parts[0] == 'coach_api':
            continue
        if 'test' in relative.as_posix().lower():
            continue
        yield relative.as_posix(), path


def module_level_coach_view_importers():
    found = set()
    for name, path in _production_files():
        tree = ast.parse(path.read_text(encoding='utf-8-sig'), filename=name)
        if any(_imports_coach_views(node) for node in _module_level_statements(tree)):
            found.add(name)
    return found


class CoachViewsImportBoundaryTests(SimpleTestCase):
    def test_no_new_module_level_import_of_coach_views(self):
        new = sorted(module_level_coach_view_importers() - EXISTING)
        self.assertEqual(new, [], (
            'These modules import coach_api.views at module level. Import it inside '
            'the function that needs it, so test patches on coach_api.views keep '
            'intercepting the call: ' + ', '.join(new)))

    def test_allowlist_only_names_current_offenders(self):
        # A fixed file must leave the allowlist, so it cannot regress silently.
        stale = sorted(EXISTING - module_level_coach_view_importers())
        self.assertEqual(stale, [], 'Remove from EXISTING: ' + ', '.join(stale))

    def test_detector_sees_every_import_form(self):
        for source in ('from coach_api.views import x', 'from coach_api import views',
                       'import coach_api.views', 'try:\n    from coach_api.views import x\nexcept ImportError:\n    pass'):
            tree = ast.parse(source)
            self.assertTrue(any(_imports_coach_views(n) for n in _module_level_statements(tree)), source)
        deferred = ast.parse('def f():\n    from coach_api.views import x\n')
        self.assertFalse(any(_imports_coach_views(n) for n in _module_level_statements(deferred)))
