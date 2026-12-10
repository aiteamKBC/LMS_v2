"""Resolve concrete public function re-exports without initializing the app."""
import ast
import importlib.util
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[4]


def public_function(path, name, seen=None):
    path = Path(path)
    seen = set() if seen is None else seen
    key = (path, name)
    if key in seen:
        raise AssertionError(f'Cyclic public export: {key}')
    seen.add(key)
    package = '.'.join(path.relative_to(BACKEND).parts[:-1])
    for node in reversed(ast.parse(path.read_text(encoding='utf-8-sig')).body):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
            return node
        if isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if (alias.asname or alias.name) == name:
                    module = importlib.util.resolve_name('.' * node.level + (node.module or ''), package) if node.level else node.module
                    return public_function(BACKEND.joinpath(*module.split('.')).with_suffix('.py'), alias.name, seen)
    raise AssertionError(f'Missing public function: {path}:{name}')
