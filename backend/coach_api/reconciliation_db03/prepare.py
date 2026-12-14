"""Produce review artifacts only; requires the DB/network-denied runner."""
import difflib
import hashlib
import json
from pathlib import Path

from django.db.migrations.writer import MigrationWriter

from .plan import build_candidate, proposed_models_source, PENDING


ROOT = Path(__file__).resolve().parent


def prepare():
    files = {str(p.relative_to(ROOT.parents[2])).replace('\\', '/'): hashlib.sha256(p.read_bytes()).hexdigest()
             for p in sorted((ROOT.parent / 'migrations').glob('*.py'))}
    hashes_path = ROOT / 'source_hashes.json'
    if hashes_path.exists() and json.loads(hashes_path.read_text()) != files:
        raise RuntimeError('Original migration source changed; re-review compatibility before regenerating')
    applied = json.loads((ROOT / 'dev_history.json').read_text())['applied']
    original, proposed, candidate, target = build_candidate(applied)
    source_file = ROOT.parent / 'models.py'
    source = source_file.read_text(encoding='utf-8')
    patched = proposed_models_source(source)
    # .txt and .patch deliberately remain outside Django migration discovery.
    (ROOT / 'models.py.patch').write_text(''.join(difflib.unified_diff(
        source.splitlines(True), patched.splitlines(True),
        fromfile='a/backend/coach_api/models.py', tofile='b/backend/coach_api/models.py')), encoding='utf-8')
    (ROOT / 'canonical_state.py.txt').write_text(
        '# INACTIVE PROPOSAL. DO NOT COPY INTO MIGRATIONS BEFORE COMPATIBILITY APPROVAL.\n'
        '# Requires a definition-verification preflight and final supported-history review.\n'
        + MigrationWriter(candidate).as_string()
        + '\n    def apply(self, *args, **kwargs):\n'
          '        raise RuntimeError("DB-03 proposal is suspended pending supported-history and schema verification")\n'
          '\n    def unapply(self, *args, **kwargs):\n'
          '        raise RuntimeError("DB-03 proposal has no approved reversal")\n', encoding='utf-8')
    if not hashes_path.exists():
        hashes_path.write_text(json.dumps(files, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({'status': 'PREPARED_NOT_EXECUTABLE', 'pending_reconciled': len(PENDING),
        'candidate_parents': candidate.dependencies,
        'state_operations': len(candidate.operations[0].state_operations),
        'database_operations': len(candidate.operations[0].database_operations),
        'graph_conflicts': proposed.detect_conflicts()}, indent=2))

