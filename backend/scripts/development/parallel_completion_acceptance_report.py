"""Write the single private acceptance report from local evidence artifacts."""
import csv
from datetime import datetime,timezone
import json
from pathlib import Path
ROOT=Path(__file__).resolve().parents[3]
OUT=ROOT/'backend/.qa-tmp/parallel-completion-20270102'

def read(name):return json.loads((OUT/name).read_text(encoding='utf-8-sig'))
def rows(name):return list(csv.DictReader((OUT/name).open(encoding='utf-8-sig')))
def safe(value):return str(value).replace('|','/').replace('\n',' ')
def table(lines,headers,data):
    lines.extend(['| '+' | '.join(headers)+' |','|'+'|'.join('---' for _ in headers)+'|'])
    lines.extend('| '+' | '.join(safe(value) for value in row)+' |' for row in data)
    lines.append('')

def main():
    comparison=read('fresh-539-comparison-summary.json');c=comparison['counts']
    learners=rows('nineteen-learner-results.private.csv');activities=rows('twenty-three-activity-results.private.csv')
    population=rows('fresh-539-comparison-status.private.csv')
    roobin=read('roobin-final-eligibility.private.json')
    additional=read('additional-impacted/eligibility.private.json')
    shared=read('shared-current.json');persistence=read('persistence-current.json')
    invariant=[]
    for folder in ('development','development-impacted'):
        for path in (OUT/folder).glob('*.private.json'):
            r=json.loads(path.read_text())
            targets={191,269,270,267,279,307,311,313,316,680,153,337,340,360,367,405,176,446,183,258,468,317,531,1538}
            if r.get('identity',{}).get('enrolment_id') in targets and r.get('status')=='projected':
                before={m['id']:m for m in r['before']['catalogue']['modules']}
                cards_ok=all(all(m.get(k)==before[m['id']].get(k) for k in ('actualHours','plannedHours','ksbProgress','planModule'))
                             for m in r['after']['catalogue']['modules'])
                invariant.append(dict(enrolment_id=r['identity']['enrolment_id'],exact=r.get('protected_exact_equal'),
                    rollback=r.get('rollback_catalogue_equal'),module_hours_ksbs=cards_ok))
    assert len(invariant)==24 and all(r['exact'] and r['rollback'] and r['module_hours_ksbs'] for r in invariant)
    (OUT/'focused-protection-summary.private.json').write_text(json.dumps(invariant,indent=2))
    lines=['# Parallel Attendance — consolidated private acceptance report','',
        '**Status: WAITING FOR CONCURRENT OWNER HANDOFF. Local reader correction tested; acceptance incomplete. Dev deployment NOT RUN. Hosted Dev NOT VERIFIED.**','',
        'Updated '+datetime.now(timezone.utc).isoformat()+'. Keep this report and its learner evidence private.','',
        '## Outcome and deployment decision','',
        'The original 23 activities across 19 learners qualify. David Barnett’s two QR-supported activities qualify. '
        'Roobin Yogaretnam’s Week 4 qualifies under the authoritative saved-register decision rule. '
        'The full population additionally exposed 15 completion changes across three learners; their 16 links (one already complete) all qualify. '
        'No learner database writes, Production writes, pushes, merges, deployments, restarts or shared-infrastructure changes were performed.','',
        'The user confirmed the concurrent allocation/Monthly Logs/signed-report changes are still in progress and instructed this task to wait for their owner’s handoff. '
        'Remaining full-consumer checks and deployment preparation are paused pending that handoff. '
        'No executable hosted deployment command is issued: the user authorized it only after mandatory gates pass. '
        'A four-file local bundle has been rehearsed, but is explicitly marked not authorized for execution.','',
        '### Remaining mandatory gates','',
        '1. The 539 snapshot comparison covers canonical catalogue counts, normalized exact main/Free hours, monthly allocations, KSB counts, module completion and saved attendance. '
        'It is **not** 539 independent Home, Dashboard, Monthly Logs and attendance API/UI replays. Full route replay exists for Helena only. '
        'Per-card KSB weights/mappings and module hours are protected for the 24 focused/impacted learners; a 539 per-card matrix is not established.',
        '2. Concurrent work changed canonical allocation, extra-activity approval, Monthly Logs, monthly actuals and report rendering during the audit. '
        'Those changes are preserved and excluded from the bundle. A stable deployment dependency baseline and comparison against it remain required; '
        'the snapshot family predates these later edits. See final-check-source-integrity.json for any final-run drift.',
        '3. Current hosted identity/routing/source preimages/database branch/service isolation and the existing Dev release have not been verified through authenticated SSH. '
        'The supplied connection is root@168.231.115.201; historical expected host is srv1915049, checkout /var/www/LMS_v2, domain dev-lms.kentbusinesscollege.net. '
        'Expected Dev database: br-raspy-sky-abvs8lq9 / ep-odd-grass-ab4t9q2o / neondb. These are expected identities, not a fresh hosted attestation.',
        '4. Hosted post-deployment UI/API checks and a post-deployment 539 comparison are NOT RUN. No completed-task claim is made.','',
        '## Reader correction and scope','',
        '`my_learning` delegates live catalogue credit to `live_session_progress.read_catalogue_live_credits`. '
        'The optimized SQL required more than 180 attended seconds and a matching provider report on the missed original occurrence. '
        'Canonical Parallel Attendance instead retains the original duration and links verified attendance at an equivalent alternative. '
        'The correction admits saved present/parallel rows with source occurrence and module provenance, retaining ownership, visibility, ended/active occurrence, '
        'unique component mapping, manual decision and delivery-mode rules. Completion-only markers preserve the previous independent KSB evidence.','',
        'The fourth reader file, curriculum_api/module_progress_metrics.py, fixes a reproduced shared-consumer compatibility issue: '
        'the module-summary caller omitted plan state required by scope_ksb_achievement. It now marks assigned plans ready and missing plans missing. '
        'It changes availability of the summary, not stored KSB weights, mappings or earned evidence.','',
        'Release scope: live_session_progress.py, my_learning.py, my_learning_ksbs.py, and curriculum_api/module_progress_metrics.py. '
        'The bundle AST check rejects changes outside the five named functions. Tests and private audit helpers remain local.','',
        '## Regression results','',
        '| Check | Result | Evidence |','|---|---|---|',
        '| Original core suites | 291 PASS | core-final.log |',
        '| Expanded attendance/shared consumers | 185 PASS | expanded-final.log |',
        f"| Broad canonical/shared consumers | {shared['tests']} tests; {len(shared['failures'])} failures; {len(shared['errors'])} errors; {len(shared['skipped'])} skipped | shared-final.log; shared-current.json |",
        f"| Real SQLite manual-attendance persistence | {persistence['tests']} tests; {len(persistence['failures'])} failures; {len(persistence['errors'])} errors | persistence-final.log |",
        '| Frontend Teams baseline | 183 PASS / 10 files | teams-final.log |',
        '| Synthetic release/rollback fault cases | 6 PASS | release-rollback-tests.log |',
        '| Actual four-file bundle apply/rollback | PASS; exact source bytes restored | actual-source-rollback.log |',
        '| Population catalogue rollback | 517/517 PASS | development-full/*.private.json |',
        '| Focused exact hours/months/entry hashes and card KSB/hour preservation | 24/24 PASS | focused-protection-summary.private.json |',
        '| Recorded/Lazy | 86/86 unchanged | population replay |',
        '| Live Microsoft and hosted UI/API | NOT RUN | No live external effects authorized/executed |','',
        'Counts overlap across suites and must not be added as distinct tests. The broad runner includes applicable Teams attendance eligibility/sync, '
        'multi-day recurrence, roster, coach error cases, learner/monthly/dashboard/module and canonical-hour checks. '
        'The indirect curriculum summary response triggered the frontend Teams baseline. Transactional meeting creation/booking suites were not exercised by this reader-only change.','',
        '### Failure classification and fixture changes','',
        'The earlier broad run had 2 failures and 42 errors. All 44 reproduced with the unchanged Parallel Attendance reader '
        '(shared-baseline.json / shared-baseline-resume.log); two additional baseline errors came from seven-column fixtures against the old six-column SQL. '
        'Earlier expanded failures also reproduced on the unchanged reader. Windows temporary-directory and Vite spawn permission errors were resolved by approved local test execution, not skipped.','',
        'Fixtures now model canonical learner/profile/coach identity and official KSB relations, and adapt PostgreSQL-only syntax to synthetic SQLite. '
        'The module-hour assertion retains exact current hours by subtracting retained history, while separately asserting whole-module totals and history. '
        'The signed-month test asserts unchanged stored allocation and signature database plus the existing current live projection. '
        'Batched-reader checks compare one versus 100 activities and assert the new shared read stages. '
        'Manual persistence retains real constraints and transaction rollback; outbound reconciliation, delivery preference and unsigned-month dependencies are explicitly isolated. '
        'No application guard, test skip or assertion removal was used to force a pass.','',
        'Exact commands are recorded in regression-commands.txt. Tests prove their executed cases; they do not certify the missing hosted or 539 full-route gates.','',
        '## Original 19 learners','',
        'Counts are local canonical catalogue replays, not hosted observations. Main and Free Course hours remain separate.','']
    table(lines,['Learner','Enrolment','Weeks','Dev before','Dev after','Production reference','Exact protection'],
        [[r['name'],r['enrolment_id'],r['weeks'],r['dev_before'],r['dev_after'],r['production_reference'],r['exact_hours_months_and_entries_unchanged']] for r in learners])
    lines+=['## All 23 requested activities','',
        'All 23 have fresh alternative evidence, canonical equivalence and matching saved provenance. These are verified 0 → 1 catalogue credits.','']
    table(lines,['Learner','Enrolment','Week','Activity','Guest seconds','Verdict'],
        [[r['name'],r['enrolment_id'],r['week'],r['activity'],r['guest_verified_seconds'],r['verdict']] for r in activities])
    lines+=['## Additional requested cases and protected corrections','',
        '- David Barnett (258): Weeks 8 and 12 qualify through owned saved QR evidence (QR 34 and 268), exact occurrences and assigned equivalent curriculum. Catalogue 458/786 → 460/786; accepted main seconds 1,760,160 unchanged.',
        '- Roobin Yogaretnam (446), AI In Marketing Week 4: **ELIGIBLE_SAVED_CANONICAL_REGISTER**. Unique saved guest profile and module, present Teams decision, 7,176 seconds, matching current report, active occurrence, assigned equivalent original and no absence/deletion override. The canonical reconciliation rule makes the saved guest decision authoritative. Raw direct email/alias provenance was not reconstructed or invented. Week 12 also qualifies; catalogue 219/852 → 221/852; main seconds 1,693,068 unchanged.',
        '- Helena Davies (313): full Home API replay confirms **526/967**, from the captured 525/967 baseline. Main 1,517,302 seconds plus Free 6,477 seconds = 1,523,779 seconds, displayed as **423.27 hours**, unchanged.',
        '- Sophie Graham (468): 519/866 unchanged; main 2,466,813 seconds and Free 19,949 seconds unchanged. Her previous correction was not edited.','',
        'The additional population impacts are named below. All alternative occurrences are distinct for each learner; all 16 links qualify. '
        'The three additional replays preserve exact hours, month maps, canonical-entry hashes and module-card KSB/hour structures.','']
    names={int(r['enrolment_id']):r['name'] for r in population if r['enrolment_id']}
    deltas=[r for r in rows('population-completion-deltas.private.csv') if int(r['enrolment_id']) in {317,531,1538}]
    table(lines,['Learner','Enrolment','Before','After','Eligibility'],
        [[r['name'],r['enrolment_id'],r['before'],r['after'],'Verified canonical mapping + owned raw/saved attendance'] for r in deltas])
    lines+=['## Fresh 539-learner comparison','',
        'Snapshot family: '+comparison['snapshot_family']['development']['as_of']+'. Both environments were read in exported REPEATABLE READ READ ONLY snapshots; '
        'resumed workers imported the same MVCC family. All four workers exited successfully (population-execution.json). '
        'The population is the UUID intersection; no Enrolment identity was inferred from matching numeric IDs.','',
        f"**{c['compared_dimensions_match']} match across compared dimensions; {c['compared_dimensions_differ']} differ; {c['no_enrolment']} lack a valid Enrolment-linked projection. Total: 539.**",
        'MATCH in the table below means equality of the recorded dimensions, not hosted/API acceptance or a proof of all KSB weight mappings. '
        'Differing cases remain UNRESOLVED where fresh evidence does not establish which environment is correct. '
        'No previous KEEP DEV/FIX DEV verdict is copied solely because an old total happens to match.','']
    table(lines,['Compared dimension','Matching linked learners','Differing linked learners'],
        [[label,c[key],517-c[key]] for label,key in [('Exact main seconds','hours_match'),('Monthly distribution','monthly_match'),
          ('KSB achieved/total counts','ksb_match'),('Completed/total activity counts','activities_match'),('Module completion','module_completion_match'),
          ('Free seconds','free_hours_match'),('Free completion','free_completion_match'),('Saved attendance/provenance','attendance_match')]])
    lines+=['Production’s older schema is handled by the pinned retained reader (96c3c9c7e99421e8d4954c00e3d8a069b64b2c72), '
        'without schema changes. Free classification uses canonical assigned identity/source lineage symmetrically; an explicit Dev Free identity is applied to Production only '
        'on a unique exact owned source, attempt, canonical event and source-course match. Mixed main/Free lineage remains counted once. '
        'Raw values are retained alongside normalized comparison evidence; normalized values are not represented as current Production UI values. '
        'Sub-microsecond floating-point residue alone is normalized to an integer; real second differences are retained.','',
        'Detailed activity/module/month discrepancies, values and unresolved eligibility reasons: **fresh-539-named-differences.private.csv**. '
        'The named population table follows; blank Enrolment/projection values mean unavailable, not zero.','']
    table(lines,['Learner','Enrolment','Dev main seconds','Prod normalized seconds','Dev activities','Prod activities','Dev KSB','Prod KSB','Verdict','Root cause / limit'],
        [[r['name'],r['enrolment_id'],r['dev_seconds'],r['production_seconds'],r['dev_activities'],r['production_activities'],r['dev_ksb'],r['production_ksb'],r['verdict'],r['root_cause']] for r in population])
    lines+=['## Data integrity, isolation and rollback','',
        'All live database transports were SELECT-only and attested to their intended endpoint, with READ ONLY transactions and blocked write statements. '
        'No source attendance, raw Teams, QR, Parallel/Covered Missed history, learner progress, signatures, submissions, KSB mappings or monthly allocations were written. '
        'Synthetic SQLite fixture writes were confined to in-memory databases. No live Teams calls were made.','',
        'Population snapshot fingerprints cover 21 Dev and 27 Production protected tables, including raw attendance, saved registers, QR, signatures, KSB evidence/mappings, '
        'historical submissions and progress. See development-population-registers.private.json and production-population-registers.private.json for the exact inventory. '
        'These are snapshot fingerprints, not a claim that every table remained globally unchanged during concurrent external work. '
        'Earlier before/after captures detected external progress/KSB drift; no global unchanged-database claim is made.','',
        'The 24 focused/impacted learners have exact before/after/rollback equality for accepted seconds, Free seconds, monthly maps and canonical-entry hashes, '
        'plus unchanged module-card hours and KSB structures. All 517 linked population catalogues roll back exactly. '
        'All population Free completion cards and all 86 Recorded/Lazy projections remain unchanged.','',
        'The local bundle checks exact preimage/payload hashes, rejects out-of-scope paths and unrelated function edits, preserves file metadata and performs atomic replacement. '
        'Rollback refuses to overwrite concurrent edits. Six synthetic failure cases and the actual four-file bundle restore exact bytes. '
        'This is **local rollback validation**, not a preserved/tested hosted release.','',
        'Current Dev host/release/routing/database/service attestations, dependency alignment with concurrent work, full remaining API comparisons and hosted post-deployment checks '
        'must pass before the requested single Dev-only deployment command can be approved. Production and shared services remain strictly read-only.','']
    (OUT/'CONSOLIDATED-REPORT.private.md').write_text('\n'.join(lines),encoding='utf-8')
    (OUT/'consolidated-summary.json').write_text(json.dumps(dict(
        status='WAITING_FOR_CONCURRENT_OWNER_HANDOFF',expected_learners=19,expected_activities=23,
        verified_expected_activities=23,roobin_verdict=roobin['verdict'],
        population_counts=c,full_consumer_acceptance=False,protected_focused_learners=24,
        local_core_tests=291,local_expanded_tests=185,local_shared_tests=shared['tests'],
        persistence_tests=persistence['tests'],frontend_teams_tests=183,
        hosted_dev_verified=False,deployment='NOT RUN',production_writes=0,
        next_step='Wait for owner handoff, establish stable dependency baseline, finish full-consumer comparison and deployment isolation gates'),indent=2))
    print(json.dumps(dict(report='CONSOLIDATED-REPORT.private.md',population=len(population),verified_activities=len(activities),protected_learners=len(invariant),deployment='NOT RUN')))

if __name__=='__main__':main()
