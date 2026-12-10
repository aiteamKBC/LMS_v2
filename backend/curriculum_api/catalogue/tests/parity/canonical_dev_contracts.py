"""Reverse reviewed normalized Dev deltas for historical source guards.

The reference is pinned to the existing Dev commit and immutable predecessor
blobs. Runtime tests execute current owners; this never supplies runtime code.
"""
import ast
import hashlib
import json
from pathlib import Path

REFERENCE_PATH = Path(__file__).parents[1] / 'fixtures/canonical_dev_source_deltas.json'
assert hashlib.sha256(REFERENCE_PATH.read_bytes()).hexdigest() == '209651751a6ab9ab75d73b0ae1b09297c2a531968769242c28f6e510d535391f'
REFERENCE = json.loads(REFERENCE_PATH.read_text(encoding='utf-8'))


def fingerprint(tree):
    return hashlib.sha256(ast.dump(tree).encode()).hexdigest()


def restore_tree(tree, relative):
    entry = REFERENCE['files'].get(relative)
    if entry is None or getattr(tree, '_canonical_dev_restored', False):
        return tree
    assert fingerprint(tree) == entry['current_sha256'], f'Unreviewed source change: {relative}'
    lines = ast.unparse(tree).splitlines()
    for edit in reversed(entry['edits']):
        start = edit['start']
        stop = start + len(edit['current'])
        assert lines[start:stop] == edit['current'], f'Invalid canonical delta: {relative}:{start}'
        lines[start:stop] = edit['historical']
    restored = ast.parse('\n'.join(lines))
    assert fingerprint(restored) == entry['historical_sha256'], f'Invalid canonical predecessor: {relative}'
    restored._canonical_dev_restored = True
    return restored
