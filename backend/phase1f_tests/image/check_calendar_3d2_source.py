"""Source-only 3D.2 scope, syntax, and import graph verification (stdlib only)."""
import ast
import hashlib
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[3]
HERE = Path(__file__).resolve().parent


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def module_name(path):
    parts = path.relative_to(ROOT / 'backend').with_suffix('').parts
    return '.'.join(parts[:-1] if parts[-1] == '__init__' else parts)


def import_edges(tree, module, package, names, deferred):
    edges = set()
    def visit(node):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and not deferred:
            return
        if isinstance(node, ast.Import):
            edges.update(alias.name for alias in node.names if alias.name in names)
        if isinstance(node, ast.ImportFrom):
            base = node.module or ''
            if node.level:
                parents = module.split('.') if package else module.split('.')[:-1]
                base = '.'.join(parents[:len(parents)-node.level+1] + ([base] if base else []))
            if base in names:
                edges.add(base)
            edges.update(base + '.' + alias.name for alias in node.names if base + '.' + alias.name in names)
        for child in ast.iter_child_nodes(node):
            visit(child)
    visit(tree)
    return edges


def components(graph):
    """Iterative Kosaraju: avoid Python recursion limits on the legacy graph."""
    visited, order = set(), []
    for node in graph:
        if node in visited:
            continue
        stack = [(node, False)]
        while stack:
            vertex, done = stack.pop()
            if done:
                order.append(vertex)
            elif vertex not in visited:
                visited.add(vertex)
                stack.append((vertex, True))
                stack.extend((edge, False) for edge in graph[vertex] if edge not in visited)
    reverse = {node: set() for node in graph}
    for node, edges in graph.items():
        for edge in edges:
            reverse[edge].add(node)
    found, result = set(), []
    for node in reversed(order):
        if node in found:
            continue
        pending, group = [node], set()
        while pending:
            vertex = pending.pop()
            if vertex in found:
                continue
            found.add(vertex)
            group.add(vertex)
            pending.extend(reverse[vertex] - found)
        if len(group) > 1 or node in graph[node]:
            result.append(group)
    return result


