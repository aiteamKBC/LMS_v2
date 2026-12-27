"""Private subprocess transport for the exact production-reference membership reader."""
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'docs/audits'))
from home_runtime_parity import bootstrap


if __name__ == '__main__':
    selected = json.load(sys.stdin)
    revision = subprocess.check_output(['git', 'rev-parse', 'origin/main'], cwd=ROOT, text=True).strip()
    db, gateway, external, _ = bootstrap('production', revision, neon_only=True)
    try:
        from learner_api.models import EnrolmentUser
        from learner_api.attendance_lectures import ATTENDANCE_SOURCE_FIELDS
        from learner_api.attendance_assignments import assigned_module_ids
        output = []
        owners = db.execute('SELECT uuid::text uuid,enrolment_id FROM ONLY "Learner".learners WHERE uuid::text=ANY(%s)', [selected]).fetchall()
        for owner in owners:
            source = EnrolmentUser.all_learners.only(*ATTENDANCE_SOURCE_FIELDS).get(pk=owner['enrolment_id'])
            output.extend([owner['uuid'], module] for module in assigned_module_ids(source))
        print(json.dumps(output))
    finally:
        db.close()
