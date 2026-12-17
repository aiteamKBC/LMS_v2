"""Static extraction contracts: no Django import, database or provider execution."""
import ast
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import unittest
from curriculum_api.catalogue.tests.parity.reconciled_contracts import reviewed, resolve, public_arguments

import importlib.util as _read_dependencies_util
_read_dependencies_spec = _read_dependencies_util.spec_from_file_location('read_dependencies_oracle', Path(__file__).with_name('read_dependencies_oracle.py'))
_read_dependencies = _read_dependencies_util.module_from_spec(_read_dependencies_spec)
_read_dependencies_spec.loader.exec_module(_read_dependencies)

ROOT = Path(__file__).resolve().parents[3]
DATA = (ROOT / 'catalogue/tests/fixtures/legacy_snapshots/prebatch03_snapshot.json').read_bytes().replace(b'\r\n', b'\n')
assert hashlib.sha256(DATA).hexdigest() == 'df45c28e0d47de2e705afacfd39c9eb2b2a3c56ceec04e163271b2eba1afe19c'
SNAPSHOT = json.loads(DATA)


def function(path, name):
    return next(n for n in _read_dependencies.source_tree(path).body
                if isinstance(n, ast.FunctionDef) and n.name == name)


class CatalogueBoundaryTests(unittest.TestCase):
    def test_bodies_preserved_except_explicit_dependency_references(self):
        for key, entry in SNAPSHOT.items():
            with self.subTest(function=key):
                original = ast.parse(entry['source']).body[0]
                if original.name == 'resolve_authoring_catalogue_id':
                    # Dev 01d75a87c retires name-based delivery aliases. Retain
                    # exact-ID matching/ranking; runtime compatibility tests
                    # reject a same-named module and accept its saved FK.
                    branch = next(n for n in original.body if isinstance(n, ast.If)
                        and ast.unparse(n.test) == "ident.startswith('training-module-')")
                    row_branch = next(n for n in branch.body if isinstance(n, ast.If))
                    removed = []
                    for node in list(row_branch.body):
                        if isinstance(node, ast.Try) or (isinstance(node, ast.Assign)
                            and isinstance(node.targets[0], ast.Name)
                            and node.targets[0].id in {'cohort_identity', 'group_identity', 'delivery_signature'}):
                            removed.append(node)
                            row_branch.body.remove(node)
                    self.assertEqual(len(removed), 4)
                    loop = next(n for n in row_branch.body if isinstance(n, ast.For))
                    self.assertEqual(ast.unparse(loop.body[-1].test),
                        'delivery_signature and authoring_summary_delivery_signature(summary) == delivery_signature')
                    loop.body.pop()
                    matched = loop.body[-1]
                    self.assertIsInstance(matched.body[-1], ast.Continue)
                    matched.body.pop()
                path = ROOT.parent.joinpath(*entry['module'].split('.')).with_suffix('.py')
                actual = deepcopy(function(path, original.name))
                if original.name == 'build_programme_list':
                    self.assertTrue(reviewed(self, 'boundary:build_programme_list', actual))
                    continue
                attrs = set(entry['view_attrs'])
                class RestoreReferences(ast.NodeTransformer):
                    def visit_Name(self, node):
                        if node.id in attrs and isinstance(node.ctx, ast.Load):
                            return ast.copy_location(ast.Attribute(
                                value=ast.Name(id='views', ctx=ast.Load()), attr=node.id, ctx=ast.Load()), node)
                        return node
                actual = RestoreReferences().visit(actual)
                self.assertEqual([ast.dump(n) for n in original.body], [ast.dump(n) for n in actual.body])

    def test_wrapper_signatures_and_bindings(self):
        for key, entry in SNAPSHOT.items():
            filename, name = key.split(':')
            with self.subTest(function=key):
                original = ast.parse(entry['source']).body[0]
                owner, wrapper = resolve(ROOT / 'views.py', name)
                self.assertEqual(ast.dump(public_arguments(wrapper, original)), ast.dump(original.args))
                self.assertTrue(reviewed(self, 'boundary-export:' + name, wrapper, owner=owner))
                self.assertIn('/catalogue/', owner.as_posix())

    def test_no_outward_import_edges(self):
        for module in {e['module'] for e in SNAPSHOT.values()}:
            path = ROOT.parent.joinpath(*module.split('.')).with_suffix('.py')
            tree = _read_dependencies.source_tree(path)
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom):
                    self.assertEqual(node.level, 0)
                    self.assertEqual(node.module, 'collections')
                elif isinstance(node, ast.Import):
                    self.assertEqual([a.name for a in node.names], ['json'])
            # Only stdlib imports: there can be no return edge to the legacy adapters.

    def test_no_mutation_or_provider_capabilities_added(self):
        for module in {e['module'] for e in SNAPSHOT.values()}:
            path = ROOT.parent.joinpath(*module.split('.')).with_suffix('.py')
            tree = _read_dependencies.source_tree(path)
            imports = [ast.unparse(n) for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom))]
            self.assertFalse(any(word in value for value in imports
                                 for word in ('django', 'views', 'requests', 'httpx', 'graph', 'redis')))


if __name__ == '__main__':
    unittest.main()
