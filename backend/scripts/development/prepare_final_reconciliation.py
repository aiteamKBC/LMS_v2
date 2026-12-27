"""Prepare only the explicitly audited learning-record correction population."""
import argparse
from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal
import json
import os
from pathlib import Path
import sys

from final_reconciliation_guard import connect, require, read, save, digest, selected, ROOT
from restore_production_plan_coverage import secure_folder
from psycopg import sql
from psycopg.rows import tuple_row
sys.path.insert(0, str(ROOT / 'backend'))
from learner_api.ksb_definition_links import assigned_definition_ids


def row(db, schema, table, keys, values):
    where = sql.SQL(' AND ').join(sql.SQL('{}=%s').format(sql.Identifier(k)) for k in keys)
    values = db.execute(sql.SQL('SELECT to_jsonb(t) r FROM {} t WHERE {}').format(
        sql.Identifier(schema, table), where), values).fetchall()
    require(len(values) == 1, 'Exact source/dependency row required')
    return values[0]['r']


class Builder:
    def __init__(self, audit, prefix):
        self.audit = audit
        self.folder = secure_folder(prefix)
        self.p, self.d = connect('production'), connect('development')
        self.operations, self.held = [], []
        self.guards = {'source_guards': {}, 'dev_guards': {}}
        self.owners = set()
        self.extra_sources = []
        self.absences = []
        self.duration_exception = None

    def guard(self, side, schema, table, keys, value):
        key = (schema, table, tuple(keys))
        self.guards[side].setdefault(key, {})[tuple(str(value[k]) for k in keys)] = value

    def owner(self, uuid):
        p = row(self.p, 'Learner', 'learners', ['uuid'], [uuid])
        d = row(self.d, 'Learner', 'learners', ['uuid'], [uuid])
        require(p['learner_type'] == d['learner_type'], 'Learner kind changed')
        self.guard('source_guards', 'Learner', 'learners', ['id'], p)
        self.guard('dev_guards', 'Learner', 'learners', ['id'], d)
        self.owners.add(d['id'])
        return p, d

    def source_submission(self, sid, uuid):
        p, d = self.owner(uuid)
        s = row(self.p, 'Learner', 'learning_reflection_submissions', ['id'], [sid])
        require(str(s['learner_id']) == str(p['enrolment_id']) and s['learner_kind'] == p['learner_type'], 'Source submission owner differs')
        self.guard('source_guards', 'Learner', 'learning_reflection_submissions', ['id'], s)
        return s, p, d

    def finish(self):
        result = {'audit': str(self.audit), 'created_at': datetime.now(timezone.utc).isoformat(),
                  'operations': self.operations, 'owners': sorted(self.owners),
                  'held': self.held, 'extra_scope_sources': self.extra_sources}
        result['absence_guards'] = self.absences
        if self.duration_exception:
            result['duration_exception'] = self.duration_exception
        for side, groups in self.guards.items():
            result[side] = [{'schema': s, 'table': t, 'keys': list(k), 'rows': list(v.values())}
                            for (s, t, k), v in groups.items()]
        save(self.folder, 'manifest.private.json', result)
        self.p.close(); self.d.close()
        print(json.dumps({'folder': str(self.folder), 'operations': len(self.operations),
                          'held': len(self.held), 'digest': digest(result)}), flush=True)
        return self.folder