def main():
    if '--study-closure' in sys.argv:
        return study_closure()
    print('Checking scoped source fingerprints', flush=True)
    baseline = json.loads((HERE / 'calendar_3d2_baseline.json').read_text())
    closure = json.loads((HERE / 'calendar_3d21_baseline.json').read_text())
    new_api = 'backend/curriculum_api/catalogue/api/cache_generation.py'
    permitted = set(closure['original']) | {
        'backend/phase1f_tests/image/calendar_3d2_frontend_manifest.json',
    }
    closure_changes = [name for name, expected in closure['sha256'].items()
                       if not (ROOT / name).is_file() or digest(ROOT / name) != expected]
    assert set(closure_changes) <= permitted, closure_changes
    original = baseline['original'] | baseline['approved_additional_original']
    changed = []
    for index, (name, expected) in enumerate(baseline['sha256'].items()):
        if index % 1000 == 0:
            print('Fingerprint', index, name, flush=True)
        if not (ROOT / name).is_file() or digest(ROOT / name) != expected:
            changed.append(name)
    test_changes = {
        'backend/learner_api/tests_builder_activity_dates.py',
        'backend/learner_api/test_weekly_json_null_no_db.py',
        'backend/learner_api/test_weekly_optimization_no_db.py',
        'backend/learner_api/tests_learner_reading_weeks.py',
        'backend/curriculum_api/catalogue/tests/tests_study_weeks.py',
        'backend/curriculum_api/catalogue/tests/parity/test_calendar_composition_standalone.py',
        'backend/learner_api/test_dashboard_weekly_no_db.py',
        'backend/coach_api/tests_weekly_learning.py',
    }
    assert set(changed) <= set(original) | test_changes, changed
    print('Checking syntax and allowed API function edits', flush=True)
    files = [ROOT / path for path in changed if path.endswith('.py')]
    files += [ROOT / 'backend/learner_api/calendar_integration_3d2_postgresql.py',
              ROOT / 'backend/learner_api/calendar_3d2_test_support.py']
    files += list(HERE.glob('*calendar_3d2*.py'))
    files.append(ROOT / new_api)
    for path in files:
        compile(path.read_text(encoding='utf-8-sig'), str(path), 'exec')
    # No hidden modifications elsewhere in either broad legacy API module.
    for relative, permitted in {
        'backend/coach_api/views.py': {'collect_live_session_events', 'collect_generated_timetable'},
        'backend/learner_api/personal_learning.py': {'endpoint'},
    }.items():
        old, new = ast.parse(original[relative]), ast.parse((ROOT / relative).read_text(encoding='utf-8-sig'))
        assert len(old.body) == len(new.body)
        assert all(ast.dump(a) == ast.dump(b) or getattr(a, 'name', None) in permitted
                   for a, b in zip(old.body, new.body)), relative
    sources = {}
    print('Building runtime source graph', flush=True)
    # Runtime source graph only. Tests and migrations cannot create runtime edges.
    # The recorded Git inventory includes untracked application source without
    # descending into ignored dependency environments or runtime data folders.
    for relative_path in baseline['sha256']:
        if not relative_path.startswith('backend/') or not relative_path.endswith('.py'):
            continue
        path = ROOT / relative_path
        relative = path.relative_to(ROOT / 'backend')
        if any(part in ('tests', 'tests_support', 'fixtures', 'parity', 'migrations', 'phase1f_tests', '__pycache__', '.venv', 'venv') for part in relative.parts):
            continue
        if path.name.startswith(('test_', 'tests_', 'run_')) or path.name == 'tests.py':
            continue
        sources[module_name(path)] = path
    sources[module_name(ROOT / new_api)] = ROOT / new_api
    trees = {name: ast.parse(path.read_text(encoding='utf-8-sig')) for name, path in sources.items()}
    prior = dict(trees)
    for relative, source in original.items():
        prior[module_name(ROOT / relative)] = ast.parse(source)
    closure_prior = dict(trees)
    for relative, source in closure['original'].items():
        name = module_name(ROOT / relative)
        if name in sources:
            closure_prior[name] = ast.parse(source)
    graphs = {}
    closure_graphs = {}
    print('Comparing import edges and strongly connected components', flush=True)
    for label, deferred in [('top_level', False), ('including_deferred', True)]:
        old_sources = {name: path for name, path in sources.items() if path != ROOT / new_api}
        old = {name: import_edges(prior[name], name, path.name == '__init__.py', old_sources, deferred) for name, path in old_sources.items()}
        new = {name: import_edges(trees[name], name, path.name == '__init__.py', sources, deferred) for name, path in sources.items()}
        old_cycles, new_cycles = components(old), components(new)
        additions = [(name, target) for name in new for target in new[name] - old.get(name, set())]
        graphs[label] = dict(modules=len(sources), before_cycles=len(old_cycles), after_cycles=len(new_cycles),
            added_edges=additions,
            expanded_components=[sorted(group) for group in new_cycles if not any(group <= previous for previous in old_cycles)],
            added_cycle_edges=[edge for edge in additions if any(set(edge) <= group for group in new_cycles)],
            before_largest=max(map(len, old_cycles), default=0),
            after_largest=max(map(len, new_cycles), default=0),
            response_cache_in_cycle=any('learner_api.response_cache' in group for group in new_cycles))
        # Compare against the actual start of 3D.2.1 as well as pre-3D.2.
        # This records the repaired 451 -> 450 expansion without conflating
        # the older 450-module technical-debt baseline with this turn's input.
        closure_old = {name: import_edges(closure_prior[name], name, path.name == '__init__.py', old_sources, deferred)
                       for name, path in old_sources.items()}
        closure_cycles = components(closure_old)
        closure_graphs[label] = dict(
            before_cycles=len(closure_cycles), after_cycles=len(new_cycles),
            before_largest=max(map(len, closure_cycles), default=0),
            after_largest=max(map(len, new_cycles), default=0),
            response_cache_before_in_cycle=any('learner_api.response_cache' in group for group in closure_cycles),
            response_cache_after_in_cycle=any('learner_api.response_cache' in group for group in new_cycles),
            expanded_components=[sorted(group) for group in new_cycles if not any(group <= previous for previous in closure_cycles)])
    # New cross-context edges must use the explicitly approved public boundary.
    for source, target in graphs['including_deferred']['added_edges']:
        if source.startswith(('learner_api.', 'coach_api.')) and target.startswith('curriculum_api.'):
            assert target in ('curriculum_api.delivery_calendar', 'curriculum_api.catalogue.api.cache_generation'), (source, target)
    # The additional production scope is exactly the narrow API and two existing
    # callers. Keep cache state, transaction rules and all other functions intact.
    for relative, name in [('backend/learner_api/response_cache.py', '_key'),
                           ('backend/curriculum_api/delivery_calendar.py', 'calendar_read_generation')]:
        old, new = ast.parse(closure['original'][relative]), ast.parse((ROOT / relative).read_text(encoding='utf-8-sig'))
        assert len(old.body) == len(new.body)
        assert all(ast.dump(a) == ast.dump(b) or getattr(a, 'name', None) == name for a,b in zip(old.body,new.body))
    manifest = json.loads((HERE / 'calendar_3d2_manifest.json').read_text())
    print('Checking snapshots, Git fingerprints and diff whitespace', flush=True)
    assert len(manifest['snapshot_sha256']) == 69
    assert all(digest(ROOT / relative) == expected for relative, expected in manifest['snapshot_sha256'].items())
    head = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()
    index = subprocess.check_output(['git', 'rev-parse', '--git-path', 'index'], cwd=ROOT, text=True).strip()
    assert head == baseline['head']
    assert digest(ROOT / index) == baseline['index']
    assert digest(ROOT / 'backend/.env') == baseline['env']
    check = subprocess.run(['git', 'diff', '--check'], cwd=ROOT, capture_output=True, text=True)
    report = dict(changed_existing_files=changed, closure_changed_files=closure_changes + [new_api], syntax_files=len(files), graphs=graphs,
        closure_graphs=closure_graphs,
        snapshots_preserved=69, head_unchanged=True, index_unchanged=True, env_unchanged=True,
        production_scope_pass=True, diff_check_exit=check.returncode, diff_check=check.stdout+check.stderr)
    (HERE / 'calendar_3d21_source_verification.json').write_text(json.dumps(report, indent=2)+'\n')
    print(json.dumps({k:v for k,v in report.items() if k!='graphs'}, indent=2))
    for label, graph in graphs.items():
        print(label, json.dumps(graph, indent=2))
    print('3D.2.1 graph comparison', json.dumps(closure_graphs, indent=2))
    # Existing internal cycle edges remain reported debt. Acceptance is no new
    # SCC, no expansion of an old SCC, and response_cache outside every SCC.
    return int(check.returncode != 0 or any(graph['expanded_components'] or graph['response_cache_in_cycle'] for graph in graphs.values())
               or any(graph['expanded_components'] or graph['response_cache_after_in_cycle'] for graph in closure_graphs.values()))


