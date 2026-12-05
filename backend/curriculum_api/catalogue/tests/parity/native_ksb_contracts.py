"""Account for the explicit native-KSB fix in historical source guards only.

No runtime test uses restored source. Both fingerprints and exact changed lines
are checked before reconstructing the pre-fix architecture snapshot.
"""
import ast
import hashlib
import json
from pathlib import Path

REFERENCE_PATH = Path(__file__).parents[1] / 'fixtures/native_ksb_preparation_fix.json'
REFERENCE = json.loads(REFERENCE_PATH.read_text(encoding='utf-8'))
CURRENT_FILE = 'catalogue/infrastructure/free_course_native_schema.py'


def original_imports(tree):
    """Undo only the reviewed import relocation for historical source hashes."""
    replacements = [
        ('from curriculum_api.catalogue.infrastructure.free_course_contract import COLUMNS\n'
         'from curriculum_api.catalogue.infrastructure.free_course_contract import NATIVE_VIEWS',
         'from .free_course_contract import COLUMNS, NATIVE_VIEWS'),
        ('from curriculum_api.catalogue.infrastructure.learning_relations import TABLES\n'
         'from curriculum_api.catalogue.infrastructure.learning_relations import REFERENCES\n'
         'from curriculum_api.catalogue.infrastructure.learning_relations import REFERENCE_VIEWS',
         'from .catalogue.infrastructure.learning_relations import TABLES, REFERENCES, REFERENCE_VIEWS'),
        ('from curriculum_api.catalogue.infrastructure.ksb_placement_reads import relation as ksb_placement_relation',
         'from .catalogue.infrastructure.ksb_placement_reads import relation as ksb_placement_relation'),
        ('from curriculum_api.learning_storage import reset', 'from .learning_storage import reset'),
    ]
    class Imports(ast.NodeTransformer):
        def generic_visit(self, node):
            node = super().generic_visit(node)
            for _, value in ast.iter_fields(node):
                if not isinstance(value, list):
                    continue
                for after, before in replacements:
                    expected = ast.parse(after).body
                    for index in range(len(value) - len(expected) + 1):
                        actual = value[index:index+len(expected)]
                        if all(isinstance(n, ast.AST) for n in actual) and [ast.dump(n) for n in actual] == [ast.dump(n) for n in expected]:
                            value[index:index+len(expected)] = ast.parse(before).body
                            break
            return node
    return Imports().visit(tree)


def fingerprint(tree):
    return hashlib.sha256(ast.dump(tree).encode()).hexdigest()


def restore_canonical_storage(tree):
    """Reverse the five reviewed canonical-schema hunks from merge 945451457.

    This is a source guard only. Runtime/migration tests always execute today's
    code. Every node must match, and restore_tree verifies the entire old hash.
    """
    changes = [
        ("KSB_DERIVED_COLUMNS = frozenset({'module_catalogue_id', 'week_id', 'ksb_code', 'ksb_description', 'ksb_id'})",
         "KSB_DERIVED_COLUMNS = frozenset({'module_catalogue_id', 'week_id', 'ksb_code', 'ksb_description'})"),
        ("ksb_placement_relation(include_description=True, AUTHORING_COMPONENTS_TABLE='components', AUTHORING_KSB_MAPPINGS_TABLE='ksb_component_mappings', _only=lambda: 'only ', authoring_table_name=lambda table: f'\"curriculum\".\"{table}\"')",
         "ksb_placement_relation(include_description=True, AUTHORING_COMPONENTS_TABLE='components', AUTHORING_KSB_MAPPINGS_TABLE='ksb_mappings', _only=lambda: 'only ', authoring_table_name=lambda table: f'\"curriculum\".\"{table}\"')"),
        ("if namespace == 'curriculum' and table == 'ksb_component_mappings' and parent == 'components' and child_keys == ['component_id'] and parent_keys == ['id']:\n    continue", None),
        ("['ksb_component_mappings' if table == 'ksb_mappings' else table]", '[table]'),
        ("cursor.execute('''DELETE FROM curriculum.ksb_component_mappings m\n            USING curriculum.components c\n            WHERE m.component_id=c.id AND c.module_catalogue_id=ANY(%s)''', [course_refs])", None),
        ("('module_details', 'module_completion_criteria', 'components', 'weeks', 'modules')",
         "('ksb_mappings', 'module_details', 'module_completion_criteria', 'components', 'weeks', 'modules')"),
    ]
    def node(source):
        result = ast.parse(source).body[0]
        return result.value if isinstance(result, ast.Expr) else result
    # Calls removed from a statement list must remove the Expr, not its value.
    old = [ast.parse(a).body[0] if b is None else node(a) for a,b in changes]
    new = [node(b) if b is not None else None for _,b in changes]
    hits = [0] * len(changes)
    class Restore(ast.NodeTransformer):
        def generic_visit(self, current):
            for index, expected in enumerate(old):
                if ast.dump(current) == ast.dump(expected):
                    hits[index] += 1
                    return new[index]
            return super().generic_visit(current)
    tree = Restore().visit(tree)
    assert hits == [1] * len(changes), f'Unreviewed native KSB change: canonical storage delta {hits}'
    return tree


def restore_tree(tree, relative):
    if relative not in {REFERENCE['file'], CURRENT_FILE} or getattr(tree, '_native_ksb_fix_restored', False):
        return tree
    tree = original_imports(tree)
    if fingerprint(tree) != REFERENCE['after_sha256']:
        tree = restore_canonical_storage(tree)
    assert fingerprint(tree) == REFERENCE['after_sha256'], 'Unreviewed native KSB change'
    lines = ast.unparse(tree).splitlines()
    for edit in reversed(REFERENCE['edits']):
        start, stop = edit['start'], edit['start'] + len(edit['after'])
        assert lines[start:stop] == edit['after'], 'Invalid native KSB delta'
        lines[start:stop] = edit['before']
    restored = ast.parse('\n'.join(lines))
    assert fingerprint(restored) == REFERENCE['before_sha256'], 'Invalid native KSB baseline'
    restored._native_ksb_fix_restored = True
    return restored
