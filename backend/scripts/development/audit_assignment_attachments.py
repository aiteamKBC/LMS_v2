"""Assignment attachment ownership/metadata audit. No object or database writes."""
import argparse
from collections import Counter, defaultdict
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'docs/audits'))
from home_runtime_parity import connect


def collect(environment, common):
    db = connect(environment)
    try:
        owner = 'l.enrolment_id::text=s.learner_id::text' if environment=='production' else 'l.id=s.learner_id'
        evidence_owner = 'l.enrolment_id::text=e.learner_id::text' if environment=='production' else 'l.id=e.learner_profile_id'
        submissions = db.execute('''SELECT l.uuid::text,s.id::text,s.activity_id,s.component_ref,s.evidence_files,
            s.full_submission->'evidenceFiles' embedded_evidence
            FROM "Learner".learning_reflection_submissions s JOIN ONLY "Learner".learners l ON '''+owner+'''
              AND l.learner_type=s.learner_kind WHERE s.activity_type='assignment' AND l.uuid::text=ANY(%s)''', [common]).fetchall()
        files = db.execute('''SELECT l.uuid::text,e.id::text,e.component_ref,e.section_ref,e.blob_name,
            e.original_filename,e.content_type,e.size_bytes,e.status,e.scan_result
            FROM "Learner".evidence_files e JOIN ONLY "Learner".learners l ON '''+evidence_owner+'''
            AND l.learner_type=e.learner_kind WHERE l.uuid::text=ANY(%s)''', [common]).fetchall()
        by_owner = defaultdict(list)
        for r in files:
            by_owner[r['uuid']].append(r)
        references = []
        for submission in submissions:
            names = submission['evidence_files']
            if not isinstance(names, list):
                references.append({'uuid': submission['uuid'], 'submission': submission['id'], 'status': 'unsupported_attachment_list'})
                continue
            for name in names:
                matching = [r for r in by_owner[submission['uuid']] if r['original_filename']==name
                    and ((bool(submission['component_ref']) and r['component_ref']==submission['component_ref'])
                         or (bool(submission['activity_id']) and r['section_ref']==submission['activity_id']))]
                references.append({'uuid': submission['uuid'], 'submission': submission['id'], 'filename': name,
                    'status': 'resolved' if len(matching)==1 else 'missing_metadata' if not matching else 'ambiguous_metadata',
                    'matches': matching})
        return {'submissions': submissions, 'references': references}
    finally:
        db.close()


def main():
    parser=argparse.ArgumentParser();parser.add_argument('folder',type=Path);args=parser.parse_args()
    folder=args.folder.resolve()
    if not folder.is_relative_to((Path(os.environ['LOCALAPPDATA'])/'LMSPrivateBackups').resolve()):
        raise RuntimeError('Restricted evidence folder required')
    population=json.loads((folder/'learners.private.json').read_text())
    common=[r['uuid'] for r in population]
    summary={}
    for env in ('production','development'):
        value=collect(env,common)
        (folder/(env+'-attachments.private.json')).write_text(json.dumps(value,default=str),encoding='utf-8')
        summary[env]=dict(Counter(r['status'] for r in value['references']))
    (folder/'attachment-summary.json').write_text(json.dumps(summary,indent=2))
    print(json.dumps(summary),flush=True)


if __name__=='__main__':
    try:main()
    except Exception as error:
        print(json.dumps({'status':'BLOCKED','error':type(error).__name__}));raise SystemExit(1)
