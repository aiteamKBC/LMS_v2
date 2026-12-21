"""Project-wide architecture guards (modular monolith + DDD layers).

These checks freeze today's debt and fail on anything new:

1. App roots stay closed. coach_api's root holds only the files listed in
   COACH_ROOT_MODULES; every curriculum_api root file is explained in
   curriculum_api/ROOT_FILES.md. New code goes in <app>/<context>/<layer>/.
2. No app imports another app's ``views`` module. Cross-app calls go through the
   owning context's modules, never through an HTTP facade. KNOWN_CROSS_APP_VIEWS
   lists the imports that existed when the check was added.
3. Context layers depend inwards. In <app>/<context>/<layer>/: domain imports no
   application/infrastructure/api module, and application/infrastructure import
   no api module. Old root names (the _moved_modules MOVED tables) are resolved to
   their real layer first. KNOWN_LAYER_EDGES lists today's exceptions.
4. Context layers do not import their own app's ``views`` facade.
   KNOWN_LAYER_VIEWS_IMPORTS counts today's imports per file.

Every KNOWN list may only shrink: a fixed entry must be removed (the *_stale
tests fail until it is), and a new entry is a failure. Standard library only, so
it runs without Django or a database.
"""
import ast
import re
import unittest
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
SKIPPED_DIRS = {'migrations', '__pycache__', 'node_modules', 'media', 'logs', 'fixtures',
                'phase1f_tests', 'mobile_integration_tests', 'tests', 'tests_support'}
LAYERS = ('domain', 'application', 'infrastructure', 'api')
LAYERED_APPS = ('coach_api', 'curriculum_api', 'learner_api')
# A layer may not import these layers (api may import anything).
FORBIDDEN = {
    'domain': {'application', 'infrastructure', 'api'},
    'application': {'api'},
    'infrastructure': {'api'},
}

COACH_ROOT_MODULES = frozenset({
    # Django entry points and the compatibility facade.
    '__init__', '_moved_modules', 'admin', 'apps', 'models', 'urls', 'views', 'views_compat',
    # Hashed by path by the video worker (curriculum_api/recording_health.py SOURCE_FILES and
    # .github/ci/video_worker_*.py); a path change needs a release-timed CI change.
    'recordings_bunny', 'recordings_jobs', 'recordings_transcripts',
    # Test runners started with `python -m coach_api.<name>`.
    'run_recording_tests', 'run_unmatched_attendance_checks',
})

# (importing file, app whose views it imports) on 2026-12-18. Do not add to this list.
KNOWN_CROSS_APP_VIEWS = frozenset({
    ('audit_api/urls.py', 'old_otjh'),
    ('coach_api/views.py', 'curriculum_api'),
    ('config/urls.py', 'mcp_api'),
    ('curriculum_api/management/commands/reapply_teams_meeting_options.py', 'coach_api'),
    ('curriculum_api/management/commands/sync_teams_meeting_artifacts.py', 'coach_api'),
    ('curriculum_api/meetings/infrastructure/lecture_notifications.py', 'coach_api'),
    ('curriculum_api/meetings/infrastructure/lecture_subscriptions.py', 'coach_api'),
})

# (importing file, imported module) on 2026-12-18. Do not add to this list.
KNOWN_LAYER_EDGES = frozenset({
    ('coach_api/marking/infrastructure/ai_reflection.py', 'coach_api.marking.api.ai_marking'),
    ('curriculum_api/catalogue/domain/archive_values.py', 'curriculum_api.catalogue.application.archive_queries'),
})

# importing file -> number of `<own app>.views` imports on 2026-12-18. Only lower these.
KNOWN_LAYER_VIEWS_IMPORTS = {}


def _is_test_file(relative):
    name = relative.name
    return name.startswith(('test', 'tests')) or name.startswith('run_') and 'test' in name


def production_files():
    for path in sorted(BACKEND.rglob('*.py')):
        relative = path.relative_to(BACKEND)
        if len(relative.parts) < 2 or SKIPPED_DIRS.intersection(relative.parts[:-1]):
            continue
        if _is_test_file(relative):
            continue
        yield relative, path


def moved_tables():
    """{app: {old root name: new dotted module}} read from each _moved_modules.py."""
    tables = {}
    for table in BACKEND.glob('*/_moved_modules.py'):
        tree = ast.parse(table.read_text(encoding='utf-8'))
        for node in tree.body:
            if isinstance(node, ast.Assign) and getattr(node.targets[0], 'id', '') == 'MOVED':
                tables[table.parent.name] = ast.literal_eval(node.value)
    return tables


def _package_of(relative):
    parts = list(relative.with_suffix('').parts)
    return parts[:-1] if parts[-1] != '__init__' else parts[:-1]


def imported_modules(relative, path):
    """Absolute dotted names imported anywhere in the file (any nesting level).

    ``from pkg import name`` yields both ``pkg`` and ``pkg.name``, so a submodule
    imported by attribute is seen too.
    """
    tree = ast.parse(path.read_text(encoding='utf-8-sig'), filename=str(relative))
    package = _package_of(relative)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base = package[:len(package) - node.level + 1]
                module = '.'.join(base + ([node.module] if node.module else []))
            else:
                module = node.module or ''
            yield module
            for alias in node.names:
                yield f'{module}.{alias.name}'


def resolve(module, tables):
    """Map an old root name (coach_api.review_sources...) to its real module."""
    parts = module.split('.')
    if len(parts) >= 2 and parts[1] in tables.get(parts[0], {}):
        return '.'.join([tables[parts[0]][parts[1]]] + parts[2:])
    return module


