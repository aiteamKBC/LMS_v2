"""Reuse the reviewed isolated runner; preserve the original 235-case manifest."""
import ast
import copy
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run_calendar_3a as runner


def main():
    root = runner.run_import_smoke.BACKEND.parent
    original = json.loads(runner.MANIFEST.read_text(encoding='utf-8'))
    manifest = copy.deepcopy(original)
    manifest['results'] = {}
    manifest['runs'] = []
    manifest['baseline_test_count'] = sum(len(g['test_ids']) for g in original['groups'])
    assert manifest['baseline_test_count'] == 235
    for group in manifest['groups']:
        group['sha256'] = hashlib.sha256((root / group['path']).read_bytes()).hexdigest()
    for name, mode in [('test_calendar_selection_safety_no_db', 'db-free'), ('calendar_selection_safety_postgresql', 'postgresql')]:
        module = 'curriculum_api.catalogue.tests.' + name
        relative = 'backend/' + module.replace('.', '/') + '.py'
        path = root / relative
        tree = ast.parse(path.read_text(encoding='utf-8'))
        ids = [module + '.' + cls.name + '.' + method.name for cls in tree.body if isinstance(cls, ast.ClassDef)
               for method in cls.body if isinstance(method, ast.FunctionDef) and method.name.startswith('test_')]
        manifest['groups'].append(dict(key=name, path=relative, module=module, mode=mode,
            memberships=['selection_safety'], test_ids=ids, sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
    runner.MANIFEST = Path(__file__).with_name('calendar_selection_safety_manifest.json')
    if runner.MANIFEST.exists():
        previous = json.loads(runner.MANIFEST.read_text(encoding='utf-8'))
        manifest['runs'] = previous.get('runs', [])
        manifest['results'] = previous.get('results', {})
    runner.MANIFEST.write_text(json.dumps(manifest, indent=2)+'\n', encoding='utf-8')
    return runner.main()


if __name__ == '__main__':
    raise SystemExit(main())
