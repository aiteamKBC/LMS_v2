"""Validate saved final reader evidence without touching any database."""
import hashlib
import json
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
OUT = ROOT / 'backend/.qa-tmp/parallel-completion-20270102'


def main():
    captures = {}
    for folder in ('development-consumers-final', 'development-consumers-policy'):
        for path in (OUT / folder).glob('*.private.json'):
            row = json.loads(path.read_text())
            captures[row['identity']['enrolment_id']] = row
    assert len(captures) == 25
    for owner, row in captures.items():
        assert row['status'] == 'projected', owner
        assert row['protected_exact_equal'] and row['rollback_catalogue_equal'], owner
        before, after = row['before'], row['after']
        for phase in (before, after):
            for surface in ('catalogue', 'home', 'dashboard', 'monthly', 'attendance'):
                assert surface in phase and not (isinstance(phase[surface], dict) and phase[surface].get('blocked')), (owner, surface)
        for surface in ('dashboard', 'monthly', 'attendance'):
            assert before[surface] == after[surface], (owner, surface)
        assert before['home']['otjh'] == after['home']['otjh'], owner
        assert before['home']['freeCourses'] == after['home']['freeCourses'], owner
        def protected_cards(catalogue):
            return {card['id']: {key: card.get(key) for key in ('actualHours', 'ksbProgress', 'planModule')}
                    for card in catalogue['modules']}
        assert protected_cards(before['catalogue']) == protected_cards(after['catalogue']), owner
    for owner in (183, 408):
        assert captures[owner]['policy_identity']['branch'] == 'br-raspy-sky-abvs8lq9'
    milena = captures[408]['after']['protected']
    # Canonical float transport residue is retained above in exact equality;
    # only the independently attested integer-second totals use this tolerance.
    for actual, expected in ((milena['accepted_seconds'],1519076),
                             (milena['monthly_seconds']['2026-10'],90239),
                             (milena['monthly_seconds']['2026-11'],130298)):
        assert abs(Decimal(actual)-expected) < Decimal('0.000001')
    assert captures[313]['after']['home']['activities'] == {'completed':526,'total':967}
    assert captures[468]['before']['catalogue'] == captures[468]['after']['catalogue']
    details = [row for path in OUT.glob('module-detail-final-*.private.json')
               for row in json.loads(path.read_text())['results']]
    assert len(details) == 26 and len({(r['enrolment_id'],r['component_id']) for r in details}) == 26
    assert len({r['enrolment_id'] for r in details}) == 20
    for row in details:
        assert row['verdict'] == 'PASS' and row['completed'] and row['matching_components'] == 1
        credits = [p for p in row['progress_evidence'] if p.get('timeTrackingSource') == 'parallel_attendance_completion']
        assert len(credits) == 1 and credits[0]['reportedTime'] == '0 minutes' and credits[0]['ksbs'] == []
    receipt = json.loads((ROOT/'backend/.qa-tmp/milena-late-approval-with-source-20270102/commit-verified-result.private.json').read_text())
    drift = [name for name, expected in receipt['source_hashes'].items()
             if name != 'backend/learner_api/live_session_progress.py'
             and hashlib.sha256((ROOT/name).read_bytes()).hexdigest() != expected]
    assert not drift, drift
    bundle = json.loads((OUT/'dev-reader-bundle.private.json').read_text())
    assert all(hashlib.sha256((ROOT/r['path']).read_bytes()).hexdigest() == r['workspace_sha256'] for r in bundle['files'])
    result = dict(checked_at=datetime.now(timezone.utc).isoformat(),status='LOCAL_READER_CHECKS_PASS',
        owner_handoff='COMPLETE',owner_source_hashes_unchanged=16,
        full_consumer_learners=25,activities=26,activity_learners=20,
        exact_before_after_rollback_protection=True,duplicate_detail_completion=False,
        additional_learning_seconds=0,additional_ksb_evidence=0,
        policy_identity_replays=[183,408],helena='526/967',sophie='UNCHANGED',
        milena=dict(training_seconds=1519076,october_seconds=90239,november_seconds=130298),
        release_files=3,source_rollback=bundle['actual_source_rollback'],
        hosted_identity='NOT_VERIFIED',deployment='NOT_RUN',hosted_api_ui='NOT_RUN',
        post_deployment_539_hours='NOT_RUN')
    (OUT/'final-local-acceptance.json').write_text(json.dumps(result,indent=2))
    (OUT/'resume-handoff-gate.json').write_text(json.dumps(result,indent=2))
    report_path=OUT/'CONSOLIDATED-REPORT.private.md'
    archive=OUT/'CONSOLIDATED-REPORT.pre-final-local.private.md'
    if report_path.exists() and not archive.exists():
        archive.write_bytes(report_path.read_bytes())
    owners={row['enrolment_id']:row['full_name'] for row in json.loads((OUT/'development-evidence.private.json').read_text())['owners']}
    lines=[
        '# Parallel Attendance — consolidated private acceptance report', '',
        '**Status: LOCAL READER CHECKS PASS. DEPLOYMENT BLOCKED pending hosted identity, dependency and isolation verification. Task incomplete.**', '',
        'Updated '+result['checked_at']+'. Private learner evidence; do not publish.', '',
        '## Owner handoff and stable local baseline', '',
        'Milena’s completed HANDOFF.md and independent-post-commit.json confirm the owner has finished. '
        'The database correction is committed and independently verified; this does not mean the reporting source was deployed. '
        'All 16 other receipt source hashes remain unchanged. The one changed receipt source is live_session_progress.py, '
        'owned by this task and reviewed in the three-file release bundle.', '',
        '## Correction and final local acceptance', '',
        'The optimized catalogue reader excluded saved canonical Parallel Attendance when the missed original occurrence had zero attended seconds. '
        'It now admits qualifying saved parallel provenance while retaining canonical eligibility and delivery-mode gates. '
        'Final native module-detail verification also exposed a separate rejection of the original absent/unmarked row in project_live_credits. '
        'That reader now accepts resolved parallel_delivery with a recovery occurrence and emits completion-only credit: zero hours and no KSB evidence. '
        'Generic Covered Missed, missing source/resolution, cancellation and unverified attendance remain excluded. '
        'Independent original-occurrence attendance retains its normal credit.', '',
        'The bundle contains only live_session_progress.py, my_learning.py and my_learning_ksbs.py (five functions). '
        'The local curriculum module-summary compatibility repair and Milena’s source changes remain outside this release. '
        'Their hosted availability is a dependency gate, not permission to deploy them as part of this fix.', '',
        '25 learners passed before/after/rollback consumer checks: Home, My Learning, Dashboard, Monthly Logs, Module Cards and attendance. '
        'Accepted seconds, Free Course seconds, monthly allocations and canonical entry hashes match exactly. '
        'Dashboard, monthly and attendance payloads match; card actualHours, ksbProgress and planModule match. '
        'All 26 requested native module components are unique and complete, each with one zero-minute completion record and empty new KSB evidence. '
        'The exact same evidence is idempotent in regression coverage. No learner database writes were performed.', '',
        'The audit gateway originally used generic database metadata, which disabled existing Dev-only allocation policies. '
        'The harness now exposes only the already-attested HOST/NAME metadata while retaining blocked external transports and READ ONLY SQL. '
        'The two affected full-consumer captures (183 and 408) were repeated with attested Dev policy identity; these supersede their earlier captures. '
        'Exact before/after float transport residue is retained in comparisons; independent integer-second assertions allow less than one microsecond of representation residue.', '',
        'Milena: Training Plan 1,519,076 seconds; October 90,239; November 130,298. Sophie’s entire catalogue is unchanged. '
        'Helena: 526/967 activities, unchanged Training Plan 1,517,302 seconds and separate Free Course 6,477 seconds '
        '(combined previous display 423.27 hours). Owner-verified signed captures/signatures/report history remain preserved; '
        'this task ran read-only readers and did not regenerate or write signed reports.', '',
        '## Regression and rollback results', '',
        '| Check | Result | Evidence |', '|---|---|---|',
        '| Core | 294 PASS; existing 291 plus three meaningful regressions | core-detail-final.log |',
        '| Shared consumers | 666 PASS, no failures/errors/skips | shared-detail-final.log; shared-current.json |',
        '| Expanded attendance/consumers | 185 PASS | expanded-detail-final.log |',
        '| Isolated SQLite persistence | 5 PASS | persistence-detail-final.log |',
        '| Frontend Teams | 183 PASS, 10 files | teams-detail-final.log |',
        '| Release failure/rollback cases | 6 PASS | test_parallel_completion_release.py |',
        '| Final three-file exact-byte apply/rollback | PASS | dev-reader-bundle.private.json |',
        '| 25 full-consumer before/after/rollback checks | PASS | final-local-acceptance.json |',
        '| 26 native module detail activities | PASS | module-detail-final-0..3.private.json |',
        '| Final source scope and diff whitespace | PASS | prepare-release AST checks; git diff --check |', '',
        'Suite counts overlap. Existing expanded failures were reproduced on the unchanged reader before compatibility fixtures were repaired; '
        'the archived report retains the failure classification. No assertions were removed or weakened and no tests were skipped. '
        'Recorded/Lazy, Covered Missed and Free Course isolation remain covered by passing regressions. '
        'The prior 86 Recorded/Lazy population observations are historical, not a new hosted result. '
        'Live Microsoft operations were not run. Native local reader calls are not authenticated hosted API/UI verification.', '',
        '## All 26 activities / 20 learners', '',
        '| Learner | Enrolment | Week | Activity | Native detail | Added seconds / KSB |',
        '|---|---:|---:|---|---|---|']
    for row in sorted(details,key=lambda row:(owners[row['enrolment_id']],row['week'])):
        title=row['activity'].replace('|',' / ')
        lines.append(f"| {owners[row['enrolment_id']]} | {row['enrolment_id']} | {row['week']} | {title} | PASS; one component | 0 / 0 |")
    lines += ['',
        'The original 23 activities qualify, as do David’s two QR-supported activities. Roobin Week 4 qualifies under the authoritative saved-register rule: '
        'the alternative register has 7,176 seconds and the verified original/alternative curriculum and learner provenance support canonical completion. '
        'No missing raw Teams alias or provider evidence was fabricated. See the retained Roobin and eligibility evidence for the exact provenance. '
        'The population also exposed 15 additional eligible completions across enrolments 317, 531 and 1538; their eligibility and protection checks remain retained, '
        'and all three are included in the 25 final consumer checks.', '',
        '## Deployment gate and one-command hosted preflight', '',
        '**Dev deployment: NOT RUN. Hosted UI/APIs: NOT VERIFIED.** '
        'Expected target is root@168.231.115.201 / srv1915049 / /var/www/LMS_v2, branch dev, '
        'database neondb on br-raspy-sky-abvs8lq9, domain dev-lms.kentbusinesscollege.net. '
        'These expected identities are not a fresh hosted attestation.', '',
        'The owner explicitly records that the new reporting source has not been deployed. '
        'The hosted reader dependency baseline, source preimages, private policy receipts, routing and service isolation must be established before release. '
        'No deployment command is issued while that mandatory gate is unresolved. '
        'The supplied single SSH preflight gathers those checks without source uploads, data writes, restarts or infrastructure changes:', '',
        '```powershell',
        'D:\\LMS_v2\\backend\\.venv\\Scripts\\python.exe D:\\LMS_v2\\backend\\scripts\\development\\parallel_completion_host_preflight.py',
        '```', '',
        'Run in the manually authenticated PowerShell terminal. Normal SSH host-key verification remains enabled. '
        'The result is saved locally as hosted-preflight.private.json. The script is syntax-reviewed, including its nested database probe, '
        'but has not been executed against the host. It cannot deploy even on PASS. '
        'It refuses to treat differing dependencies or routing as safe; reconciliation must preserve the existing Dev release and unrelated work. '
        'Local file rollback is tested; hosted service rollback remains unverified.', '',
        '## Fresh post-deployment hours-only comparison — NOT RUN', '',
        'Deployment has not occurred, so no fresh post-deployment counts or remaining-discrepancy verdicts can be certified. '
        'Matching, higher-Dev, lower-Dev and different-hour counts are pending. '
        'The prior comparison accounted for 539 shared learners (517 linked and 22 without valid Enrolment-linked projections), '
        'but predates Milena’s committed correction and the final detail-reader change. '
        'It must not be represented as the requested fresh hours-only comparison.', '',
        'The earlier named 539 table, evidence and discrepancy classifications are preserved in '
        'CONSOLIDATED-REPORT.pre-final-local.private.md and fresh-539-comparison-status.private.csv. '
        'They are historical references only. Previously approved KEEP DEV decisions require current evidence revalidation; '
        'no stale verdict is promoted to a current one. No activity, KSB, attendance or module count is mixed into an hours-only count.', '',
        '## Integrity and remaining work', '',
        'All task database transports were read-only; synthetic persistence tests used isolated in-memory SQLite. '
        'No Production writes, learner writes, migrations, pushes, merges, deployments, service restarts or shared infrastructure changes occurred. '
        'Raw Teams/QR/register history, signatures, submissions, mappings and approved corrections were not modified. '
        'Historical protected-table fingerprints remain in the evidence directory; new hosted before/after fingerprints remain a release requirement.', '',
        'Remaining: obtain hosted preflight receipt; reconcile any missing already-approved dependencies through their owner without bundling unrelated work; '
        'verify isolated service routing and rollback; deploy the three-file correction only after all gates pass; '
        'verify all 26 via authenticated hosted readers/APIs and the affected UI; then capture fresh consistent snapshots for all 539 '
        'and produce the exact seconds-only named difference table with revalidated KEEP DEV decisions.']
    report_path.write_text('\n'.join(lines)+'\n',encoding='utf-8')
    print(json.dumps(result))


if __name__ == '__main__':
    main()
