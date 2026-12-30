"""Read-only Dev preflight for the bounded parallel attendance follow-up.

Refuse existing credit, signed-history conflicts and excluded guest evidence.
No write/rehearsal mode is enabled while the preflight is blocked.
"""
import argparse
import hashlib
import json
from pathlib import Path

import parallel_attendance_reconciliation as base

SCOPES = {
    363: {'enrolment': 279, 'seconds': 9000, 'card_delta': 2.5, 'pairs': [
        ('OCC-8CC5D0DF1E444F12ACCA9BF935A5E535', 'OCC-E2EFCEA9A1264948A4C5F41B8A1C2171', 7553)]},
    381: {'enrolment': 430, 'seconds': 18000, 'card_delta': 0, 'pairs': [
        ('OCC-34909D74FAF347E781FEDB96381936D8', 'OCC-EE3C9C9AADE04338A227B5C82852DAA1', 6143),
        ('OCC-188B392FF4ED45A9B46C02E40072A1F9', 'OCC-F72359438BA3460CBBD96216D602FE9A', 8293)]},
    462: {'enrolment': 277, 'seconds': 9000, 'card_delta': 2.5, 'pairs': [
        ('OCC-BE98F1F150B248F18A58B24E9591788E', 'OCC-547C7AD5FD284F779C7546FA14B95D53', 7474)]},
}
SOPHIE = {'enrolment': 468, 'seconds': 18000, 'pairs': list(zip(base.ORIGINALS, base.GUESTS, (7226, 7336)))}


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def fingerprints():
    return {**base.runtime_fingerprint(), str(Path(__file__).relative_to(base.ROOT)):
            hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}


def originals(scope):
    return [p[0] for p in scope['pairs']]


def clear(gateway):
    from django.core.cache import cache
    cache.clear()
    gateway.cache.clear()
    gateway.cache_bytes = 0


def read_register(db, owners, *, lock=False):
    return db.execute('''SELECT * FROM curriculum.live_session_learner_attendance
        WHERE learner_profile_id=ANY(%s) ORDER BY learner_profile_id,id''' + (' FOR UPDATE' if lock else ''),
        [list(owners)]).fetchall()


def capture(db, gateway, ident, scope):
    from learner_api import canonical_learning as canonical, attendance_otjh, my_learning, monthly_logs
    from learner_api.models import EnrolmentUser
    from learner_api.lecture_attendance_source import lecture_register
    from learner_api.journal_sources import learner_journal_reads
    clear(gateway)
    identity = db.execute('SELECT id,enrolment_id,learner_type FROM ONLY "Learner".learners WHERE id=%s', [ident]).fetchone()
    require(identity and identity['enrolment_id'] == scope['enrolment'], 'Owner bridge mismatch')
    source = EnrolmentUser.all_learners.only(*my_learning.SOURCE_FIELDS).get(pk=scope['enrolment'])
    owner = canonical.require_profile(scope['enrolment'])
    require(owner['id'] == ident, 'Canonical owner mismatch')
    ids = originals(scope)
    with learner_journal_reads():
        facts = attendance_otjh.read_bulk([owner], canonical.query)[ident]
        def preview_read(sql, params):
            rows = canonical.query(sql, params)
            return [dict(r, attendance_status='present') if r.get('row_kind') == 'lecture'
                    and r.get('occurrence_id') in ids else r for r in rows]
        projected = attendance_otjh.read_bulk([owner], preview_read)[ident]
        target_facts = [r for r in projected['lectures'] if r['occurrence_id'] in ids]
        require(len(target_facts) == len(ids), 'Target occurrence missing or duplicated')
        for lecture in target_facts:
            require(lecture['session_date'][:7] not in facts['protected'], 'Signed-report conflict in target month')
            require(not any(attendance_otjh.record_is_protected(r, facts['protected']) for r in lecture['records']),
                    'Signed-report conflict in linked allocation')
        delta = attendance_otjh.aggregate_delta(projected, []) - attendance_otjh.aggregate_delta(facts, [])
        entries = canonical.entries_for(owner, lineage_only=True, monthly_summary=True)
        catalogue = my_learning.read_catalogue(source, identity['learner_type'], owner)
        rows = canonical.rows_for(owner, entries)
        learner = {'id': scope['enrolment'], 'aptem_id': owner.get('aptem_id'), 'name': owner['name'],
            'programme': owner.get('programme') or '', '_profile': owner, '_canonical_profile': owner, '_view_as': True}
        monthly = monthly_logs.summary_data(learner, include_open=True)
        attendance = lecture_register(source)
        modules = {r['module_catalogue_id'] for r in target_facts}
        require(len(modules) == 1, 'Unexpected module scope')
        card = next(c for c in catalogue['modules'] if c['id'].removeprefix('current:') in modules)
        detail = my_learning.read_module(source, identity['learner_type'], owner, card['id'])
        component_ids = {cid for r in target_facts for cid in r['component_ids']}
        component_rows = [r for r in detail['detail']['componentProgress'] if r.get('componentId') in component_ids]
        allocation_seconds = {o: sum(canonical.recorded_seconds(r) for r in entries
            if r.get('attendance_occurrence_id') == o and canonical.counts_as_actual(r)) for o in ids}
        return {'learner_id': ident, 'identity': identity, 'predicted_missing_seconds': delta,
            'my_learning_hours': catalogue['otjh']['actual'],
            'monthly_hours': monthly['training_plan_totals']['accepted_hours'],
            'canonical_seconds': sum(canonical.recorded_seconds(r) for r in entries if canonical.counts_as_actual(r)),
            'module_card': card, 'target_component_progress': component_rows,
            'other_cards': {c['id']: {'actualHours': c.get('actualHours'), 'ksbProgress': c.get('ksbProgress')}
                            for c in catalogue['modules'] if c['id'] != card['id']},
            'monthly_rows': rows, 'monthly_summary': monthly,
            'allocations': allocation_seconds,
            'attendance': [{k:r.get(k) for k in ('occurrence_id','attendance_status','raw_attendance_status',
                'effective_attendance_status','final_outcome','catchup_completed','attendance_basis','recovery_occurrence_id')}
                for r in attendance if r.get('occurrence_id') in ids]}