def prepare_ksb(audit):
    b = Builder(audit, 'final-learning-ksb')
    actions = read(audit / 'ksb-actions.private.json')
    unresolved = {r['development_progress'] for r in actions if r['status'] == 'BLOCKED'}
    require(len(unresolved) == 6, 'Unresolved mapping population changed')
    candidates = read(audit / 'missing-native-ksb-actions.private.json')
    for action in actions:
        if action['production_codes_match_saved_selection'] and not action['development_ksb']:
            candidates.extend({'submission_id': action['submission'],
                               'source_progress_id': action['production_progress'],
                               'development_progress_id': action['development_progress'],
                               'source_mapping': r} for r in action['production_ksb'])
    require(len(candidates) == 40, 'Expected forty exact historical mappings')
    ledger = {r['submission_id']: r for r in read(audit / 'current-population-ledger.private.json')}
    seen = set()
    for c in candidates:
        sid = c['submission_id']; dp = c['development_progress_id']
        require(dp not in unresolved, 'Unresolved mapping is excluded')
        s, po, owner = b.source_submission(sid, ledger[sid]['learner_uuid'])
        source = row(b.p, 'Learner', 'learner_progress_ksbs', ['progress_id', 'position'],
                     [c['source_progress_id'], c['source_mapping']['position']])
        require(source == c['source_mapping'], 'Historical KSB source drift')
        progress = row(b.d, 'Learner', 'learner_progress_entries', ['id'], [dp])
        source_progress = row(b.p, 'Learner', 'learner_progress_entries', ['id'], [c['source_progress_id']])
        require(progress['learner_id'] == owner['id'] and source_progress['learner_id'] == po['id'], 'KSB progress ownership differs')
        require(progress['accepted'] == source_progress['accepted'] and progress['deleted_at'] is None, 'KSB credit eligibility differs')
        native = (progress.get('source_payload') or {}).get('production_native_restore') or {}
        target_submission = selected(b.d, 'submissions', {'id': sid})
        require(native.get('source_progress_id') == source_progress['id'] or
                (target_submission and target_submission['progress_entry_id'] == dp and
                 source['ksb_code'] in (s.get('ksb_codes') or [])), 'Unverified historical progress lineage')
        b.guard('source_guards', 'Learner', 'learner_progress_entries', ['id'], source_progress)
        b.guard('source_guards', 'Learner', 'learner_progress_ksbs', ['progress_id', 'position'], source)
        b.guard('dev_guards', 'Learner', 'learner_progress_entries', ['id'], progress)
        if target_submission:
            b.guard('dev_guards', 'Learner', 'learning_reflection_submissions', ['id'], target_submission)
        code = source['ksb_code'].strip().upper()
        require(not b.d.execute('SELECT 1 FROM "Learner".ksb_learner_progress WHERE progress_id=%s AND (position=%s OR ksb_code=%s)', [dp, source['position'], code]).fetchone(), 'KSB already represented')
        require((dp, source['position']) not in seen, 'Duplicate KSB manifest')
        seen.add((dp, source['position']))
        with b.d.cursor(row_factory=tuple_row) as cur:
            definitions = assigned_definition_ids(cur, [owner['id']], [{'ksb_code': code}])
        definition = definitions.get((owner['id'], code))
        require(definition is not None, 'Assigned standard mapping is ambiguous')
        b.guard('dev_guards', 'curriculum', 'ksb_standard_definitions', ['id'],
                row(b.d, 'curriculum', 'ksb_standard_definitions', ['id'], [definition]))
        target = {k: source[k] for k in ('position', 'ksb_code', 'weight')}
        target.update({k: source.get(k) or '' for k in ('ksb_description', 'source_type', 'source_id', 'classification', 'weight_class')})
        target.update(progress_id=dp, standard_ksb_id=definition,
                      legacy_definition_snapshot=source, is_excluded=False)
        b.operations.append({'table': 'ksb', 'mode': 'insert', 'data': target})
    weights = 0
    for c in actions:
        if not c['saved_weight_differences']:
            continue
        require(c['development_progress'] not in unresolved, 'Unresolved weight case is excluded')
        s, _, owner = b.source_submission(c['submission'], c['learner_uuid'])
        ds = selected(b.d, 'submissions', {'id': s['id']})
        require(ds and ds['learner_id'] == owner['id'] and ds['progress_entry_id'] == c['development_progress'], 'Weight submission lineage drift')
        b.guard('dev_guards', 'Learner', 'learning_reflection_submissions', ['id'], ds)
        for change in c['saved_weight_differences']:
            require((s.get('ksb_weights') or {}).get(change['code']) == change['saved'] and
                    (ds.get('ksb_weights') or {}).get(change['code']) == change['saved'], 'Saved weight authority changed')
            current = b.d.execute('SELECT to_jsonb(k) r FROM "Learner".ksb_learner_progress k WHERE progress_id=%s AND ksb_code=%s', [c['development_progress'], change['code']]).fetchall()
            require(len(current) == 1 and current[0]['r']['weight'] == change['development'], 'Weight preimage changed')
            b.operations.append({'table': 'ksb', 'mode': 'update', 'before': current[0]['r'], 'changes': {'weight': change['saved']}})
            weights += 1
    require(weights == 10, 'Expected ten exact weight corrections')
    return b.finish()


