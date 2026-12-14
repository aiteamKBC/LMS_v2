"""Narrow CODE-02B source deltas, backed by the behavioral suites in the ledger.

Frozen legacy snapshots stay intact. Unlisted differences still fail. This
helper reads source only and never imports application settings or opens a DB.
"""
import ast
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
LEDGER = json.loads(Path(__file__).with_name('reconciled_contracts.json').read_text(encoding='utf-8'))


def raw_tree(path):
    return ast.parse(Path(path).read_text(encoding='utf-8-sig'))


def resolve(path, name, seen=()):
    path = Path(path).resolve()
    key = (path, name)
    assert key not in seen, key
    tree = raw_tree(path)
    definitions = [n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.ClassDef)) and n.name == name]
    if definitions:
        assert len(definitions) == 1
        return path, definitions[0]
    for node in tree.body:
        if not isinstance(node, ast.ImportFrom):
            continue
        for alias in node.names:
            if (alias.asname or alias.name) != name:
                continue
            base = path.parent
            if node.level:
                for _ in range(node.level - 1):
                    base = base.parent
                owner = base.joinpath(*(node.module or '').split('.')).with_suffix('.py')
            else:
                owner = ROOT.parent.joinpath(*(node.module or '').split('.')).with_suffix('.py')
            return resolve(owner, alias.name, (*seen, key))
    raise AssertionError(f'No active definition or explicit export: {path.name}:{name}')


def fingerprint(node):
    return hashlib.sha256(ast.dump(node).encode()).hexdigest()


def reviewed(test, key, current, *, owner=None):
    """Require an individually reviewed delta, never accept arbitrary drift."""
    entry = LEDGER.get(key)
    if entry is None:
        return False
    test.assertTrue(entry['reason'])
    test.assertTrue(entry['coverage'])
    test.assertEqual(fingerprint(current), entry['sha256'], key)
    if owner is not None:
        test.assertEqual(owner.relative_to(ROOT.resolve()).as_posix(), entry['owner'], key)
        imports = ast.Module(body=[n for n in raw_tree(owner).body
                                   if isinstance(n, (ast.Import, ast.ImportFrom))], type_ignores=[])
        test.assertEqual(fingerprint(imports), entry['import_bindings_sha256'], key)
    return True


def public_arguments(node, original):
    """Hide only injected keyword ports; preserve all historical public args."""
    import copy
    args = copy.deepcopy(node.args)
    public = {a.arg for a in original.args.kwonlyargs}
    pairs = [(a, d) for a, d in zip(args.kwonlyargs, args.kw_defaults) if a.arg in public]
    args.kwonlyargs = [a for a, _ in pairs]
    args.kw_defaults = [d for _, d in pairs]
    return args
