"""Frozen-source contracts for schema/KSB reads; no Django or database startup."""
import ast
import hashlib
import importlib
import json
from pathlib import Path
import sys
import unittest
from curriculum_api.catalogue.tests.parity.reconciled_contracts import reviewed, resolve, raw_tree, public_arguments

import importlib.util as _read_dependencies_util
_read_dependencies_spec = _read_dependencies_util.spec_from_file_location('read_dependencies_oracle', Path(__file__).with_name('read_dependencies_oracle.py'))
_read_dependencies = _read_dependencies_util.module_from_spec(_read_dependencies_spec)
_read_dependencies_spec.loader.exec_module(_read_dependencies)

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT.parent))
RAW = (ROOT / 'catalogue/tests/fixtures/legacy_snapshots/schema_read_snapshot.json').read_bytes().replace(b'\r\n', b'\n')
assert hashlib.sha256(RAW).hexdigest() == '47f31c1395974e0a47c44347ab481d0a9b80cc20a61c2033cbda8f766ca0e7f7'
SNAPSHOT = json.loads(RAW)
RETIRED = {'legacy_read_columns', 'relation_sql', 'adapt_sql', '_sql_adapter',
           'adapted_reads', 'CurriculumSchemaCompatMiddleware'}


def tree(path):
    return _read_dependencies.source_tree(path)


def definitions(value):
    return {n.name: n for n in value.body if isinstance(n, (ast.FunctionDef, ast.ClassDef))}


class SchemaReadSourceContracts(unittest.TestCase):
    def test_actual_owned_bodies_match_reviewed_originals(self):
        for key, entry in SNAPSHOT['entries'].items():
            name = key.split(':')[1]
            if name in RETIRED:
                self.assertNotIn(name, definitions(raw_tree(ROOT / 'schema_compat.py')))
                continue
            source = entry['source']
            for old, new in entry['replacements']:
                self.assertIn(old, source)
                source = source.replace(old, new)
            old = ast.parse(source).body[0]
            current = definitions(tree(ROOT / ('catalogue/infrastructure/' + entry['owner'] + '.py')))[name]
            if reviewed(self, 'schema:' + key, current):
                continue
            self.assertEqual([ast.dump(n) for n in current.body], [ast.dump(n) for n in old.body], key)
            self.assertEqual([a.arg for a in current.args.kwonlyargs][len(old.args.kwonlyargs):], entry['dependencies'])

    def test_legacy_signatures_and_explicit_owner_bindings(self):
        for key, entry in SNAPSHOT['entries'].items():
            filename, name = key.split(':')
            if name in RETIRED:
                with self.assertRaises(AssertionError):
                    resolve(ROOT / filename, name)
                continue
            old = ast.parse(entry['source']).body[0]
            if name == '_qualified':
                with self.assertRaises(AssertionError):
                    resolve(ROOT / filename, name)
                owner, current = resolve(ROOT / 'catalogue/infrastructure/schema_relations.py', name)
            else:
                owner, current = resolve(ROOT / filename, name)
            self.assertEqual(ast.dump(public_arguments(current, old)), ast.dump(old.args), key)
            self.assertTrue(reviewed(self, 'schema-export:' + key, current, owner=owner))

    def test_writer_and_middleware_definitions_are_unchanged(self):
        for filename, source in SNAPSHOT['files'].items():
            if source is None:
                continue
            for name, node in definitions(ast.parse(source)).items():
                if filename + ':' + name not in SNAPSHOT['entries']:
                    if name in RETIRED:
                        with self.assertRaises(AssertionError):
                            resolve(ROOT / filename, name)
                        continue
                    owner, current = resolve(ROOT / filename, name)
                    if not reviewed(self, 'writer:' + filename + ':' + name, current):
                        self.assertEqual(ast.dump(current), ast.dump(node), filename + ':' + name)

    def test_schema_shape_constants_are_the_original_values(self):
        current = tree(ROOT / 'catalogue/infrastructure/schema_contracts.py')
        originals = {n.targets[0].id: n for n in ast.parse(SNAPSHOT['files']['schema_compat.py']).body
                     if isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name)}
        for node in current.body:
            if isinstance(node, ast.Assign):
                if not reviewed(self, 'constant:' + node.targets[0].id, node):
                    self.assertEqual(ast.dump(node), ast.dump(originals[node.targets[0].id]))

    def test_new_owners_import_without_framework_or_legacy_dependencies(self):
        for owner in {entry['owner'] for entry in SNAPSHOT['entries'].values()}:
            if owner == 'sql_compatibility':
                self.assertFalse((ROOT / 'catalogue/infrastructure/sql_compatibility.py').exists())
                continue
            module = importlib.import_module('curriculum_api.catalogue.infrastructure.' + owner)
            module_tree = tree(Path(module.__file__))
            for node in ast.walk(module_tree):
                if isinstance(node, ast.ImportFrom):
                    self.assertIn((node.module, node.level), (('datetime', 0),
                        ('curriculum_api.catalogue.application.read_errors', 0),
                        ('curriculum_api.canonical_read_sql', 0),
                        ('curriculum_api.catalogue.infrastructure.schema_contracts', 0),
                        ('django.db', 0)))
                    if node.module == 'django.db':
                        # These are lazy runtime connections, not import-time IO.
                        self.assertNotIn(node, module_tree.body)
                self.assertNotIsInstance(node, ast.Import)
        self.assertNotIn('django', sys.modules)
        self.assertNotIn('curriculum_api.views', sys.modules)


if __name__ == '__main__':
    unittest.main()