def owned_plan(b, owner, component):
    if not component:
        return None
    rows = b.d.execute('''SELECT c.id FROM "Learner".learner_training_plan_components c
        JOIN "Learner".learner_training_plan_weeks w ON w.id=c.plan_week_id
        JOIN "Learner".learner_training_plan_modules m ON m.id=w.plan_module_id
        WHERE m.learner_id=%s AND c.curriculum_component_id=%s''', [owner, component]).fetchall()
    require(len(rows) <= 1, 'Ambiguous owned plan')
    if not rows:
        return None
    c = row(b.d, 'Learner', 'learner_training_plan_components', ['id'], [rows[0]['id']])
    w = row(b.d, 'Learner', 'learner_training_plan_weeks', ['id'], [c['plan_week_id']])
    m = row(b.d, 'Learner', 'learner_training_plan_modules', ['id'], [w['plan_module_id']])
    for table, value in [('learner_training_plan_components', c), ('learner_training_plan_weeks', w), ('learner_training_plan_modules', m)]:
        b.guard('dev_guards', 'Learner', table, ['id'], value)
    return c['id']


def columns(db, table):
    return {r['column_name'] for r in db.execute("SELECT column_name FROM information_schema.columns WHERE table_schema='Learner' AND table_name=%s", [table])}


def evidence(b, case, s, po, owner, progress=None):
    cols = columns(b.d, 'evidence_files')
    for ref in case['attachment_identity_checks']:
        source = row(b.p, 'Learner', 'evidence_files', ['id'], [ref['evidence_id']])
        require(str(source['learner_id']) == str(po['enrolment_id']) and source['learner_kind'] == po['learner_type'], 'Evidence source owner differs')
        require(source['section_ref'] == s['activity_id'] or (source['component_ref'] and source['component_ref'] == s['component_ref']), 'Evidence context is not verified')
        b.guard('source_guards', 'Learner', 'evidence_files', ['id'], source)
        target = selected(b.d, 'evidence', source)
        mapped = None
        if source['progress_entry_id']:
            require(progress is not None and source['progress_entry_id'] == s['progress_entry_id'], 'Historical evidence progress is not mapped')
            mapped = progress
        if target:
            require(target['learner_profile_id'] == owner['id'], 'Evidence canonical owner differs')
            require(all(source[k] == target[k] for k in source.keys() & target.keys() - {'progress_entry_id'}), 'Evidence metadata differs')
            require(target['progress_entry_id'] == mapped, 'Evidence progress differs')
            b.guard('dev_guards', 'Learner', 'evidence_files', ['id'], target)
            continue
        require(source['status'] == 'approved' and source['container'] == 'evidence-approved', 'Evidence lifecycle differs')
        require(not b.d.execute('SELECT 1 FROM "Learner".evidence_files WHERE blob_name=%s', [source['blob_name']]).fetchone(), 'Evidence blob already represented')
        plan = owned_plan(b, owner['id'], source.get('component_ref'))
        require(plan is not None or s['activity_type'] == 'extra_activity' or progress is not None, 'Evidence owned plan unresolved')
        value = {k: v for k, v in source.items() if k in cols}
        value.update(learner_profile_id=owner['id'], plan_component_id=plan, progress_entry_id=mapped)
        b.operations.append({'table': 'evidence', 'mode': 'insert', 'data': value})
        b.absences.append({'kind': 'blob', 'value': source['blob_name']})