def study_closure():
    """Current-turn scope, graph and exact unchanged frontend bundle evidence."""
    import io
    import tarfile
    baseline = json.loads((HERE / 'calendar_3d22_baseline.json').read_text())
    allowed = set(baseline['original'])
    changed = []
    for index, (name, expected) in enumerate(baseline['sha256'].items()):
        if index % 1000 == 0:
            print('Study closure fingerprint', index, flush=True)
        if not (ROOT / name).is_file() or digest(ROOT / name) != expected:
            changed.append(name)
    assert set(changed) <= allowed, changed
    assert not any('/tests/' not in name and '/phase1f_tests/' not in name for name in changed), changed
    fixture = ROOT / 'backend/curriculum_api/catalogue/tests/study_weeks_fixture.py'
    for path in [ROOT / name for name in changed if name.endswith('.py')] + [fixture]:
        compile(path.read_text(encoding='utf-8-sig'), str(path), 'exec')
    sources = {}
    for relative in baseline['sha256']:
        if not relative.startswith('backend/') or not relative.endswith('.py'):
            continue
        path = ROOT / relative
        if any(part in ('tests','tests_support','fixtures','parity','migrations','phase1f_tests','__pycache__','.venv','venv') for part in path.parts):
            continue
        if path.name.startswith(('test_','tests_','run_')) or path.name == 'tests.py':
            continue
        sources[module_name(path)] = path
    trees = {name: ast.parse(path.read_text(encoding='utf-8-sig')) for name,path in sources.items()}
    graphs = {}
    for label, deferred in [('top_level',False),('including_deferred',True)]:
        graph = {name: import_edges(trees[name],name,path.name=='__init__.py',sources,deferred) for name,path in sources.items()}
        cycles = components(graph)
        graphs[label] = dict(modules=len(sources),cycles=len(cycles),largest=max(map(len,cycles),default=0),
                            response_cache_in_cycle=any('learner_api.response_cache' in c for c in cycles))
    assert graphs['including_deferred']['largest'] <= 450
    assert not graphs['including_deferred']['response_cache_in_cycle']
    # All runtime source fingerprints are unchanged, so every edge/SCC is
    # identical to the accepted 3D.2.1 graph, not just its maximum size.
    assert all(digest(path) == baseline['sha256'][path.relative_to(ROOT).as_posix()] for path in sources.values())
    frontend = json.loads((HERE / 'calendar_3d2_frontend_manifest.json').read_text())
    front_tree = ast.parse((HERE / 'run_calendar_3d2_frontend.py').read_text())
    main_node = next(node for node in front_tree.body if isinstance(node,ast.FunctionDef) and node.name=='main')
    payload_node = next(node for node in main_node.body if isinstance(node,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='payload' for t in node.targets))
    archive_node = next(node for node in main_node.body if isinstance(node,ast.With))
    env = dict(io=io,tarfile=tarfile,ROOT=ROOT/'frontend')
    exec(compile(ast.Module(body=[payload_node,archive_node],type_ignores=[]),'<exact frontend bundle construction>','exec'),env)
    bundle_hash = hashlib.sha256(env['payload'].getvalue()).hexdigest()
    assert bundle_hash == frontend['bundle_sha256'], 'Frontend input bundle changed'
    manifest = json.loads((HERE / 'calendar_3d21_manifest.json').read_text())
    assert len(manifest['snapshot_sha256']) == 69
    assert all(digest(ROOT/name)==h for name,h in manifest['snapshot_sha256'].items())
    assert subprocess.check_output(['git','branch','--show-current'],cwd=ROOT,text=True).strip()==baseline['branch']
    assert subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip()==baseline['head']
    index = subprocess.check_output(['git','rev-parse','--git-path','index'],cwd=ROOT,text=True).strip()
    assert digest(ROOT/index)==baseline['index']
    assert all(digest(ROOT/name)==h for name,h in baseline['env'].items())
    check = subprocess.run(['git','diff','--check'],cwd=ROOT,capture_output=True,text=True)
    report = dict(changed_files=changed,new_fixture=fixture.relative_to(ROOT).as_posix(),production_unchanged=True,
                  graphs=graphs,graph_edges_unchanged=True,frontend_bundle_sha256=bundle_hash,frontend_evidence_reused=True,
                  snapshots_preserved=69,branch_head_index_env_preserved=True,diff_check_exit=check.returncode,
                  diff_check=check.stdout+check.stderr)
    (HERE/'calendar_3d22_source_verification.json').write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps(report,indent=2),flush=True)
    return check.returncode


if __name__ == '__main__':
    raise SystemExit(main())
