"""Offline event/credit analysis over read-only reconciliation captures."""
import argparse
from collections import Counter,defaultdict
from itertools import combinations
import json
from final_reconciliation_guard import read,save,require
from reconciliation_projection_readonly import load_projection


def payload(row):
    v=row.get('source_payload') or {}
    if isinstance(v,str):v=json.loads(v)
    return v if isinstance(v,dict) else {}


def source_key(row):
    return (row.get('source_system'),row.get('source_activity_id'),row.get('source_attempt_key') or '') if row.get('source_system') and row.get('source_activity_id') else None


def event_key(row):
    p=payload(row);ref=p.get('original_source_ref')
    # Only exact record/event namespaces establish shared event identity.
    if ref and str(ref).split(':')[0] in ('progress','journal','att','reflection'):
        return ('source_event',ref)
    native=p.get('production_native_restore') or {}
    if native.get('source_progress_id'):return ('source_event','progress:'+str(native['source_progress_id']))
    if row.get('source_system')=='new_lms' and (p.get('lineage_progress_id') or p.get('progress_id')):
        return ('source_event','progress:'+str(p.get('lineage_progress_id') or p.get('progress_id')))
    if not row.get('source_system'):
        return ('source_event','progress:'+str(row['id']))
    return None


def analyze(folder):
    scope=read(folder/'scope.private.json');d=read(folder/'development-snapshot.private.json');p=read(folder/'production-snapshot.private.json')
    do={r['id']:r for r in read(folder/'development-owners.private.json')};po={r['id']:r for r in read(folder/'production-owners.private.json')}
    full={r['id']:r for r in d['full_progress']};pd={r['id']:r for r in p['progress']};pd.update({r['id']:r for r in p['full_progress']})
    source_index=defaultdict(list)
    for r in pd.values():
        if source_key(r):source_index[(po[r['learner_id']]['uuid'],source_key(r))].append(r)
    byowner=defaultdict(list);segments=defaultdict(list);ksbs=defaultdict(list)
    for r in d['segments']:segments[r['progress_id']].append(r)
    for r in d['ksb']:ksbs[r['progress_id']].append(r)
    for r in d['progress']:
        r=full.get(r['id'],r)
        if not r.get('deleted_at'):
            byowner[r['learner_id']].append({**r,'segments':segments[r['id']]})
    rules,hashes=load_projection();projected={};projection_failures=[]
    markings_source=read(folder/'all-owner-assignment-markings.private.json')
    for owner,records in byowner.items():
        markings={r['component_ref']:r for r in markings_source if r['learner_id']==owner and r.get('component_ref')}
        try:
            projected.update({r['id']:r for r in rules['project_current'](records,markings)})
        except Exception as e:
            projection_failures.append({'learner_id':owner,'error':type(e).__name__,'message':str(e)})
    require(not projection_failures,'Timing projection failed')
    outcomes=[]
    for number,g in enumerate(sorted(scope['groups'],key=lambda r:(r['learner_id'],r['canonical_activity_key'])),1):
        rows=[full[i] for i in g['progress_ids']];owner=do[g['learner_id']];details=[]
        for r in rows:
            matches=source_index.get((owner['uuid'],source_key(r)),[]) if source_key(r) else []
            e=event_key(r);source_event=None
            if e and str(e[1]).startswith('progress:'):
                sid=str(e[1]).split(':',1)[1]
                source_event=pd.get(int(sid)) if sid.isdigit() else None
                if source_event and po[source_event['learner_id']]['uuid']!=owner['uuid']:source_event=None
            current=projected.get(r['id']);seconds=rules['recorded_seconds'](current) if current and current.get('accepted') is True else 0
            details.append({'id':r['id'],'source_identity':source_key(r),'exact_source_matches':[x['id'] for x in matches],
                'event_identity':e,'source_event_found':source_event is not None,'stored_seconds':r['actual_seconds'],
                'projected_seconds':seconds,'projected_present':current is not None,'submitted_at':r.get('submitted_at'),
                'reporting_month':r.get('reporting_month'),'kind':r['kind'],'actual_basis':r.get('actual_basis'),
                'source_payload':payload(r),'ksb_links':ksbs[r['id']],
                'source_field_differences':[{ 'source_id':x['id'],'fields':[k for k in ('actual_seconds','accepted','deleted_at','grade','passed','claimed_seconds','verified_seconds') if r.get(k)!=x.get(k)]} for x in matches]})
        pairs=[]
        for a,b in combinations(details,2):
            shared=a['event_identity'] is not None and a['event_identity']==b['event_identity']
            if shared:
                pairs.append({'a':a['id'],'b':b['id'],'event':a['event_identity'],
                    'both_projected_positive':a['projected_seconds']>0 and b['projected_seconds']>0,
                    'overlapping_ksb_definitions':sorted({k.get('standard_ksb_id') for k in a['ksb_links'] if not k.get('is_excluded')} & {k.get('standard_ksb_id') for k in b['ksb_links'] if not k.get('is_excluded')},key=str)})
        identity=[r['source_identity'] for r in details];events=[r['event_identity'] for r in details]
        exact_source=all(len(r['exact_source_matches'])==1 for r in details)
        different_dates=len({r['submitted_at'] for r in details if r['submitted_at']})==len(details)
        total=sum(r['projected_seconds'] for r in details)
        if any(r['both_projected_positive'] for r in pairs):classification='VERIFIED_SHARED_EVENT_DOUBLE_CREDIT_CANDIDATE'
        elif pairs:classification='SHARED_EVENT_ALIAS_REVIEW_KSB_AND_PROJECTION'
        elif all(identity) and len(set(identity))==len(identity) and exact_source and different_dates:classification='DISTINCT_SOURCE_EVENTS_DIFFERENT_INSTANTS'
        elif total==0:classification='ZERO_PROJECTED_OTJ_REVIEW_EVENT_AND_KSB'
        elif all(not r.get('source_system') for r in rows) and different_dates:classification='NATIVE_ATTEMPT_HISTORY_RETRY_POLICY'
        else:classification='DISTINCT_IDENTITIES_EVENT_AUTHORITY_REQUIRED'
        outcomes.append({'case':f'RK{number:03d}',**g,'learner_uuid':owner['uuid'],'learner_name':owner.get('full_name'),
            'classification':classification,'stored_seconds':sum(float(r['actual_seconds'] or 0) for r in rows),
            'projected_seconds':total,'pairs':pairs,'rows':details,'source_identities_unique':all(identity) and len(set(identity))==len(identity),
            'source_matches_complete':exact_source,'distinct_submission_instants':different_dates,
            'signed_months':sorted({r['report_month'] for r in d['signatures'] if r['learner_id']==owner['id']} & {r['reporting_month'] for r in rows if r.get('reporting_month')}),
            'limitation':'Pure current timing projection with surrounding stored history. Not a full authenticated Home/Studio replay; subject-attempt, transfer and other runtime overlays need separate verification.'})
    save(folder,'repeated-key-analysis.private.json',outcomes);save(folder,'projection-source-hashes.json',hashes)
    summary={'groups':len(outcomes),'rows':sum(len(r['rows']) for r in outcomes),'classifications':dict(Counter(r['classification'] for r in outcomes)),
        'stored_seconds':sum(r['stored_seconds'] for r in outcomes),'projected_seconds':sum(r['projected_seconds'] for r in outcomes),'same_event_pairs':sum(len(r['pairs']) for r in outcomes)}
    save(folder,'repeated-key-analysis-summary.json',summary);print(json.dumps(summary),flush=True)


if __name__=='__main__':
    from pathlib import Path
    ap=argparse.ArgumentParser();ap.add_argument('folder',type=Path);analyze(ap.parse_args().folder)
