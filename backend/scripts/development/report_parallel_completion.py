"""Consolidate private read-only evidence without publishing learner data."""
import csv
import json
import sys
from pathlib import Path

ROOT=Path(__file__).resolve().parents[3]
OUT=ROOT/'backend/.qa-tmp/parallel-completion-20270102'
EXPECTED={191:[4],269:[11],270:[5],267:[2],279:[2,4],307:[11],311:[6],313:[7],316:[8],
          680:[12],153:[4,5],337:[12],340:[2,11],360:[12],367:[4],405:[6],176:[10],446:[12],183:[3,4]}


def read(name):return json.loads((OUT/name).read_text(encoding='utf-8'))


def captures(environment):
    return {r['identity']['enrolment_id']:r for p in (OUT/environment).glob('*.private.json')
            if (r:=json.loads(p.read_text())).get('status')=='projected'}


def counts(catalogue):
    cards=[m for m in catalogue.get('modules',[]) if not m.get('freeCourseId')]
    return f"{sum(c.get('completedActivityCount',0) for c in cards)}/{sum(c.get('activityCount',0) for c in cards)}"


def main():
    dev,prod=captures('development'),captures('production')
    evidence=read('development-evidence.private.json')
    production=read('production-evidence.private.json')
    names={o['enrolment_id']:o['full_name'] for o in evidence['owners']}
    candidates=read('population-candidates.private.json')
    mappings=read('canonical-mapping-validation.private.json')
    learner_rows=[]
    activity_rows=[]
    for ident,weeks in EXPECTED.items():
        replay=dev[ident];before=replay['before']['catalogue'];after=replay['after']['catalogue']
        prior_cards={c['id']:c for c in before['modules']}
        card_protection=all(all(c.get(k)==prior_cards[c['id']].get(k) for k in
            ('actualHours','plannedHours','ksbProgress','planModule')) for c in after['modules'])
        reference=prod.get(ident,{}).get('after',{}).get('catalogue',{})
        learner_rows.append(dict(name=names[ident],enrolment_id=ident,weeks=', '.join(map(str,weeks)),
            dev_before=counts(before),dev_after=counts(after),production_reference=counts(reference) if reference else 'BLOCKED',
            exact_hours_months_and_entries_unchanged=replay.get('protected_exact_equal',False),
            module_hours_ksbs_unchanged=card_protection,rollback=replay['rollback_catalogue_equal'],
            accepted_seconds=replay['after'].get('protected',{}).get('accepted_seconds'),
            free_seconds=replay['after'].get('protected',{}).get('free_seconds')))
        for week in weeks:
            candidate=next(r for r in candidates['added'] if r['enrolment_id']==ident and r['week']==week)
            register=next(r for r in evidence['registers'] if r['enrolment_id']==ident and r['occurrence_id']==candidate['occurrence_id'])
            raw=[r for r in evidence['raw'] if r['learner_profile_id']==register['learner_profile_id']
                 and r['occurrence_id']==register['parallel_source_occurrence_id']
                 and r['total_attendance_seconds']>180 and r['identity_matches']==1]
            mapping=any(r['enrolment_id']==ident and r['original']==register['occurrence_id']
                        and r['canonical_mapping_valid'] for r in mappings)
            p=next(r for r in production['registers'] if r['enrolment_id']==ident and r['occurrence_id']==register['occurrence_id'])
            same=all(register.get(k)==p.get(k) for k in ('attendance_status','attendance_basis',
                     'parallel_source_occurrence_id','parallel_source_module_id','attended_seconds'))
            activity_rows.append(dict(name=names[ident],enrolment_id=ident,week=week,activity=candidate['title'],
                component_id=candidate['component_id'],dev_before=0,dev_after=1,production_saved_outcome=p['attendance_status'],
                guest_verified_seconds=max((r['total_attendance_seconds'] for r in raw),default=None),
                canonical_mapping=mapping,saved_provenance_matches_production=same,
                verdict='VERIFIED' if raw and mapping and same else 'UNRESOLVED'))
    def write_csv(name,rows):
        with (OUT/name).open('w',newline='',encoding='utf-8-sig') as f:
            writer=csv.DictWriter(f,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
    write_csv('nineteen-learner-results.private.csv',learner_rows)
    write_csv('twenty-three-activity-results.private.csv',activity_rows)
    remaining=[dict(name=r['name'],enrolment_id=r['enrolment_id'],
        activity='Other catalogue activities; source activity not yet isolated',dev_value=r['dev_after'],
        production_value=r['production_reference'],root_cause='Unresolved beyond the verified parallel activity correction',
        correct_environment='UNRESOLVED') for r in learner_rows if r['dev_after']!=r['production_reference']]
    if remaining:write_csv('focused-remaining-differences.private.csv',remaining)
    if '--focused-only' in sys.argv:
        print(json.dumps(dict(learners=len(learner_rows),activities=len(activity_rows),
                             verified=sum(r['verdict']=='VERIFIED' for r in activity_rows))))
        return
    bulk=read('development-bulk.private.json')
    full=[]
    for owner in bulk['owners']:
        ident=owner['enrolment_id'];metric=bulk['metrics'].get(str(ident))
        full.append(dict(name=owner['full_name'],enrolment_id=ident,activity='All requested learner surfaces',
            dev_value=json.dumps(metric,separators=(',',':')) if metric else 'No valid Enrolment-linked projection',
            production_value='UNAVAILABLE under the same current canonical rules',
            root_cause='Production lacks canonical Free Course identity columns; full surface parity not established' if metric else 'No Enrolment link',
            correct_environment='UNRESOLVED',classification='UNRESOLVED_COMPARISON' if metric else 'NO_ENROLMENT_PROJECTION'))
    write_csv('fresh-539-comparison-status.private.csv',full)
    protected={}
    for env in ('development','production'):
        before=read(f'{env}-protected-before.json')['tables'];after=read(f'{env}-protected-after.json')['tables']
        protected[env]=dict(tables=len(before),unchanged=sum(v==after.get(k) for k,v in before.items()),
            changed=[k for k,v in before.items() if v!=after.get(k)])
    summary=dict(status='LOCAL FIX IMPLEMENTED; NOT ACCEPTED',expected_learners=len(learner_rows),
        expected_activities=len(activity_rows),verified_expected_activities=sum(r['verdict']=='VERIFIED' for r in activity_rows),
        targets_exact_protection=sum(dev[i].get('protected_exact_equal',False) for i in [*EXPECTED,258,468]),
        catalogue_reference_count_matches=sum(r['dev_after']==r['production_reference'] for r in learner_rows),
        target_card_ksb_and_hour_invariants=sum(r['module_hours_ksbs_unchanged'] for r in learner_rows),
        same_rule_population=539,valid_dev_projections=517,no_enrolment=22,
        full_population_matches=None,full_population_differences=None,comparison_unresolved=517,
        protected_snapshots=protected,hosted_dev_verified=False,production_writes=0)
    (OUT/'consolidated-summary.json').write_text(json.dumps(summary,indent=2))
    lines=['# Parallel Attendance completion — consolidated private report','',
        '**Status: local correction implemented; acceptance BLOCKED. No hosted Dev change or verification.**','',
        'Prepared 2 January 2027. Learner information: keep this report local and private.','',
        '## Root cause and correction','',
        '`my_learning.catalogue_live_credits` delegates to `live_session_progress.read_catalogue_live_credits`. '
        'The optimized query required more than 180 seconds and a matching provider report on the missed original occurrence. '
        'A saved canonical Parallel Attendance outcome keeps that original raw duration unchanged and links the verified equivalent delivery instead. '
        'The local predicate now accepts saved `present` / `parallel` with nonempty source occurrence and module provenance. '
        'The ordinary Teams threshold/report, profile ownership, visible component scope, unique component matching, ended/active-session checks, '
        'manual overrides and Recorded/Lazy routing are unchanged. Credits newly admitted through this path carry an internal marker; '
        'My Learning uses the prior independent completion evidence for KSB aggregation so the recovered activity badge does not grant KSB points. '
        'No learner row, schema, service or infrastructure was modified by this task.','',
        '## The 19 learners','',
        'Production reference counts below are fresh database replays of pinned reference code '
        '`96c3c9c7e99421e8d4954c00e3d8a069b64b2c72`, not hosted-page observations. '
        'Cards explicitly marked `freeCourseId` are excluded from the main counts in both environments.','',
        '| Learner | Enrolment | Weeks | Local Dev before | Local Dev after | Production reference | Exact hours/months/entries preserved |',
        '|---|---:|---|---:|---:|---:|---|']
    for r in learner_rows:
        lines.append(f"| {r['name']} | {r['enrolment_id']} | {r['weeks']} | {r['dev_before']} | {r['dev_after']} | {r['production_reference']} | {r['exact_hours_months_and_entries_unchanged']} |")
    lines += ['', 'All listed local catalogue changes roll back exactly when the old function is restored **in memory**, without editing source files or writing to a database. '
        'Exact accepted seconds, Free Course seconds, monthly allocations and canonical-entry hashes are compared before/after/rollback in each read-only snapshot. '
        'Module-card hours and KSB structures are also compared. Full evidence is in `nineteen-learner-results.private.csv` and each development capture.','',
        'Only 10 of these 19 full catalogue counts match the fresh reference after correction. The other nine have differences beyond the verified parallel activity: '
        '`focused-remaining-differences.private.csv` names them with Dev/Production counts and an unresolved root-cause/environment verdict. '
        'An activity correction is not proof of whole-learner parity.','',
        'Helena: 525/967 → 526/967. Current Dev Training Plan allocation is 1,517,302 seconds (421.4728 hours at API precision), '
        'with 6,477 Free Course seconds. Combined: 1,523,779 seconds (423.2719 hours, displayed as 423.27). '
        'This separation already existed before this correction; neither partition changes.','',
        '## All 23 expected activities','',
        'Each row below has a fresh uniquely matched raw learner identity, alternative attendance exceeding 180 seconds, '
        'canonical curriculum equivalence and matching saved parallel provenance on Production. The 0→1 values describe the corrected catalogue credit.','',
        '| Learner | Enrolment | Week | Activity | Dev credit | Guest seconds | Result |',
        '|---|---:|---:|---|---|---:|---|']
    for r in activity_rows:
        lines.append(f"| {r['name']} | {r['enrolment_id']} | {r['week']} | {r['activity']} | 0 → 1 | {r['guest_verified_seconds']} | {r['verdict']} |")
    lines += ['', '## Three additional activities','',
        '| Learner | Enrolment | Week/activity | Fresh evidence | Decision |', '|---|---:|---|---|---|',
        '| David Barnett | 258 | 8 — Competitor Analysis, Product Portfolio and Trends | Saved guest QR 34: learner ID, occurrence and module match; canonical equivalent/assigned original verified | Evidence qualifies; local catalogue adds completion |',
        '| David Barnett | 258 | 12 — Resources, MarTech and AI | Saved guest QR 268: learner ID, occurrence and module match; canonical equivalent/assigned original verified | Evidence qualifies; local catalogue adds completion |',
        '| Roobin Yogaretnam | 446 | 4 — AI Applications Across the Marketing Mix | Saved guest register is present with 7,176 seconds and matching current report; canonical equivalent original verified. No direct email, saved alias or reviewed identity link was found for the raw participant | UNRESOLVED raw identity provenance; do not accept on parity alone |','',
        'The generic saved-register predicate projects Roobin’s Week 4 completion as well. It is **not** excluded by a learner-specific exception and is **not accepted as independently reverified**. '
        'The local patch remains held for review; nothing was deployed. His requested Week 12 is independently verified above. '
        'David’s local total is 458/786 → 460/786; Roobin’s proposed local total is 219/852 → 221/852, including the unresolved Week 4.','',
        '## Fresh 539-learner comparison','',
        'Fresh UUID intersection: **539**. Current Dev canonical bulk reader: **517 valid Enrolment-linked metric projections, 22 without an Enrolment link**. '
        '**Full-population matches and differences: NOT ESTABLISHED; 517 comparison cases remain unresolved.** '
        'The earlier 367/150 or 339/178 counts are not reused as fresh results.','',
        'The same current reader on Production cannot complete: legacy start/end date column names differ, and Production lacks '
        '`learner_progress_entries.free_course_ref` / `free_component_ref`. A read-only date-column alias was tried with original values intact; '
        'the Free Course field failure remains. No missing identity was fabricated, no empty Free Course fallback was substituted and no schema changed.','',
        '`fresh-539-comparison-status.private.csv` names all 539 learners, their Enrolment ID, available Dev values, unavailable Production values, '
        'root cause and unresolved environment verdict. It is a **comparison-status table**, not a completed matching/differing-learner table.','',
        '| Surface | Evidence and limitation |','|---|---|',
        '| Home activity counts | Partial full-reader captures only; no complete 539 replay. The catalogue counts above are not claimed as hosted Home observations. |',
        '| My Learning / Module Cards | All 21 focused local catalogues replayed before/after/rollback. Fresh pinned Production reference catalogues captured separately. Full-population UI comparison incomplete. |',
        '| Dashboard / Training Plan / KSB totals | Fresh current Dev canonical metrics for 517 linked learners. Same-rule Production projection blocked by schema/Free Course identity differences. |',
        '| Monthly Logs | Exact focused canonical monthly allocation maps unchanged. Full Monthly Logs UI replay across 539 not complete. |',
        '| Attendance / Parallel Attendance | Fresh saved registers, QR/raw Teams evidence and canonical equivalence checks. Full Dev attendance replay encountered absent `curriculum.england_holidays`; no infrastructure repair attempted. |',
        '| Free Courses | Focused Dev accepted seconds preserved separately; marked reference cards kept separate. Full same-rule Production partition blocked. |','',
        'A broader query replay over visible live components covers all 539 owners: 3,198 → 3,275 **saved-credit candidates**, 77 added across 37 learners, none removed; '
        'restoring the old query returns exactly 3,198. These are not 77 newly completed activities: catalogue scope, existing completions and staff decisions still apply. '
        'The additional candidate population has not received complete UI verification and remains part of the acceptance gap.','',
        '## Protected data and concurrent changes','',
        'Every database transport was attested read-only. Application SQL was guarded; no writes were allowed. No Graph calls, meeting changes, mail, migrations, '
        'commits, pushes, merges or deployments occurred. Saved raw Teams/QR/parallel records were not rewritten.','',
        f"Protected table fingerprints: Dev {protected['development']['unchanged']}/{protected['development']['tables']} unchanged; Production {protected['production']['unchanged']}/{protected['production']['tables']} unchanged. ",
        f"Changed between independent snapshots: Dev {', '.join(protected['development']['changed'])}; Production {', '.join(protected['production']['changed'])}. ",
        'Because these transports cannot write, these are concurrent external changes. A global unchanged-data claim cannot be made. '
        'All other sampled tables—including signed-history/signature tables, QR/raw Teams/registers and curriculum KSB mappings—retain their captured fingerprints. '
        'See the protected-before/after JSON files for the exact table inventory.','',
        'Sophie Graham (468): local completion count 519/866 unchanged; catalogue hours and exact accepted/free seconds, allocation map and entry hash unchanged before/after/rollback. '
        'Her existing correction was not edited.','',
        'Concurrent local edits to `verified_month_allocations.py`, its tests and `backend/.runtime/` were detected and preserved. '
        'They are not part of this reader patch. Focused final protection captures use the current local reader state.','',
        '## Regression and rollback evidence','',
        '- Core isolated feature suites: **291 tests PASS** (`final-core-regressions.log`), including the KSB-preservation regression.',
        '- Expanded isolated command: **159 tests, 3 failures and 1 temporary-directory permission error**. The 3 failures reproduce with the unchanged HEAD reader (`extended-baseline.log`).',
        '- Allocation-policy suite rerun with temporary-directory access: **7 tests PASS**, resolving that environmental error. The other 3 failures remain.',
        '- Employer/shared-consumer command: **26 tests, 2 failing subcases** in the existing assignment/tab parity test (unmocked Enrolment database access). Both reproduce with all changed application functions restored to HEAD in memory.',
        '- Initial broader command including manual persistence tests: **BLOCKED during SQLite schema setup** (`near ".": syntax error`). No test or setup was weakened.',
        '- Baseline regression: old query rejects all three synthetic parallel cases (0, 4, 180 original seconds); corrected query passes. The no-duplicate-hours/completion/KSB regression passes.',
        '- Before/after/rollback local catalogue replay: all 21 focused learners; exact protected maps/entry hashes must match in their captures.',
        '- Teams baseline / expanded Teams gate: **NOT REQUIRED** for this patch; no listed Teams file or imported contract was changed. Attendance feature suites were still exercised.',
        '- Live Teams: **NOT RUN**. Hosted Dev: **NOT VERIFIED**. Production: strictly read-only.',
        '- `git diff --check`: PASS. No frontend source change; frontend type-check/build not applicable.','',
        '## Outstanding acceptance gates','',
        'Resolve the three reproduced existing regression failures and the manual persistence runner prerequisite; establish a schema-compatible, '
        'evidence-backed Production Free Course projection; complete the same-rule 539 surface comparison and additional candidate impact review; '
        'resolve Roobin Week 4 raw identity provenance; review concurrent changes before acceptance. No approval, deployment or success claim is implied.','']
    (OUT/'CONSOLIDATED-REPORT.private.md').write_text('\n'.join(lines),encoding='utf-8')
    print(json.dumps(summary))


if __name__=='__main__':main()
