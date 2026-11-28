"""Static final gate: standard library only; never import or initialize the LMS.

Only the JSON report is written. Source files, Git state and environment files
are read without modifying them. Import graphs include function-local imports.
"""
import ast
import base64
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from datetime import datetime, timezone


ROOT = Path(__file__).resolve().parents[3]
HERE = Path(__file__).resolve().parent
OUTPUT = HERE / 'accelerated_completion_source_report.json'
EXCLUDED = {'tests', 'tests_support', 'fixtures', 'parity', 'migrations',
            'phase1f_tests', '__pycache__', '.venv', 'venv'}


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def git(*args):
    return subprocess.check_output(['git', *args], cwd=ROOT).decode('utf-8').strip()


def graph_helpers():
    """Execute only the reviewed AST helpers, not their script entry point."""
    path = HERE / 'check_calendar_3d2_source.py'
    tree = ast.parse(path.read_text(encoding='utf-8-sig'))
    names = {'module_name', 'import_edges', 'components'}
    nodes = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in names]
    assert {node.name for node in nodes} == names
    namespace = {'ast': ast, 'ROOT': ROOT}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(path), 'exec'), namespace)
    return tuple(namespace[name] for name in ('module_name', 'import_edges', 'components'))


def runtime_path(relative):
    path = Path(relative)
    return (relative.startswith('backend/') and path.suffix == '.py'
            and not any(part in EXCLUDED for part in path.parts)
            and not path.name.startswith(('test_', 'tests_', 'run_')) and path.name != 'tests.py')


def method_map(text):
    tree = ast.parse(text)
    cls = next(node for node in tree.body if isinstance(node, ast.ClassDef)
               and node.name == 'StudyWeekPersistenceTests')
    return {node.name: ast.dump(node, include_attributes=False) for node in cls.body
            if isinstance(node, ast.FunctionDef) and node.name.startswith('test_')}


