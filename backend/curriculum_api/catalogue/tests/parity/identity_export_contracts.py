"""Account for Dev's reviewed identity-export removal in historical evidence.

Commit 01d75a87c removed four title-based delivery signature exports. Current
runtime readers use module IDs; historical reconstruction alone needs the old
import node. Both complete AST fingerprints are fixed to that commit and its
parent. Unknown source edits remain rejected by the downstream source guards.
This never supplies runtime behavior or changes a frozen historical fixture.
"""
import ast
from copy import deepcopy
import hashlib

CURRENT = 'ac2b0da939ed36662e8d30d9fe2ddea30d60f583cb8ece160f4715f208a04c44'
PREVIOUS = '3401f7ad3ece21a7d4611cde1f3d51578afa5505cb8d4eec72774df46f42a2bd'
IMPORT = 'catalogue.application.scope_identity'
REMOVED = {'authoring_row_delivery_signature', 'authoring_summary_delivery_signature',
           'module_delivery_signature', 'training_row_delivery_signature'}


def fingerprint(tree):
    return hashlib.sha256(ast.dump(tree).encode()).hexdigest()


def restore_tree(tree, relative):
    if relative != 'curriculum_api/views.py' or fingerprint(tree) != CURRENT:
        return tree
    restored = deepcopy(tree)
    nodes = [node for node in restored.body
             if isinstance(node, ast.ImportFrom) and node.level == 1 and node.module == IMPORT]
    assert len(nodes) == 1, 'Identity exports must have exactly one owner'
    node = nodes[0]
    assert not REMOVED.intersection(alias.name for alias in node.names)
    node.names = sorted([*node.names, *(ast.alias(name=name) for name in REMOVED)], key=lambda alias: alias.name)
    assert fingerprint(restored) == PREVIOUS, 'Invalid identity-export restoration'
    return restored