def evidence(db, gateway, ident, scope, *, corrected=False):
    from learner_api.teams_attendance import fetch_verified_teams_attendance_rows
    from learner_api.models import EnrolmentUser
    from learner_api.alternative_recovery import completed_alternatives_by_occurrence
    from learner_api.attendance_assignments import assigned_module_ids
    source = EnrolmentUser.all_learners.only('id','email').get(pk=scope['enrolment'])
    guests = [p[1] for p in scope['pairs']]
    verified = fetch_verified_teams_attendance_rows(learner_emails=[source.email], occurrence_ids=guests,
        parallel_delivery_guests={g:{source.email.strip().casefold()} for g in guests})
    require(len(verified) == len(guests), 'Missing or duplicate raw Teams evidence')
    actual = {r['occurrence_id']:r for r in verified}
    alternatives = completed_alternatives_by_occurrence(originals(scope))
    assigned = set(assigned_module_ids(source))
    registers = [r for r in read_register(db,[ident]) if r['occurrence_id'] in originals(scope)]
    require(len(registers) == len(guests), 'Missing or duplicate original register row')
    for original, guest, seconds in scope['pairs']:
        r = actual[guest]
        require(r['enrolment_id'] == scope['enrolment'] and r['attendance_status'] == 'present'
                and r.get('attendance_report_id') and r['attended_seconds'] == seconds, 'Raw Teams evidence changed')
        matches = [a for a in alternatives.get(original,[]) if a['id'] == guest]
        require(len(matches)==1 and matches[0]['moduleCatalogueId'] not in assigned, 'Guest is not unique eligible recovery')
        saved = next(r for r in registers if r['occurrence_id']==original)
        require(saved['module_catalogue_id'] in assigned, 'Original module is not assigned')
        if corrected:
            require(saved['attendance_status']=='present' and saved['parallel_source_occurrence_id']==guest,
                    'Expected recovery link missing')
        else:
            require(saved['attendance_status']=='absent' and not saved['parallel_source_occurrence_id'],
                    'Existing attendance credit or unexpected register state')
        linked = db.execute('''SELECT id,occurrence_id FROM curriculum.live_session_learner_attendance
            WHERE learner_profile_id=%s AND parallel_source_occurrence_id=%s''',[ident,guest]).fetchall()
        require(len(linked)==(1 if corrected else 0), 'Duplicate or previously spent recovery evidence')
    decision_ids = originals(scope)+guests
    decision_ids += [f"{r['occurrence_id']}:{r['module_catalogue_id']}" for r in registers]
    decisions = db.execute('''SELECT source_id,status,is_deleted FROM "Coach".coach_attendance_adjustment
        WHERE learner_id=%s AND source='microsoft-teams' AND
        (source_id=ANY(%s) OR split_part(source_id,':',1)=ANY(%s)) ORDER BY source_id''',[ident,decision_ids,guests]).fetchall()
    require(not any(r['is_deleted'] or r['status'] not in ('','present',None) for r in decisions),
            'Conflicting Coach attendance decision')
    return {'register':registers,'raw_verified':[{'occurrence_id':r['occurrence_id'],'seconds':r['attended_seconds'],
            'report':r['attendance_report_id']} for r in verified], 'coach_decisions':decisions}


def preflight(db,gateway,path):
    result = {'runtime': fingerprints(), 'identity': base.attest(db), 'learners':{}}
    for ident,scope in SCOPES.items():
        proof = evidence(db,gateway,ident,scope)
        state = capture(db,gateway,ident,scope)
        require(state['predicted_missing_seconds']==scope['seconds'], 'Unexpected canonical missing hours')
        require(all(value==0 for value in state['allocations'].values()), 'Existing canonical credit found')
        require(state['my_learning_hours']==state['monthly_hours'], 'Unexpected existing total difference')
        expected_manual = len(scope['pairs']) if scope['card_delta']==0 else 0
        manual = state['target_component_progress']
        require(len(manual)==expected_manual and all(r.get('timeTrackingSource')=='manual_attendance'
                and r.get('reportedTime')=='150 minutes' for r in manual), 'Unexpected existing component credit')
        result['learners'][str(ident)] = {'evidence':proof,'state':state}
        base.dump(path,'preview.private.json',result)
        print(json.dumps({'learner_id':ident,'before_hours':state['my_learning_hours'],
                         'module_hours':state['module_card']['actualHours'],'missing_seconds':state['predicted_missing_seconds']}),flush=True)
    proof=evidence(db,gateway,338,SOPHIE,corrected=True)
    state=capture(db,gateway,338,SOPHIE)
    require(sum(state['allocations'].values())==18000 and state['predicted_missing_seconds']==0,
            'Sophie restored credit differs')
    result['sophie']={'evidence':proof,'state':state}
    base.dump(path,'preview.private.json',result)
    print(json.dumps({'preflight':'PASS','expected_seconds':36000,'sophie_seconds':18000}),flush=True)
    return result


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('mode',choices=['preview'])
    parser.add_argument('--folder',required=True,type=Path)
    args=parser.parse_args()
    path=base.folder(args.folder)
    db,gateway,_,_=base.bootstrap('development','HEAD',neon_only=True,include_peer=False)
    try:
        preflight(db,gateway,path)
    finally:
        db.rollback();db.close()


if __name__=='__main__':
    main()
