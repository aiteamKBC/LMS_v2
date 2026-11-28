"""Portable source gate: stdlib only; no environment/application initialization."""
import ast
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(HERE))
from check_accelerated_completion import graph_helpers, runtime_path


def main():
    profile = json.loads((HERE / 'architecture_acceptance_profile.json').read_text())
    report = {'at_utc': datetime.now(timezone.utc).isoformat(), 'checks': {}, 'errors': []}

    def check(name, passed, details=None):
        report['checks'][name] = {'pass': bool(passed), 'details': details}
        if not passed:
            report['errors'].append(name)

    paths = subprocess.check_output(['git', 'ls-files', '--cached', '--others', '--exclude-standard', '-z'], cwd=ROOT).decode().split('\0')
    paths = [path for path in paths if path and (ROOT / path).is_file()]
    module_name, import_edges, components = graph_helpers()
    sources = {module_name(ROOT / path): ROOT / path for path in paths if runtime_path(path)}
    trees = {name: ast.parse(path.read_text(encoding='utf-8-sig')) for name, path in sources.items()}
    check('runtime_python_syntax', True, len(trees))
    ids = [case for group in profile['backend_groups'] for case in group['test_ids']]
    check('unique_backend_selection', len(ids) == len(set(ids)) and len(ids) >= profile['baseline_backend_unique'], len(ids))
    excluded = {item['id'] for item in profile['exclusions']}
    check('excluded_cases_not_selected', not excluded.intersection(ids))
    invalid = []
    for group in profile['backend_groups']:
        path = ROOT / group['path']
        source = path.read_bytes()
        compile(source, str(path), 'exec')
        if hashlib.sha256(source).hexdigest() != group['sha256']:
            invalid.append(group['path'])
    check('selected_test_fingerprints', not invalid, invalid)
    changed = [name for name, digest in profile['snapshot_sha256'].items()
               if hashlib.sha256((ROOT / name).read_bytes()).hexdigest() != digest]
    check('historical_snapshots', not changed and len(profile['snapshot_sha256']) == 69, changed)
    for label, deferred in [('top_level', False), ('including_deferred', True)]:
        graph = {name: import_edges(trees[name], name, path.name == '__init__.py', sources, deferred)
                 for name, path in sources.items()}
        actual = components(graph)
        prior = [set(group) for group in profile['dependency_baseline'][label]]
        expanded = [sorted(group) for group in actual if not any(group <= previous for previous in prior)]
        details = dict(modules=len(graph), previous_components=len(prior), current_components=len(actual),
                       previous_largest=max(map(len, prior), default=0), current_largest=max(map(len, actual), default=0),
                       new_or_expanded=expanded)
        check(label + '_cycles', not expanded and len(actual) <= len(prior), details)
    forbidden = []
    pending = list(profile['domain_independence_modules'])
    seen = set()
    while pending:
        name = pending.pop()
        if name in seen:
            continue
        seen.add(name)
        tree = trees[name]
        for node in ast.walk(tree):
            imports = ([alias.name for alias in node.names] if isinstance(node, ast.Import)
                       else [node.module or ''] if isinstance(node, ast.ImportFrom) else [])
            if any(value.split('.')[0] in {'django', 'psycopg', 'psycopg2', 'requests', 'redis', 'sqlalchemy'} for value in imports):
                forbidden.append(name)
        targets = import_edges(tree, name, sources[name].name == '__init__.py', sources, True)
        forbidden.extend(target for target in targets if any(part in target.split('.') for part in ('infrastructure', 'api')))
        pending.extend(targets - seen)
    check('reviewed_domain_import_closure', not forbidden, {'modules': sorted(seen), 'forbidden': sorted(set(forbidden))})
    diff = subprocess.run(['git', 'diff', '--check'], cwd=ROOT, capture_output=True, text=True)
    check('git_diff_check', diff.returncode == 0, diff.stdout + diff.stderr)
    report['pass'] = not report['errors']
    report['limits'] = ['Static imports include function-local imports; arbitrary dynamic imports remain outside this graph.',
                        'Existing nine components/largest450 remain debt. This does not certify remote CI or deployment.']
    (HERE / 'release_blockers_static_verification.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(report, indent=2))
    return int(not report['pass'])


if __name__ == '__main__':
    raise SystemExit(main())