def prepare_submissions(audit):
    b = Builder(audit, 'final-learning-submissions')
    cases = [r for r in read(audit / 'actionable-cases.private.json') if r['case_type'] == 'unrepresented' and r['activity_type'] != 'extra_activity']
    require(len(cases) == 30, 'Expected thirty non-extra submissions')
    native = {r['sid']: r['r']['id'] for r in read(audit / 'development-case-links.private.json')['progress']}
    source_native = {r['sid']: r['r'] for r in read(audit / 'production-case-links.private.json')['progress']}
    cols = columns(b.d, 'learning_reflection_submissions')
    for c in cases:
        start = len(b.operations); absent = len(b.absences)
        try:
            s, po, owner = b.source_submission(c['submission_id'], c['learner_uuid'])
            require(s['status'] in ('draft', 'submitted_for_tutor_review'), 'Unreviewed status changed')
            require(selected(b.d, 'submissions', s) is None, 'Submission already represented')
            require(not b.d.execute('SELECT 1 FROM "Learner".learning_reflection_submissions WHERE learner_id=%s AND activity_id=%s', [owner['id'], s['activity_id']]).fetchone(), 'Submission activity already represented')
            require(not b.d.execute('SELECT 1 FROM "Learner".extra_activities WHERE source_reflection_id=%s', [s['id']]).fetchone(), 'Submission already migrated')
            plan = owned_plan(b, owner['id'], s['component_ref'])
            progress = native.get(s['id'])
            if progress:
                dp = row(b.d, 'Learner', 'learner_progress_entries', ['id'], [progress])
                prior = source_native[s['id']]
                pp = row(b.p, 'Learner', 'learner_progress_entries', ['id'], [prior['id']])
                require(all(pp[k] == v for k, v in prior.items()), 'Audited native source progress changed')
                require(dp['learner_id'] == owner['id'] and pp['learner_id'] == po['id'], 'Native progress owner differs')
                require((dp.get('source_payload') or {}).get('production_native_restore', {}).get('source_progress_id') == pp['id'], 'Native progress provenance differs')
                b.guard('dev_guards', 'Learner', 'learner_progress_entries', ['id'], dp)
                b.guard('source_guards', 'Learner', 'learner_progress_entries', ['id'], pp)
            else:
                require(s['progress_entry_id'] is None, 'Unexpected historical credit')
                require(plan is not None, 'No verified owned component or native progress; retain for lineage investigation')
            require(not s.get('monthly_target_id'), 'Historical monthly pointer unresolved')
            evidence(b, c, s, po, owner, progress)
            target = {k: v for k, v in s.items() if k in cols}
            target.update(learner_id=owner['id'], legacy_enrolment_id=str(owner['enrolment_id']), plan_component_id=plan, progress_entry_id=progress)
            b.operations.append({'table': 'submissions', 'mode': 'insert', 'data': target, 'case': c['case']})
            b.absences.append({'kind': 'submission', 'owner': owner['id'], 'activity': s['activity_id'], 'source': s['id']})
        except RuntimeError as error:
            b.operations[start:] = []; b.absences[absent:] = []
            b.held.append({'case': c['case'], 'submission_id': c['submission_id'], 'reason': str(error)})
    return b.finish()


