"""Read-only upper-half Home replay in a separate evidence directory.

Shares the established database identity checks and SELECT-only gateway. This
partitions the audit population only; no application calculation is replaced.
Run with home_runtime_parity's normal arguments and a distinct --run-label.
"""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'docs/audits'))
import home_runtime_parity as audit

bootstrap = audit.bootstrap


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
            return Result(list(reversed(rows[len(rows) // 2:])))
        return result


def sliced_bootstrap(*args, **kwargs):
    db, gateway, external, peer = bootstrap(*args, **kwargs)
    return PopulationSlice(db, peer), gateway, external, peer


if __name__ == '__main__':
    if '--all' not in sys.argv or '--run-label' not in sys.argv:
        raise SystemExit('Use --all and a distinct --run-label')
    audit.bootstrap = sliced_bootstrap
    try:
        audit.main()
    except Exception as error:
        import json
        print(json.dumps({'status': 'blocked', 'error': type(error).__name__}))
        raise SystemExit(1)