def main():
    baseline = json.loads((HERE / 'accelerated_completion_baseline.json').read_text())
    calendar = json.loads((HERE / 'accelerated_calendar_inventory.json').read_text())
    explorer = json.loads((HERE / 'accelerated_explorer_inventory.json').read_text())
    report = {'captured_at_utc': datetime.now(timezone.utc).isoformat(), 'checks': {}, 'errors': []}

    def check(name, condition, details=None):
        report['checks'][name] = {'pass': bool(condition), 'details': details}
        if not condition:
            report['errors'].append(name)

    # Task-start preimages take precedence over any later phase inventory copy.
    original = {name: entry['original'] for name, entry in calendar.items()
                if entry.get('original') is not None}
    for entry in explorer['files']:
        if entry.get('preimage_base64') is not None:
            original[entry['path']] = base64.b64decode(entry['preimage_base64']).decode('utf-8-sig')
    original.update(baseline['original'])
    owned = set(baseline['original']) | set(calendar) | {entry['path'] for entry in explorer['files']}
    owned.add('backend/phase1f_tests/image/check_accelerated_completion.py')
    extensions = {Path(name).suffix for name in baseline['sha256']}
    files = subprocess.check_output(['git', 'ls-files', '--cached', '--others', '--exclude-standard', '-z'], cwd=ROOT)
    current = {name for name in files.decode('utf-8').split('\0')
               if name and (ROOT / name).is_file() and Path(name).suffix in extensions}
    changed, missing, hashes = [], [], {}
    for index, (name, expected) in enumerate(baseline['sha256'].items()):
        if index % 1000 == 0:
            print('Baseline fingerprints', index, '/', len(baseline['sha256']), flush=True)
        path = ROOT / name
        if not path.is_file():
            missing.append(name)
            continue
        hashes[name] = digest(path)
        if hashes[name] != expected:
            changed.append(name)
    check('all_baseline_files_preserved', not missing, missing)
    check('existing_changes_owned', set(changed) <= owned, sorted(set(changed) - owned))
    report['baseline_file_count'] = len(baseline['sha256'])
    report['changed_existing_files'] = sorted(changed)
    new = sorted(current - set(baseline['sha256']))
    # New evidence is confined to this task's named image-directory artifacts.
    def artifact(name):
        path = Path(name)
        return (path.parent.as_posix() == 'backend/phase1f_tests/image'
                and path.name.startswith('accelerated_') and path.suffix in {'.json', '.md'})
    unexpected_new = [name for name in new if name not in owned and not artifact(name)]
    check('new_source_files_owned', not unexpected_new, unexpected_new)
    report['new_files_sha256'] = {name: digest(ROOT / name) for name in new if ROOT / name != OUTPUT}
    report['changed_files_sha256'] = {name: hashes[name] for name in changed}
    report['owned_files_sha256'] = {name: digest(ROOT / name) for name in sorted(owned) if (ROOT / name).is_file()}

    check('branch_preserved', git('branch', '--show-current') == baseline['branch'], baseline['branch'])
    check('head_preserved', git('rev-parse', 'HEAD') == baseline['head'], baseline['head'])
    index_path = Path(git('rev-parse', '--git-path', 'index'))
    if not index_path.is_absolute():
        index_path = ROOT / index_path
    check('index_preserved', digest(index_path) == baseline['index'])
    check('env_preserved', all(digest(ROOT / name) == expected for name, expected in baseline['env'].items()))
    snapshots = baseline['snapshot_sha256']
    snapshot_failures = [name for name, expected in snapshots.items()
                         if not (ROOT / name).is_file() or digest(ROOT / name) != expected]
    check('historical_snapshots_preserved', len(snapshots) == 69 and not snapshot_failures,
          {'count': len(snapshots), 'failures': snapshot_failures})

    python_files = sorted(name for name in set(changed) | set(new) if name.endswith('.py'))
    syntax_errors = []
    for name in python_files:
        try:
            compile((ROOT / name).read_text(encoding='utf-8-sig'), name, 'exec')
        except SyntaxError as exc:
            syntax_errors.append({'file': name, 'line': exc.lineno, 'message': exc.msg})
    check('python_syntax', not syntax_errors, {'files': python_files, 'errors': syntax_errors})
    study = 'backend/curriculum_api/catalogue/tests/tests_study_weeks.py'
    old_methods, new_methods = method_map(original[study]), method_map((ROOT / study).read_text(encoding='utf-8-sig'))
    changed_methods = [name for name, body in old_methods.items() if new_methods.get(name) != body]
    additions = sorted(set(new_methods) - set(old_methods))
    check('historical_studyweeks_bodies_unchanged', len(old_methods) == 24 and not changed_methods,
          {'original_count': len(old_methods), 'changed_or_missing': changed_methods})
    check('two_supported_studyweeks_cases_added', len(additions) == 2, additions)

    print('Building complete backend import graph', flush=True)
    module_name, import_edges, components = graph_helpers()
    source_paths = {module_name(ROOT / name): ROOT / name for name in current if runtime_path(name)}
    trees, prior = {}, {}
    for name, path in source_paths.items():
        text = path.read_text(encoding='utf-8-sig')
        trees[name] = ast.parse(text)
        prior[name] = ast.parse(original.get(path.relative_to(ROOT).as_posix(), text))
    baseline_names = {name: path for name, path in source_paths.items()
                      if path.relative_to(ROOT).as_posix() in baseline['sha256']}
    graphs = {}
    for label, deferred in [('top_level', False), ('including_deferred', True)]:
        old = {name: import_edges(prior[name], name, path.name == '__init__.py', baseline_names, deferred)
               for name, path in baseline_names.items()}
        new_graph = {name: import_edges(trees[name], name, path.name == '__init__.py', source_paths, deferred)
                     for name, path in source_paths.items()}
        old_scc, new_scc = components(old), components(new_graph)
        added = sorted((name, target) for name in new_graph for target in new_graph[name] - old.get(name, set()))
        expanded = [sorted(group) for group in new_scc if not any(group <= before for before in old_scc)]
        graphs[label] = {'modules_before': len(old), 'modules_after': len(new_graph),
                         'cycles_before': len(old_scc), 'cycles_after': len(new_scc),
                         'largest_before': max(map(len, old_scc), default=0),
                         'largest_after': max(map(len, new_scc), default=0),
                         'new_or_expanded_components': expanded, 'added_edges': added,
                         'added_edges_inside_existing_component': [edge for edge in added if any(set(edge) <= group for group in old_scc)],
                         'response_cache_in_cycle': any('learner_api.response_cache' in group for group in new_scc)}
        check(label + '_no_cycle_expansion', not expanded and graphs[label]['largest_after'] <= 450
              and not graphs[label]['response_cache_in_cycle'])
    report['graphs'] = graphs

    # Review all reachable imports from changed Domain files, including deferred imports.
    domain_roots = [module_name(ROOT / name) for name in changed + new
                    if runtime_path(name) and '/domain/' in name]
    seen, pending, forbidden = set(), list(domain_roots), []
    while pending:
        name = pending.pop()
        if name in seen:
            continue
        seen.add(name)
        tree, path = trees[name], source_paths[name]
        local = import_edges(tree, name, path.name == '__init__.py', source_paths, True)
        for target in local:
            if '.domain.' not in target and not target.endswith('.domain'):
                forbidden.append([name, target])
            else:
                pending.append(target)
        for node in ast.walk(tree):
            absolute = [alias.name for alias in node.names] if isinstance(node, ast.Import) else (
                [node.module] if isinstance(node, ast.ImportFrom) and not node.level and node.module else [])
            for target in absolute:
                if target not in source_paths and target.split('.')[0] not in sys.stdlib_module_names:
                    forbidden.append([name, target])
    check('changed_domain_imports_pure', not forbidden, {'closure': sorted(seen), 'forbidden': forbidden})
    diff = subprocess.run(['git', 'diff', '--check'], cwd=ROOT, capture_output=True, text=True, encoding='utf-8', errors='replace')
    diagnostic = diff.stdout + diff.stderr
    check('git_diff_check', diff.returncode == 0,
          {'exit_code': diff.returncode, 'output': diagnostic[:6000], 'output_truncated': len(diagnostic) > 6000})
    report['scope_limitations'] = [
        'Static source verification does not prove runtime, HTTP, provider or database behavior.',
        'Import graph covers Python import statements, including deferred imports; dynamically constructed imports are not resolved.',
        'Existing 450-module component remains technical debt; internal edges are reported separately.',
        'New evidence artifacts are fingerprinted at this run; active test runners may subsequently update their outputs.',
    ]
    report['pass'] = not report['errors']
    OUTPUT.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({'pass': report['pass'], 'errors': report['errors'], 'baseline_files': len(baseline['sha256']),
                      'changed_existing_count': len(changed), 'new_files_count': len(new), 'graphs': graphs,
                      'report': OUTPUT.relative_to(ROOT).as_posix()}, indent=2))
    return int(not report['pass'])


if __name__ == '__main__':
    raise SystemExit(main())