def prepare_extras(audit, exact_duration_exception=False):
    from uuid import UUID
    from restore_missing_pending_extras import payload
    from restore_approved_extra_reviews import no_credit, REVIEW, IGNORED
    from verified_later_inputs import transfer_state, extra_blocked
    from preview_missing_pending_extras import source_months
    b = Builder(audit, 'final-learning-extras')
    cases = [r for r in read(audit / 'actionable-cases.private.json') if r['activity_type'] == 'extra_activity']
    require(len(cases) == 35, 'Expected thirty-five extra cases')
    if exact_duration_exception:
        cases = [c for c in cases if c['case'] == 'C004']
    states = (transfer_state(b.p), transfer_state(b.d))
    for c in cases:
        start = len(b.operations); absent = len(b.absences); scoped = len(b.extra_sources)
        try:
            s, po, owner = b.source_submission(c['submission_id'], c['learner_uuid'])
            require(s['activity_type'] == 'extra_activity', 'Extra type changed')
            aid = str(UUID(s['activity_id'].removeprefix('extra:')))
            minutes = Decimal(str(s['actual_time_hours'])) * 60
            require(minutes == int(minutes), 'Exact source duration cannot be represented by integer native minutes')
            require(0 <= minutes <= 1440 or (exact_duration_exception and minutes == 3690 and s['status'] == 'submitted_for_tutor_review'), 'Historical duration requires an explicit exact-row import exception')
            require(minutes > 0 or s['status'] == 'draft', 'Non-draft zero duration')
            require(s.get('date_completed') and s.get('submitted_at') and not s.get('component_ref'), 'Extra source context differs')
            require(no_credit(b.d, s, owner['id']), 'Existing credit requires reconciliation')
            require(not extra_blocked(b.d, states, c['learner_uuid'], s, [{'key': 1, 'learner_id': owner['id'], 'report_month': m} for m in source_months(s)]), 'Month or transfer protected')
            b.extra_sources.append({'uuid': c['learner_uuid'], 'owner': owner['id'], 'source': s})
            existing = selected(b.d, 'extras', {'id': aid})
            if c['case_type'] == 'extra_review':
                require(existing and existing['learner_id'] == owner['id'] and existing['source_reflection_id'] == s['id'] and existing['version'] == 0 and not existing['progress_entry_id'], 'Migrated extra lineage changed')
                require(existing['status'] == c['development_status'], 'Extra status drift')
                old = existing['reflection_payload']
                require(isinstance(old, dict), 'Missing migrated snapshot')
                if s['status'] == 'accepted':
                    require(not ({k for k in s.keys() & old.keys() - IGNORED if s[k] != old[k]} - REVIEW), 'Extra changed beyond later review')
                    require(not any(k not in old and s[k] not in (None, '', [], {}) for k in s.keys() - IGNORED - REVIEW), 'Extra source fields missing from migration')
            else:
                require(existing is None and selected(b.d, 'submissions', s) is None, 'Extra source already represented')
                require(not b.d.execute('SELECT 1 FROM "Learner".extra_activities WHERE source_reflection_id=%s', [s['id']]).fetchone(), 'Extra migration already represented')
                b.absences.append({'kind': 'extra', 'owner': owner['id'], 'activity': s['activity_id'], 'source': s['id'], 'id': aid})
            require(s['status'] in ('draft', 'submitted_for_tutor_review', 'accepted'), 'Unsupported source review')
            evidence(b, c, s, po, owner)
            target = payload({'source': s, 'owner': owner, 'activity_id': aid, 'minutes': int(minutes)}, b.folder.name)
            target['status'] = {'draft': 'draft', 'submitted_for_tutor_review': 'pending', 'accepted': 'approved'}[s['status']]
            if s['status'] == 'draft':
                target['submitted_at'] = None
            target['history'][0]['event'] = 'verified_production_extra_restored'
            if existing:
                target['history'] = [*existing['history'], {'event': 'verified_later_production_version', 'actor': b.folder.name, 'at': datetime.now(timezone.utc).isoformat(), 'source_fingerprint': digest(s), 'previous_reflection_payload': existing['reflection_payload']}]
            if s['status'] == 'accepted':
                require(s.get('reviewed_by') and s.get('reviewed_at'), 'Approval identity or time absent')
                symbol = '$progress:' + s['id']
                progress = dict(learner_id=owner['id'], entry_order='$next_entry_order', kind='extra_activity', component_title=target['title'], component_type='extra_activity', submitted_at=s['submitted_at'], feed_kind='activity', feed_action='approved', feed_title=target['title'], feed_detail='', feed_occurred_at=s['reviewed_at'], component_link_status='non_component_activity', component_link_source='none', source_system='extra_activities', source_activity_id=s['activity_id'], canonical_activity_key='extra_activities:' + aid, activity_status='accepted', accepted=True, actual_seconds=int(minutes) * 60, actual_basis='extra_activity:coach_approved', reporting_month=(s.get('full_submission') or {}).get('monthlyAssignment', {}).get('month') or s['date_completed'][:7], reporting_timestamp_label='', source_payload={'extra_activity_id': aid, 'activity_date': s['date_completed'], 'approved_minutes': int(minutes), 'reviewed_by': s['reviewed_by'], 'reviewed_at': s['reviewed_at'], 'original_source_ref': 'reflection:' + s['id']})
                # Progress precedes evidence pointers and its KSB child rows.
                b.operations.insert(start, {'table': 'progress', 'mode': 'insert', 'symbol': symbol, 'data': progress})
                codes = list(dict.fromkeys(str(k).strip().upper() for k in s['ksb_codes']))
                with b.d.cursor(row_factory=tuple_row) as cur:
                    definitions = assigned_definition_ids(cur, [owner['id']], [{'ksb_code': k} for k in codes])
                for position, code in enumerate(codes, 1):
                    definition = definitions.get((owner['id'], code))
                    require(definition is not None, 'Approved extra KSB assignment unresolved')
                    b.guard('dev_guards', 'curriculum', 'ksb_standard_definitions', ['id'], row(b.d, 'curriculum', 'ksb_standard_definitions', ['id'], [definition]))
                    b.operations.append({'table': 'ksb', 'mode': 'insert', 'owner': owner['id'], 'data': dict(progress_id=symbol, position=position, ksb_code=code, standard_ksb_id=definition, ksb_description='', source_type='extra_activity', source_id=aid, classification='', weight=(s.get('ksb_weights') or {}).get(code), weight_class='', is_excluded=False)})
                for ref in c['attachment_identity_checks']:
                    current = selected(b.d, 'evidence', {'id': ref['evidence_id']})
                    if current:
                        require(current['section_ref'] == s['activity_id'] and current['progress_entry_id'] is None, 'Approved evidence context differs')
                        b.operations.append({'table': 'evidence', 'mode': 'update', 'before': current, 'changes': {'progress_entry_id': symbol}})
                    else:
                        op = next(v for v in b.operations[start:] if v['table'] == 'evidence' and v['mode'] == 'insert' and v['data']['id'] == ref['evidence_id'])
                        op['data']['progress_entry_id'] = symbol
                target.update(approved_minutes=int(minutes), progress_entry_id=symbol)
            if existing:
                changes = {k: target[k] for k in ('status', 'approved_minutes', 'requested_minutes', 'description', 'activity_date', 'review_note', 'reviewed_by', 'reviewed_at', 'submitted_at', 'files', 'reflection_payload', 'history')}
                if 'progress_entry_id' in target:
                    changes['progress_entry_id'] = target['progress_entry_id']
                changes.update(version=existing['version'] + 1,
                               updated_at=b.d.execute('SELECT to_jsonb(clock_timestamp()) t').fetchone()['t'])
                b.operations.append({'table': 'extras', 'mode': 'update', 'before': existing, 'changes': changes, 'case': c['case']})
            else:
                b.operations.append({'table': 'extras', 'mode': 'insert', 'data': target, 'case': c['case']})
            if minutes > 1440:
                from restore_missing_pending_extras import constraints
                before = constraints(b.d)
                found = [r for r in before if 'requested_minutes' in r['expression'] and '1440' in r['expression']]
                require(len(found) == 1, 'Unexpected historical duration constraint')
                b.duration_exception = {'before': before, 'constraint': found[0], 'id': aid, 'owner': owner['id'], 'source': s['id'], 'minutes': int(minutes)}
        except RuntimeError as error:
            b.operations[start:] = []; b.absences[absent:] = []; b.extra_sources[scoped:] = []
            b.held.append({'case': c['case'], 'submission_id': c['submission_id'], 'reason': str(error)})
    return b.finish()


