"""Validate reviewed dev deltas before historical extraction comparisons.

The immutable reference records the accepted merge, not today's working tree.
Every approved file must match its AST fingerprint before its recorded deltas
can be reversed. Unknown edits, missing imports and reverted changes fail closed.
This is source evidence only; behavior tests must use the actual current owners.
No application module imports this test helper.
"""
import ast
import hashlib
import json
from pathlib import Path
from curriculum_api.review_management.tests.source_contracts import restore_tree as _restore_review_readiness
from curriculum_api.catalogue.tests.parity.free_course_layout_oracle import restore_tree as restore_free_course_imports

BACKEND = Path(__file__).resolve().parents[4]
REFERENCE_PATH = Path(__file__).parents[1] / 'fixtures/approved_dev_source_deltas.json'
REFERENCE = json.loads(REFERENCE_PATH.read_text(encoding='utf-8'))


def fingerprint(tree):
    return hashlib.sha256(ast.dump(tree).encode()).hexdigest()


def restore_review_readiness(tree, relative):
    return _restore_review_readiness(restore_free_course_imports(tree, relative), relative)


def prepare_reviewed_tree(tree, relative):
    """Reverse only fixed, reviewed edits after validating the current source."""
    if getattr(tree, '_catalogue_approved_dev_restored', False):
        return tree
    from .canonical_dev_contracts import restore_tree as restore_canonical
    tree = restore_canonical(tree, relative)
    if relative == 'curriculum_api/ksb_stats_reads.py':
        # The native-query extraction left this unused import at the public
        # compatibility entry point. SQL behavior lives in statistics_reads.
        extra = ast.dump(ast.parse('from learner_api.ksb_domain import official_progress_relation').body[0])
        if any(ast.dump(node) == extra for node in tree.body):
            assert not any(isinstance(node, ast.Name) and node.id == 'official_progress_relation'
                           for node in ast.walk(tree)), 'Official relation import became a runtime dependency'
            tree.body = [node for node in tree.body if ast.dump(node) != extra]
    if relative == 'curriculum_api/catalogue/domain/content_values.py':
        # Canonical mapping identity is deliberately retained at runtime. Older
        # layout oracles predate the added standard_ksb_id projection; reverse
        # exactly that field for source comparison, never an arbitrary body.
        node = next(n for n in tree.body if getattr(n, 'name', '') == 'component_ksb_mappings_from_row')
        before = 'ffd43e802eebc7b7f299418819080b8fc35131a0b279287eb95694c7c6d1a6b0'
        after = '314e3022732afb20150b539465eecae9ccfb4e106ff7737e309ae885759f7a4b'
        digest = fingerprint(node)
        assert digest in (before, after), 'Unreviewed canonical mapping projection change'
        if digest == after:
            mappings = [n for n in ast.walk(node) if isinstance(n, ast.Dict)]
            removed = 0
            for mapping in mappings:
                for index in reversed(range(len(mapping.keys))):
                    key = mapping.keys[index]
                    if isinstance(key, ast.Constant) and key.value == 'standard_ksb_id':
                        del mapping.keys[index]
                        del mapping.values[index]
                        removed += 1
            assert removed == 1 and fingerprint(node) == before, 'Invalid canonical identity projection delta'
        for name, before, expression in (
            ('component_ksb_mapping_json_item', '061b0f296e907a3d1331174de23e0698159394fb306f007bb373e377fd1b5c96',
             "{'standard_ksb_id': mapping_payload['standard_ksb_id']} if mapping_payload.get('standard_ksb_id') else {}"),
            ('component_ksb_mapping_api_item', '69b946e3f77d3ec10565113c734e5a9dae932640ee7a11da56b0d5de7739259b',
             "{'standardKsbId': mapping['standard_ksb_id']} if mapping.get('standard_ksb_id') else {}"),
        ):
            node = next(n for n in tree.body if getattr(n, 'name', '') == name)
            if fingerprint(node) == before:
                continue
            wanted = ast.dump(ast.parse(expression, mode='eval').body)
            removed = 0
            for mapping in [n for n in ast.walk(node) if isinstance(n, ast.Dict)]:
                for index in reversed(range(len(mapping.keys))):
                    if mapping.keys[index] is None and ast.dump(mapping.values[index]) == wanted:
                        del mapping.keys[index]
                        del mapping.values[index]
                        removed += 1
            assert removed == 1 and fingerprint(node) == before, f'Unreviewed canonical mapping serializer change: {name}'
    from .identity_export_contracts import restore_tree as restore_identity_exports
    tree = restore_identity_exports(tree, relative)
    from .composition_merge_contracts import restore_tree as restore_composition_merge
    tree = restore_composition_merge(tree, relative)
    tree = restore_review_readiness(tree, relative)
    return tree


def restore_tree(tree, relative):
    if getattr(tree, '_catalogue_approved_dev_restored', False):
        return tree
    tree = prepare_reviewed_tree(tree, relative)
    entry = REFERENCE['files'].get(relative)
    if entry is None:
        return tree
    assert fingerprint(tree) == entry['approved_ast_sha256'], f'Unreviewed source change: {relative}'
    lines = ast.unparse(tree).splitlines()
    for edit in reversed(entry['edits']):
        start = edit['start']
        stop = start + len(edit['approved'])
        assert lines[start:stop] == edit['approved'], f'Invalid approved delta: {relative}:{start}'
        lines[start:stop] = edit['historical']
    restored = ast.parse('\n'.join(lines))
    assert fingerprint(restored) == entry['historical_ast_sha256'], f'Invalid historical delta: {relative}'
    restored._catalogue_approved_dev_restored = True
    return restored


def source_tree(path):
    path = Path(path)
    tree = ast.parse(path.read_text(encoding='utf-8-sig'))
    return restore_tree(tree, path.resolve().relative_to(BACKEND.resolve()).as_posix())
