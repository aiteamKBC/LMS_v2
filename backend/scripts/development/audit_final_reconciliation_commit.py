"""Independent read-only census and prior-repair verification after recovery."""
import argparse
import ast
import csv
from datetime import datetime
import hashlib
import importlib.util
from collections import Counter, defaultdict
from decimal import Decimal
import json
from pathlib import Path
from final_reconciliation_guard import connect, read, save, require, selected, TABLES
from final_reconciliation_guard import ROOT
from restore_production_plan_coverage import secure_folder
from psycopg import sql


def historical_value_equal(key, old, current):
    if old == current:
        return True
    if old is None or current is None:
        return False
    if key in ('submitted_at', 'deleted_at'):
        return datetime.fromisoformat(str(old)) == datetime.fromisoformat(str(current))
    if key == 'expected_otjh':
        return Decimal(str(old)) == Decimal(str(current))
    return False


def serializer_checks(sources, targets):
    """Execute the actual pure serializer; this is not an authenticated API call."""
    path = ROOT / 'backend/learner_api/assignment_attempts.py'
    spec = importlib.util.spec_from_file_location('reconciliation_attempts', path)
    attempts = importlib.util.module_from_spec(spec); spec.loader.exec_module(attempts)
    serializer = ROOT / 'backend/learner_api/extra_activity_store.py'
    tree = ast.parse(serializer.read_text(encoding='utf-8'))
    names = {'_mapping', 'document', 'serialise_submission'}
    nodes = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in names
             or isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == 'API_STATUS' for t in n.targets)]
    require(len(nodes) == 4, 'Serializer extraction changed')
    scope = {'json': json, 'Decimal': Decimal, 'submission_attempts': attempts.submission_attempts}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(serializer), 'exec'), scope)
    results = []
    for target in targets:
        source = sources[target['source_reflection_id']]
        row = dict(target)
        for k in ('reviewed_at', 'submitted_at'):
            row[k] = datetime.fromisoformat(row[k]) if row.get(k) else None
        result = scope['serialise_submission'](row)
        checks = {'status': result['status'] == source['status'],
                  'hours': Decimal(result['actualTimeHours']) == Decimal(str(source['actual_time_hours'] or 0)),
                  'feedback': result['coachFeedback'] == (source.get('coach_feedback') or ''),
                  'reviewer': result['reviewedBy'] == (source.get('reviewed_by') or ''),
                  'grade': source.get('quality_score') is None or str(result.get('qualityScore')) == str(source['quality_score'])}
        for output, saved in (('reviewedAt', 'reviewed_at'), ('submittedAt', 'submitted_at')):
            checks[saved] = ((datetime.fromisoformat(result[output]) if result.get(output) else None)
                             == (datetime.fromisoformat(source[saved]) if source.get(saved) else None))
        draft_time_preserved = (source['status'] == 'draft' and target.get('submitted_at') is None
                                and (target.get('reflection_payload') or {}).get('submitted_at') == source.get('submitted_at'))
        if draft_time_preserved:
            checks['submitted_at'] = True
        results.append({'source_id': source['id'], 'extra_id': target['id'], 'checks': checks, 'native_draft_time_preserved': draft_time_preserved})
    return {'qualification': 'Actual pure serializer functions; no HTTP authentication/UI/storage verification',
            'source_sha256': hashlib.sha256(serializer.read_bytes()).hexdigest(), 'results': results,
            'failed': sum(not all(r['checks'].values()) for r in results)}


def inventory(env, baseline):
    db = connect(env)
    try:
        owners = db.execute('SELECT id,uuid::text,enrolment_id,learner_type FROM ONLY "Learner".learners').fetchall()
        join = 's.learner_id=l.enrolment_id::text' if env == 'production' else 's.learner_id=l.id'
        records = db.execute('''SELECT l.uuid::text, (to_jsonb(s)-ARRAY['full_submission','learning_reflection','coach_feedback','quality_check_result','learner_name','programme_name']) ||
          jsonb_build_object('hashes',(SELECT jsonb_object_agg(k,md5(v::text)) FROM jsonb_each(to_jsonb(s)) e(k,v))) r
          FROM "Learner".learning_reflection_submissions s LEFT JOIN ONLY "Learner".learners l ON ''' + join + ' AND s.learner_kind=l.learner_type').fetchall()
        counts = {}
        for table in baseline['table_counts']:
            counts[table] = db.execute(sql.SQL('SELECT count(*) n FROM {}').format(sql.Identifier('Learner', table))).fetchone()['n']
        extras = db.execute('SELECT to_jsonb(e) r FROM "Learner".extra_activities e').fetchall() if env == 'development' else []
        extra_sources = db.execute("SELECT to_jsonb(s) r FROM \"Learner\".learning_reflection_submissions s WHERE activity_type='extra_activity'").fetchall() if env == 'production' else []
        evidence = db.execute('SELECT to_jsonb(e) r FROM "Learner".evidence_files e').fetchall()
        return dict(owners=owners, submissions=records, counts=counts, extras=extras, evidence=evidence,
                    extra_sources=extra_sources, captured_at=datetime.now().astimezone().isoformat())
    finally:
        db.close()


