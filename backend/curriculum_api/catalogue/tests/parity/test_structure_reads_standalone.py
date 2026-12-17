"""Source and dependency contracts for the structure read boundary; no Django."""
import ast
from copy import deepcopy
from functools import lru_cache
import json
from pathlib import Path
import unittest

import importlib.util as _read_dependencies_util
_read_dependencies_spec = _read_dependencies_util.spec_from_file_location('read_dependencies_oracle', Path(__file__).with_name('read_dependencies_oracle.py'))
_read_dependencies = _read_dependencies_util.module_from_spec(_read_dependencies_spec)
_read_dependencies_spec.loader.exec_module(_read_dependencies)

ROOT = Path(__file__).resolve().parents[2]
SNAPSHOT = json.loads((ROOT / 'tests/fixtures/legacy_snapshots/structure_reads_snapshot.json').read_text(encoding='utf-8'))


@lru_cache(None)
def tree(path):
    return _read_dependencies.source_tree(path)


def function(path, name):
    return next(n for n in tree(path).body if isinstance(n, ast.FunctionDef) and n.name == name)


def without_type_filter(new, old):
    """The reader minus its opt-in ``types`` filter (Sessions tab, 2026-12-01).

    With ``types`` empty the statements and parameters are the original ones;
    removing the filter's own lines must give back the frozen body exactly.
    """
    new.args.args = [a for a in new.args.args if a.arg != 'types']
    new.args.defaults = old.args.defaults
    new.body[0] = old.body[0]

    class Strip(ast.NodeTransformer):
        def visit_If(self, n):
            if isinstance(n.test, ast.Name) and n.test.id == 'types':
                return None
            return self.generic_visit(n)

        def visit_Assign(self, n):
            if any(isinstance(t, ast.Name) and t.id == 'where_params' for t in n.targets):
                return None
            return self.generic_visit(n)

        def visit_Starred(self, n):
            if isinstance(n.value, ast.Name) and n.value.id == 'where_params':
                return ast.Starred(value=ast.Name(id='ids', ctx=ast.Load()), ctx=ast.Load())
            return self.generic_visit(n)

        def visit_Name(self, n):
            if n.id == 'where_params':
                return ast.parse('list(ids)', mode='eval').body
            return n

    return ast.fix_missing_locations(Strip().visit(new))


FULL_READ_FILTER_NAMES = {'types', 'wanted', 'component_ids'}


def without_full_read_filters(new, old):
    """The paged full reader minus its opt-in ``types``/``component_ids``
    narrowing (PERF-02A, 2026-12-14).

    With both empty the call, its memo key and the statement are the original
    ones; removing the filters' own lines must give back the frozen body exactly.
    """
    new.args.args = [a for a in new.args.args if a.arg not in FULL_READ_FILTER_NAMES]
    new.args.defaults = old.args.defaults
    docstring = lambda body: bool(body) and isinstance(body[0], ast.Expr) and isinstance(getattr(body[0], 'value', None), ast.Constant)
    if docstring(new.body) and docstring(old.body):
        new.body[0] = old.body[0]

    def filter_names(node):
        return {n.id for n in ast.walk(node) if isinstance(n, ast.Name)}

    class Strip(ast.NodeTransformer):
        def visit_Assign(self, n):
            if all(isinstance(t, ast.Name) and t.id in FULL_READ_FILTER_NAMES for t in n.targets):
                return None
            return self.generic_visit(n)

        def visit_If(self, n):
            names = filter_names(n.test)
            if names and names <= FULL_READ_FILTER_NAMES:
                # ``if not types and not wanted:`` guards the unfiltered call:
                # keep its body. Any other filter-only test is a filter's own block.
                negated = isinstance(n.test, ast.BoolOp) or isinstance(n.test, ast.UnaryOp)
                return [self.visit(s) for s in n.body] if negated else None
            return self.generic_visit(n)

        def visit_Return(self, n):
            call = n.value
            if isinstance(call, ast.Call) and any(
                    isinstance(a, ast.Name) and a.id in FULL_READ_FILTER_NAMES for a in call.args):
                return None
            return self.generic_visit(n)

    return ast.fix_missing_locations(Strip().visit(new))