def prepare_draft_metadata(audit):
    original = audit.parent / 'final-learning-extras-20261227T103223072294Z'
    require(read(original / 'commit.json')['committed'], 'Original native restoration is not committed')
    inserted = [r['row'] for r in read(original / 'apply-postimages.private.json')
                if r['table'] == 'extras' and r['before'] is None and r['row']['status'] == 'draft']
    require(len(inserted) == 3, 'Expected exactly three restored drafts')
    cases = {r['submission_id']:r for r in read(audit / 'actionable-cases.private.json')}
    b = Builder(audit, 'final-learning-draft-metadata')
    for original_row in inserted:
        c = cases[original_row['source_reflection_id']]
        s, po, owner = b.source_submission(c['submission_id'], c['learner_uuid'])
        current = selected(b.d, 'extras', original_row)
        require(current == original_row and current['version'] == 0 and current['progress_entry_id'] is None,
                'Restored draft has subsequently changed')
        require(s['status'] == 'draft' and current['reflection_payload']['submitted_at'] == s['submitted_at'],
                'Historical draft-save timestamp is not retained')
        stamp = b.d.execute('SELECT to_jsonb(clock_timestamp()) t').fetchone()['t']
        changes = {'submitted_at': None, 'version': 1, 'updated_at': stamp,
                   'history': [*current['history'], {'event':'native_draft_submission_state_corrected',
                    'actor':b.folder.name, 'at':stamp, 'previous_submitted_at':current['submitted_at'],
                    'reason':'Native drafts have no submitted event; original legacy draft-save time remains in reflection_payload.'}]}
        b.operations.append({'table':'extras', 'mode':'update', 'before':current, 'changes':changes, 'case':c['case']})
    return b.finish()


if __name__ == '__main__':
    ap = argparse.ArgumentParser(); ap.add_argument('audit', type=Path); ap.add_argument('stage', choices=['ksb', 'submissions', 'extras', 'extra-duration', 'draft-metadata'])
    args = ap.parse_args()
    try:
        require(args.audit.resolve().is_relative_to((Path(os.environ['LOCALAPPDATA']) / 'LMSPrivateBackups').resolve()), 'Private audit folder required')
        {'ksb': prepare_ksb, 'submissions': prepare_submissions, 'extras': prepare_extras, 'extra-duration': lambda p: prepare_extras(p, True), 'draft-metadata': prepare_draft_metadata}[args.stage](args.audit.resolve())
    except Exception as error:
        print(json.dumps({'status': 'BLOCKED', 'error': type(error).__name__,
                          'guard': str(error) if isinstance(error, RuntimeError) else None,
                          'sqlstate': getattr(error, 'sqlstate', None)}), flush=True)
        raise SystemExit(1)