def layer_of(dotted):
    parts = dotted.split('.')
    if len(parts) >= 3 and parts[0] in LAYERED_APPS and parts[2] in LAYERS:
        return parts[2]
    return None


def _views_app(module):
    parts = module.split('.')
    if len(parts) >= 2 and parts[1] == 'views' and (BACKEND / parts[0] / 'views.py').exists():
        return parts[0]
    return None


def scan():
    tables = moved_tables()
    cross_app, layer_edges, layer_views = set(), set(), {}
    for relative, path in production_files():
        name = relative.as_posix()
        own_app = relative.parts[0]
        own_layer = layer_of('.'.join(relative.with_suffix('').parts))
        seen_views = 0
        for raw in imported_modules(relative, path):
            module = resolve(raw, tables)
            views_app = _views_app(module) or _views_app(raw)
            if views_app and views_app != own_app:
                cross_app.add((name, views_app))
            if views_app == own_app and own_layer and module.count('.') == 1:
                seen_views += 1
            target_layer = layer_of(module)
            if own_layer and target_layer in FORBIDDEN.get(own_layer, ()):
                layer_edges.add((name, '.'.join(module.split('.')[:4])))
        if seen_views:
            layer_views[name] = seen_views
    return cross_app, layer_edges, layer_views


def curriculum_root_explained():
    text = (BACKEND / 'curriculum_api' / 'ROOT_FILES.md').read_text(encoding='utf-8')
    patterns = [re.escape(p).replace(r'\*', r'\w*') for p in re.findall(r'`(\w*\*\w*)\.py`', text)]
    missing = []
    for path in sorted((BACKEND / 'curriculum_api').glob('*.py')):
        stem = path.stem
        if re.search(rf'(?<![\w.]){re.escape(stem)}(\.py)?\b', text):
            continue
        if any(re.fullmatch(p, stem) for p in patterns):
            continue
        missing.append(path.name)
    return missing


class _Scan:
    _result = None

    @classmethod
    def get(cls):
        if cls._result is None:
            cls._result = scan()
        return cls._result


class AppRootTests(unittest.TestCase):
    def test_coach_root_holds_only_listed_modules(self):
        extra = sorted(path.stem for path in (BACKEND / 'coach_api').glob('*.py')
                       if not _is_test_file(path.relative_to(BACKEND / 'coach_api'))
                       and path.stem not in COACH_ROOT_MODULES)
        self.assertEqual(extra, [], (
            'New coach code belongs in coach_api/<context>/{domain,application,infrastructure,api}/: '
            + ', '.join(extra)))

    def test_moved_names_have_no_root_file(self):
        for app, table in moved_tables().items():
            for old in table:
                with self.subTest(app=app, old=old):
                    self.assertFalse((BACKEND / app / f'{old}.py').exists())

    def test_every_curriculum_root_file_is_explained(self):
        self.assertEqual(curriculum_root_explained(), [], (
            'Move new curriculum code into a context package, or record why it must stay in '
            'curriculum_api/ROOT_FILES.md.'))


class CrossAppViewsTests(unittest.TestCase):
    def test_no_new_import_of_another_apps_views(self):
        new = sorted(_Scan.get()[0] - KNOWN_CROSS_APP_VIEWS)
        self.assertEqual(new, [], 'Call the owning context module instead of <app>.views: '
                         + ', '.join(f'{f} -> {a}.views' for f, a in new))

    def test_known_cross_app_views_not_stale(self):
        stale = sorted(KNOWN_CROSS_APP_VIEWS - _Scan.get()[0])
        self.assertEqual(stale, [], 'Remove from KNOWN_CROSS_APP_VIEWS: ' + repr(stale))


class LayerDirectionTests(unittest.TestCase):
    def test_no_new_outward_layer_import(self):
        new = sorted(_Scan.get()[1] - KNOWN_LAYER_EDGES)
        self.assertEqual(new, [], 'Layers depend inwards (api -> application -> domain): '
                         + ', '.join(f'{f} -> {m}' for f, m in new))

    def test_known_layer_edges_not_stale(self):
        stale = sorted(KNOWN_LAYER_EDGES - _Scan.get()[1])
        self.assertEqual(stale, [], 'Remove from KNOWN_LAYER_EDGES: ' + repr(stale))

    def test_layers_do_not_add_views_facade_imports(self):
        current = _Scan.get()[2]
        grown = {f: n for f, n in current.items() if n > KNOWN_LAYER_VIEWS_IMPORTS.get(f, 0)}
        self.assertEqual(grown, {}, 'Import the owner module, not <own app>.views: ' + repr(grown))

    def test_known_layer_views_imports_not_stale(self):
        current = _Scan.get()[2]
        lower = {f: current.get(f, 0) for f, n in KNOWN_LAYER_VIEWS_IMPORTS.items() if current.get(f, 0) < n}
        self.assertEqual(lower, {}, 'Lower KNOWN_LAYER_VIEWS_IMPORTS to: ' + repr(lower))


class DetectorTests(unittest.TestCase):
    def test_relative_and_attribute_forms_resolve(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'f.py'
            path.write_text('def f():\n    from .. import views\n    from coach_api.views import x\n',
                            encoding='utf-8')
            found = set(imported_modules(Path('coach_api/reviews/api/f.py'), path))
        self.assertIn('coach_api.reviews.views', found)  # `from .. import views` in reviews/api
        self.assertIn('coach_api.views', found)

    def test_old_root_names_resolve_to_their_layer(self):
        tables = {'coach_api': {'review_sources': 'coach_api.reviews.infrastructure.review_sources'}}
        self.assertEqual(layer_of(resolve('coach_api.review_sources.f', tables)), 'infrastructure')


if __name__ == '__main__':
    unittest.main()