class StructureReadContracts(unittest.TestCase):
    def test_five_bodies_preserve_original_sql_and_payloads(self):
        self.assertEqual(len(SNAPSHOT), 5)
        for key, entry in SNAPSHOT.items():
            with self.subTest(function=key):
                name = key
                old = ast.parse(entry['source']).body[0]
                new = deepcopy(function(ROOT.parent.parent.joinpath(*entry['module'].split('.')).with_suffix('.py'), name))
                aliases = dict(entry['attrs'])
                class Restore(ast.NodeTransformer):
                    def visit_Name(self, n):
                        return ast.parse(aliases[n.id], mode='eval').body if n.id in aliases else n
                    def visit_Call(self, n):
                        if isinstance(n.func, ast.Name) and n.func.id == 'database_vendor':
                            return ast.parse('connection.vendor', mode='eval').body
                        if isinstance(n.func, ast.Name) and n.func.id == 'calendar_unavailable_type':
                            return ast.Name(id='CalendarUnavailable', ctx=ast.Load())
                        return self.generic_visit(n)
                class RemoveLocalImport(ast.NodeTransformer):
                    def visit_ImportFrom(self, n):
                        return None
                new = Restore().visit(new)
                if key == 'live_component_rows_without_content':
                    new = without_type_filter(new, old)
                if key in ('live_component_rows_paged', '_live_component_rows_paged'):
                    new = without_full_read_filters(new, old)
                old = RemoveLocalImport().visit(old)
                self.assertEqual([ast.dump(n) for n in old.body], [ast.dump(n) for n in new.body])

    def test_legacy_signatures_forward_exact_arguments_and_read_capabilities(self):
        for key, entry in SNAPSHOT.items():
            name = key
            wrapper = function(ROOT.parent / 'views.py', name)
            old = ast.parse(entry['source']).body[0]
            self.assertEqual(ast.dump(wrapper.args), ast.dump(old.args))
            self.assertEqual([ast.unparse(n) for n in wrapper.decorator_list], entry['decorators'])
            imports = [n for n in wrapper.body if isinstance(n, ast.ImportFrom)]
            self.assertEqual('curriculum_api.' + imports[-1].module, entry['module'])
            call = wrapper.body[-1].value
            self.assertEqual([ast.unparse(a) for a in call.args], [a.arg for a in old.args.args])
            keywords = {k.arg: ast.unparse(k.value) for k in call.keywords}
            for dep in entry['deps'] + [a.arg for a in old.args.kwonlyargs]:
                expected = ast.unparse(ast.parse(entry['bindings'].get(dep, dep), mode='eval').body)
                self.assertEqual(keywords[dep], expected)

    def test_leaf_modules_do_not_import_legacy_or_infrastructure(self):
        for module in {e['module'] for e in SNAPSHOT.values()}:
            path = ROOT.parent.parent.joinpath(*module.split('.')).with_suffix('.py')
            for n in ast.walk(tree(path)):
                self.assertNotIsInstance(n, ast.Import)
                if isinstance(n, ast.ImportFrom):
                    self.assertEqual((n.level, n.module), (0, 'collections'))
                    self.assertEqual([a.name for a in n.names], ['defaultdict'])

    def test_wiring_keeps_legacy_scope_and_narrow_read_capabilities(self):
        for name in ('get_authoring_structure_payload', 'get_authoring_structure_payloads'):
            node = function(ROOT / 'application/structure_payloads.py', name)
            args = {a.arg for a in node.args.kwonlyargs}
            self.assertTrue({'lookup_free_course_prices', 'free_course_price_payload'} <= args)
            self.assertTrue({'views', 'connection', 'free_course_pricing', 'archive_state'}.isdisjoint(args))
        wrapper = function(ROOT.parent / 'views.py', 'get_authoring_structure_payloads')
        self.assertEqual([n.name for n in wrapper.body if isinstance(n, ast.FunctionDef)],
                         ['calendar_unavailable_type', 'display_cohort_holidays'])
        reader = function(ROOT / 'infrastructure/component_reads.py', 'live_component_rows_without_content')
        args = {a.arg for a in reader.args.kwonlyargs}
        self.assertTrue({'open_cursor', 'database_vendor', 'archive_live_sql'} <= args)
        self.assertNotIn('connection', args)


if __name__ == '__main__':
    unittest.main()
