"""Read-only lecture projection through the existing network-denied audit gateway."""
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'docs/audits'))
from home_runtime_parity import bootstrap

if __name__ == '__main__':
    environment = sys.argv[1]
    enrolment = int(sys.argv[2])
    revision = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()
    db, gateway, external, _ = bootstrap(environment, revision)
    try:
        from learner_api.models import EnrolmentUser
        from learner_api.lecture_progress import read_lecture_progress
        source = EnrolmentUser.all_learners.get(pk=enrolment)
        result = read_lecture_progress(source)
        print(json.dumps({'environment': environment, 'programme': result['programme'],
                          'qualification': 'Current local code; verified read-only database; no HTTP view or sync'}))
    finally:
        db.close()
        if external:
            external.close()