def main():
    ap = argparse.ArgumentParser(); ap.add_argument('audit', type=Path); ap.add_argument('batches', nargs='+', type=Path)
    args = ap.parse_args(); folder = secure_folder('final-learning-postcommit')
    snapshots = {}
    for env in ('production', 'development'):
        snapshots[env] = inventory(env, read(args.audit / (env + '-integrity.private.json')))
        save(folder, env + '-inventory.private.json', snapshots[env])
        print(json.dumps({'stage': 'independent_inventory', 'environment': env}), flush=True)
    p, d = snapshots['production'], snapshots['development']
    population = sorted({r['uuid'] for r in p['owners']} & {r['uuid'] for r in d['owners']})
    require(len(population) == 538, 'Shared population changed')
    pi = {r['r']['id']: r for r in p['submissions'] if r['uuid'] in population}
    di = {r['r']['id']: r for r in d['submissions']}
    do = {r['id']: r['uuid'] for r in d['owners']}
    extras = defaultdict(list)
    for row in d['extras']:
        r = row['r']
        if r['source_reflection_id']:
            extras[r['source_reflection_id']].append(r)
    ledger = []; per_learner = {u: Counter() for u in population}
    field_differences = []
    extra_differences = []
    full_extra_sources = {r['r']['id']:r['r'] for r in p['extra_sources']}
    architecture = {'learner_id', 'legacy_enrolment_id', 'enrolment_id', 'learner_name', 'programme_name', 'plan_component_id', 'monthly_target_id', 'progress_entry_id'}
    for sid, source in pi.items():
        s = source['r']; target = di.get(sid); migrated = extras.get(sid, [])
        require(len(migrated) <= 1, 'Duplicate migration source')
        category = 'same_id' if target else 'migration_only' if migrated else 'unrepresented'
        issues = []
        if target:
            if target['uuid'] != source['uuid']: issues.append('owner')
            changed = sorted(k for k in s['hashes'].keys() & target['r']['hashes'].keys() - architecture if s['hashes'][k] != target['r']['hashes'][k])
            if changed: field_differences.append({'submission_id': sid, 'fields': changed})
            for k in ('status', 'quality_score', 'coach_feedback', 'reviewed_at', 'reviewed_by'):
                if k in target['r']['hashes'] and s['hashes'].get(k) != target['r']['hashes'][k]: issues.append(k)
        if migrated:
            e = migrated[0]
            if do.get(e['learner_id']) != source['uuid']: issues.append('extra_owner')
            expected = {'draft': 'draft', 'submitted_for_tutor_review': 'pending', 'accepted': 'approved', 'returned': 'returned'}.get(s['status'])
            if expected and e['status'] != expected: issues.append('extra_status')
            payload = e.get('reflection_payload') or {}
            if payload.get('id') != sid: issues.append('extra_lineage')
            if Decimal(str(s['actual_time_hours'] or 0)) * 60 != Decimal(str(e['requested_minutes'])): issues.append('extra_requested_minutes')
            full_source = full_extra_sources[sid]
            changed = sorted(k for k in full_source.keys() - architecture
                             if full_source[k] != payload.get(k) and not (k not in payload and full_source[k] in (None, '', [], {})))
            review = {k: e.get(target_field) for k,target_field in [('coach_feedback','review_note'),('reviewed_by','reviewed_by'),('reviewed_at','reviewed_at')]}
            changed_review = [k for k,v in review.items() if (v or '') != (full_source.get(k) or '')]
            if changed or changed_review:
                classification = 'UNRESOLVED'
                if not changed_review and set(changed) <= {'submitted_at', 'reviewed_at'}:
                    if all(datetime.fromisoformat(payload[k]) == datetime.fromisoformat(full_source[k]).replace(microsecond=datetime.fromisoformat(full_source[k]).microsecond // 1000 * 1000) for k in changed):
                        classification = 'historical_json_millisecond_precision_native_columns_preserved'
                if not changed_review and e.get('version', 0) > 0 and set(changed) <= {'status', 'coach_feedback', 'reviewed_by', 'reviewed_at'} and e['status'] == expected:
                    classification = 'original_snapshot_preserved_current_native_review_matches_source'
                extra_differences.append({'submission_id':sid, 'extra_id':e['id'], 'fields':changed, 'review_fields':changed_review, 'development_version':e.get('version'), 'classification':classification})
                if classification == 'UNRESOLVED': issues.append('extra_payload_or_review')
            if target and target['r']['progress_entry_id'] and e['progress_entry_id'] and target['r']['progress_entry_id'] != e['progress_entry_id']: issues.append('two_progress_pointers')
        row = {'submission_id': sid, 'learner_uuid': source['uuid'], 'representation': category, 'issues': issues}
        ledger.append(row); per_learner[source['uuid']][category] += 1
        per_learner[source['uuid']]['issues'] += len(issues)
    baseline_d = {r['r']['id']: r['r'] for r in read(args.audit / 'development-submissions.private.json')}
    baseline_p = {r['r']['id']: r['r'] for r in read(args.audit / 'production-submissions.private.json')}
    old_d_changed = [sid for sid, r in baseline_d.items() if sid not in di or r['hashes'] != di[sid]['r']['hashes']]
    current_p_all = {r['r']['id']: r['r'] for r in p['submissions']}
    source_changed = [sid for sid, r in baseline_p.items() if sid not in current_p_all or r['hashes'] != current_p_all[sid]['hashes']]
    private_root = args.audit.parent
    quiet = private_root / 'assignment-evidence-quiet-20261227T085638191026Z'
    repairs = read(quiet / 'evidence-lineage-manifest.private.json')
    evidence_index = {r['r']['id']: r['r'] for r in d['evidence']}
    # Manifest shape is checked explicitly, never infer relationships by filename.
    if isinstance(repairs, dict):
        repairs = repairs.get('repairs') or repairs.get('operations') or repairs.get('items')
    require(isinstance(repairs, list) and len(repairs) == 77, 'Prior evidence manifest shape changed')
    evidence_failed = [r['after']['id'] for r in repairs if evidence_index.get(r['after']['id']) != r['after']]
    db = connect('development'); postimage_failures = []; held = []; batches = []; restored_cases = set(); new_progress_ids = []; case_batches = {}; ksb_changes = []; native_targets = []; native_sources = {}
    try:
        final_images = {}
        for batch in args.batches:
            manifest = read(batch / 'manifest.private.json'); receipt = read(batch / 'commit.json')
            require(receipt['committed'] and receipt['status'] == 'PASS', 'Batch not committed and verified')
            for r in read(batch / 'apply-postimages.private.json'):
                key = (r['table'], tuple(r['row'][k] for k in TABLES[r['table']][2]))
                if key in final_images:
                    require(r['before'] == final_images[key]['row'], 'Overlapping repair preimage does not match prior verified postimage')
                final_images[key] = r
                if r['table'] == 'progress' and r['before'] is None:
                    new_progress_ids.append(r['row']['id'])
                if r['table'] == 'extras':
                    native_targets.append(r['row'])
            held.extend(manifest['held']); batches.append({'folder': str(batch), 'receipt': receipt})
            restored_cases.update(r['case'] for r in manifest['operations'] if r.get('case'))
            case_batches.update({r['case']: str(batch) for r in manifest['operations'] if r.get('case')})
            ksb_changes.extend({'batch': str(batch), **r} for r in manifest['operations'] if r['table'] == 'ksb')
            native_sources.update({r['id']:r for g in manifest['source_guards'] if g['table'] == 'learning_reflection_submissions' for r in g['rows']})
        for r in final_images.values():
            if selected(db, r['table'], r['row']) != r['row']: postimage_failures.append({'table':r['table'], 'keys':{k:r['row'][k] for k in TABLES[r['table']][2]}})
        native_targets = list({r['id']:r for r in native_targets}.values())
        unresolved = [r for r in read(args.audit / 'ksb-actions.private.json') if r['status'] == 'BLOCKED']
        unresolved_changed = []
        resolved_ksb_changes = []
        for r in unresolved:
            current = [v['r'] for v in db.execute('SELECT to_jsonb(k) r FROM "Learner".ksb_learner_progress k WHERE progress_id=%s ORDER BY position', [r['development_progress']])]
            baseline_ksb = sorted(r['development_ksb'], key=lambda k: k['position'])
            authorized = [v['row'] for v in final_images.values() if v['table']=='ksb' and v['before'] is None and v['row']['progress_id']==r['development_progress']]
            if current != baseline_ksb:
                expected = sorted(baseline_ksb+authorized,key=lambda k:k['position'])
                if authorized and current == expected:
                    resolved_ksb_changes.append({'submission':r['submission'],'progress_id':r['development_progress'],'restored_links':len(authorized)})
                else:
                    unresolved_changed.append(r['submission'])
        ownership = db.execute('''SELECT
          (SELECT count(*) FROM "Learner".learning_reflection_submissions s LEFT JOIN "Learner".learner_progress_entries p ON p.id=s.progress_entry_id WHERE s.progress_entry_id IS NOT NULL AND (p.id IS NULL OR p.learner_id<>s.learner_id)) submission_progress,
          (SELECT count(*) FROM "Learner".extra_activities e LEFT JOIN "Learner".learner_progress_entries p ON p.id=e.progress_entry_id WHERE e.progress_entry_id IS NOT NULL AND (p.id IS NULL OR p.learner_id<>e.learner_id)) extra_progress,
          (SELECT count(*) FROM "Learner".evidence_files e LEFT JOIN "Learner".learner_progress_entries p ON p.id=e.progress_entry_id WHERE e.progress_entry_id IS NOT NULL AND (p.id IS NULL OR p.learner_id<>e.learner_profile_id)) evidence_progress''').fetchone()
        new_credit = db.execute('''SELECT count(*) entries,count(*) FILTER(WHERE accepted AND deleted_at IS NULL) accepted_entries,
            coalesce(sum(actual_seconds),0) seconds,count(DISTINCT canonical_activity_key) canonical_keys
            FROM "Learner".learner_progress_entries WHERE id=ANY(%s)''', [new_progress_ids]).fetchone()
        new_ksb_duplicates = db.execute('''SELECT count(*) n FROM (SELECT progress_id,standard_ksb_id FROM "Learner".ksb_learner_progress
            WHERE progress_id=ANY(%s) AND NOT is_excluded GROUP BY 1,2 HAVING count(*)>1) x''', [new_progress_ids]).fetchone()['n']
        hours = db.execute('''SELECT l.uuid::text,count(p.id) progress_count,
          coalesce(sum(p.actual_seconds) FILTER(WHERE p.accepted AND p.deleted_at IS NULL),0) accepted_seconds,
          coalesce(sum(p.actual_seconds) FILTER(WHERE p.id=ANY(%s)),0) added_seconds
          FROM ONLY "Learner".learners l LEFT JOIN "Learner".learner_progress_entries p ON p.learner_id=l.id
          WHERE l.uuid::text=ANY(%s) GROUP BY l.uuid''', [new_progress_ids, population]).fetchall()
        for h in hours:
            per_learner[h['uuid']].update({k:v for k,v in h.items() if k!='uuid'})
        native = {r['sid']:r['r']['id'] for r in read(args.audit / 'development-case-links.private.json')['progress']}
        native_reused = sum(sid in di and di[sid]['r']['progress_entry_id'] == pid for sid,pid in native.items())
        old_progress = {r['id']:r for r in read(args.audit / 'development-integrity.private.json')['progress']}
        for item in read(args.audit / 'development-case-links.private.json')['progress']:
            old_progress[item['r']['id']] = item['r']
        current_progress = {r['r']['id']:r['r'] for r in db.execute('SELECT to_jsonb(p) r FROM "Learner".learner_progress_entries p WHERE id=ANY(%s)', [list(old_progress)])}
        historical_progress_changes = [{'progress_id':i, 'fields':[k for k,v in r.items() if not historical_value_equal(k, v, (current_progress.get(i) or {}).get(k))]}
                                       for i,r in old_progress.items() if any(not historical_value_equal(k, v, (current_progress.get(i) or {}).get(k)) for k,v in r.items())]
        duplicate_canonical = db.execute('''SELECT p.learner_id,p.canonical_activity_key,array_agg(p.id ORDER BY p.id) progress_ids
          FROM "Learner".learner_progress_entries p JOIN ONLY "Learner".learners l ON l.id=p.learner_id
          WHERE l.uuid::text=ANY(%s) AND p.accepted AND p.deleted_at IS NULL AND coalesce(p.canonical_activity_key,'')<>''
          GROUP BY p.learner_id,p.canonical_activity_key HAVING count(*)>1''', [population]).fetchall()
        duplicate_ksb = db.execute('''SELECT k.progress_id,k.standard_ksb_id,array_agg(k.position ORDER BY k.position) positions
          FROM "Learner".ksb_learner_progress k JOIN "Learner".learner_progress_entries p ON p.id=k.progress_id
          JOIN ONLY "Learner".learners l ON l.id=p.learner_id
          WHERE l.uuid::text=ANY(%s) AND p.accepted AND p.deleted_at IS NULL AND NOT k.is_excluded AND k.standard_ksb_id IS NOT NULL
          GROUP BY k.progress_id,k.standard_ksb_id HAVING count(*)>1''', [population]).fetchall()
        plan_ownership = db.execute('''SELECT
          (SELECT count(*) FROM "Learner".learning_reflection_submissions s
           LEFT JOIN "Learner".learner_training_plan_components c ON c.id=s.plan_component_id
           LEFT JOIN "Learner".learner_training_plan_weeks w ON w.id=c.plan_week_id
           LEFT JOIN "Learner".learner_training_plan_modules m ON m.id=w.plan_module_id
           WHERE s.plan_component_id IS NOT NULL AND (m.learner_id IS NULL OR m.learner_id<>s.learner_id)) submission_plan,
          (SELECT count(*) FROM "Learner".evidence_files e
           LEFT JOIN "Learner".learner_training_plan_components c ON c.id=e.plan_component_id
           LEFT JOIN "Learner".learner_training_plan_weeks w ON w.id=c.plan_week_id
           LEFT JOIN "Learner".learner_training_plan_modules m ON m.id=w.plan_module_id
           WHERE e.plan_component_id IS NOT NULL AND (m.learner_id IS NULL OR m.learner_id<>e.learner_profile_id)) evidence_plan''').fetchone()
    finally:
        db.close()
    summary = {'shared_learners': len(population), 'source_population': len(pi), 'representations': dict(Counter(r['representation'] for r in ledger)), 'record_issue_counts': dict(Counter(k for r in ledger for k in r['issues'])), 'old_development_submissions_changed': len(old_d_changed), 'source_submissions_changed': len(source_changed), 'prior_77_evidence_failures': len(evidence_failed), 'postimage_failures': len(postimage_failures), 'six_unresolved_ksb_cases_changed': len(unresolved_changed), 'ownership': ownership, 'common_field_differences': len(field_differences), 'workstream': 'OPEN; acceptance BLOCKED', 'batches': batches, 'held_cases': len(held)}
    save(folder, 'summary.json', summary)
    summary.update(new_accepted_credit=new_credit, new_ksb_duplicate_definitions=new_ksb_duplicates, native_progress_reused=native_reused)
    summary.update(duplicate_active_canonical_keys=len(duplicate_canonical), duplicate_active_ksb_definitions=len(duplicate_ksb), plan_ownership=plan_ownership)
    summary.update(historical_linked_progress_checked=len(old_progress), historical_linked_progress_changes=len(historical_progress_changes))
    summary.update(authorized_previous_ksb_cases_resolved=len(resolved_ksb_changes), authorized_previous_ksb_links_restored=sum(r['restored_links'] for r in resolved_ksb_changes))
    save(folder, 'authorized-previous-ksb-resolution.private.json', resolved_ksb_changes)
    save(folder, 'historical-progress-differences.private.json', historical_progress_changes)
    save(folder, 'duplicate-candidates.private.json', {'canonical': duplicate_canonical, 'ksb': duplicate_ksb})
    summary['extra_payload_or_review_differences'] = len(extra_differences)
    save(folder, 'extra-payload-differences.private.json', extra_differences)
    adapters = serializer_checks(full_extra_sources, [r['r'] for r in d['extras'] if r['r']['source_reflection_id'] in full_extra_sources])
    save(folder, 'extra-serializer-checks.private.json', adapters)
    summary['extra_serializer_checked'] = len(adapters['results'])
    summary['extra_serializer_failures'] = adapters['failed']
    save(folder, 'per-record.private.json', ledger)
    save(folder, 'per-learner.private.json', [{'learner_uuid': u, **dict(v)} for u, v in per_learner.items()])
    with (folder / 'per-learner.private.csv').open('w', newline='', encoding='utf-8') as out:
        fields = ['learner_uuid', 'same_id', 'migration_only', 'unrepresented', 'issues', 'progress_count', 'accepted_seconds', 'added_seconds']
        writer = csv.DictWriter(out, fieldnames=fields); writer.writeheader()
        writer.writerows({'learner_uuid': u, **{k: v.get(k, 0) for k in fields[1:]}} for u,v in per_learner.items())
    save(folder, 'remaining.private.json', {'held': held, 'field_differences': field_differences, 'old_dev_changed': old_d_changed, 'source_changed': source_changed, 'evidence_failures': evidence_failed, 'postimage_failures': postimage_failures, 'unresolved_changed': unresolved_changed})
    held = [r for r in held if r['case'] not in restored_cases]
    summary['held_cases'] = len(held)
    save(folder, 'summary.json', summary)
    save(folder, 'remaining.private.json', {'held': held, 'field_differences': field_differences, 'old_dev_changed': old_d_changed, 'source_changed': source_changed, 'evidence_failures': evidence_failed, 'postimage_failures': postimage_failures, 'unresolved_changed': unresolved_changed})
    held_by_case = {r['case']:r for r in held}
    action_rows = []
    for r in read(args.audit / 'actionable-cases.private.json'):
        applied = r['case'] in restored_cases
        action_rows.append({'case': r['case'], 'submission_id': r['submission_id'], 'learner_uuid': r['learner_uuid'],
             'result': 'APPLIED_AND_READ_BACK' if applied else 'HELD',
             'correct_environment': r['correct_environment'],
             'evidence': case_batches.get(r['case'], str(args.audit / 'actionable-cases.private.json')),
             'remaining_action': (('Source attachment names still have an unresolved or ambiguous binding; retain known file IDs and do not invent a relationship. ' if r['ambiguous_or_missing_reference_count'] else '') + 'Database correction verified; attachment bytes and authenticated views remain unverified.') if applied else held_by_case.get(r['case'], {}).get('reason', r['recommendation'])})
    save(folder, 'actionable-records.private.json', action_rows)
    with (folder / 'actionable-records.private.csv').open('w', newline='', encoding='utf-8') as out:
        writer = csv.DictWriter(out, fieldnames=list(action_rows[0])); writer.writeheader(); writer.writerows(action_rows)
    save(folder, 'ksb-corrections.private.json', ksb_changes)
    save(folder, 'six-unresolved-ksb-cases.private.json', unresolved)
    identity_before = {r['id']:r for r in read(args.audit / 'development-owners.private.json')}
    check = connect('development')
    try:
        identity_after = {r['id']:r for r in check.execute('SELECT id,uuid::text,enrolment_id,learner_type,programme_id,cohort_id,group_id FROM ONLY "Learner".learners')}
    finally:
        check.close()
    identity_changes = [{'before':r,'after':identity_after.get(i),'fields':[k for k in r if r[k] != (identity_after.get(i) or {}).get(k)]} for i,r in identity_before.items() if r != identity_after.get(i)]
    save(folder, 'external-learner-relationship-changes.private.json', identity_changes)
    summary['external_learner_relationship_changes'] = len(identity_changes)
    new_owners = [r for i,r in identity_after.items() if i not in identity_before]
    save(folder, 'external-new-development-owners.private.json', new_owners)
    summary['external_new_development_owners'] = len(new_owners)
    save(folder, 'summary.json', summary)
    totals = {env: {t: {'before': read(args.audit / (env + '-integrity.private.json'))['table_counts'][t], 'after': n} for t, n in snap['counts'].items()} for env, snap in snapshots.items()}
    save(folder, 'table-totals.json', totals)
    print(json.dumps({'folder': str(folder), **summary}, default=str), flush=True)


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print(json.dumps({'status': 'BLOCKED', 'error': type(error).__name__, 'guard': str(error) if isinstance(error, RuntimeError) else None, 'sqlstate': getattr(error, 'sqlstate', None)}), flush=True)
        raise SystemExit(1)
