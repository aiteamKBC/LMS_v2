"""Read-only upper-half Home replay in a separate evidence directory.

Shares the established database identity checks and SELECT-only gateway. This
partitions the audit population only; no application calculation is replaced.
Run with home_runtime_parity's normal arguments and a distinct --run-label.
"""
from pathlib import Path
import argparse
import hashlib
import json
import os
import re
import sys

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'docs/audits'))
import home_runtime_parity as audit

bootstrap = audit.bootstrap
existing_labels = []
requested_owners = None


class Result:
    def __init__(self, rows):
        self.rows = rows

    def fetchall(self):
        return self.rows


class PopulationSlice:
    def __init__(self, db, peer):
        self.db, self.peer = db, peer

    def __getattr__(self, name):
        return getattr(self.db, name)

    def execute(self, query, *args, **kwargs):
        result = self.db.execute(query, *args, **kwargs)
        if query == 'SELECT id,enrolment_id,uuid::text,learner_type FROM ONLY "Learner".learners ORDER BY id':
            rows = [r for r in result.fetchall() if r['uuid'] in self.peer]
            if requested_owners is not None:
                rows = [row for row in rows if row['uuid'] in requested_owners]
            if existing_labels:
                root = Path(os.environ['LOCALAPPDATA']) / 'LMSPrivateBackups/home-parity-20261214' / sys.argv[1]
                seen = set()
                for label in existing_labels:
                    for path in (root / label).glob('*.json'):
                        if re.fullmatch(r'[a-f0-9]{12}', path.stem):
                            capture = json.loads(path.read_text(encoding='utf-8'))
                            if capture['reference'] != path.stem:
                                raise ValueError('Capture identity mismatch')
                            seen.add(path.stem)
                return Result([row for row in rows if hashlib.sha256(row['uuid'].encode()).hexdigest()[:12] not in seen])
            if requested_owners is not None:
                return Result(rows)
            return Result(list(reversed(rows[len(rows) // 2:])))
        return result


def sliced_bootstrap(*args, **kwargs):
    db, gateway, external, peer = bootstrap(*args, **kwargs)
    return PopulationSlice(db, peer), gateway, external, peer


if __name__ == '__main__':
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument('--existing-label', action='append', default=[])
    parser.add_argument('--owner-file', type=Path)
    extra, rest = parser.parse_known_args()
    existing_labels = extra.existing_label
    if any(not re.fullmatch(r'[A-Za-z0-9_-]+', label) for label in existing_labels):
        raise SystemExit('Invalid existing label')
    if extra.owner_file:
        private = (Path(os.environ['LOCALAPPDATA']) / 'LMSPrivateBackups').resolve()
        if not extra.owner_file.resolve().is_relative_to(private):
            raise SystemExit('Restricted owner inventory required')
        owner_rows = json.loads(extra.owner_file.read_text(encoding='utf-8'))
        requested_owners = {row['uuid'] for row in owner_rows}
        if not requested_owners or len(requested_owners) != len(owner_rows):
            raise SystemExit('Empty or ambiguous owner inventory')
    sys.argv = [sys.argv[0], *rest]
    if '--all' not in sys.argv or '--run-label' not in sys.argv:
        raise SystemExit('Use --all and a distinct --run-label')
    audit.bootstrap = sliced_bootstrap
    try:
        audit.main()
    except Exception as error:
        import json
        print(json.dumps({'status': 'blocked', 'error': type(error).__name__}))
        raise SystemExit(1)
