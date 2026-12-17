"""Source of the coach views package for tests that read code instead of importing it.

``views.py`` is a compatibility facade: most of its code now lives in
``coach_api/<context>/{domain,application,infrastructure,api}/*.py``. Tests that
parse view source and pick definitions by name read this combined text, so they
find a definition wherever it lives. Each name is defined in exactly one file.
"""
import ast
from pathlib import Path

COACH_API = Path(__file__).resolve().parents[1]
LAYERS = ("domain", "application", "infrastructure", "api")


def _whole_module_files():
    """Files of whole modules that moved out of the coach_api root; they are not views source.

    Read from _moved_modules.py without importing it, so standalone tests can load this file by path.
    """
    tree = ast.parse((COACH_API / "_moved_modules.py").read_text(encoding="utf-8"))
    moved = next(
        ast.literal_eval(node.value) for node in tree.body
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", None) == "MOVED"
    )
    return {name.replace(".", "/") + ".py" for name in moved.values()}


_WHOLE_MODULE_FILES = _whole_module_files()


def coach_views_source_paths():
    paths = [COACH_API / "views.py"]
    for layer in LAYERS:
        paths.extend(
            path for path in sorted(COACH_API.glob(f"*/{layer}/*.py"))
            if path.relative_to(COACH_API.parent).as_posix() not in _WHOLE_MODULE_FILES
        )
    return paths


def coach_views_source(encoding="utf-8-sig"):
    return "\n\n".join(path.read_text(encoding=encoding) for path in coach_views_source_paths())
