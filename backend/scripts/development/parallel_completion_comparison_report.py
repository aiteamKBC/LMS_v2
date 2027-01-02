"""Join private snapshot evidence; no database, network or application imports."""
import csv
from collections import Counter, defaultdict
from decimal import Decimal
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
OUT = ROOT / 'backend/.qa-tmp/parallel-completion-20270102'

def read(name):
    return json.loads((OUT/name).read_text(encoding='utf-8-sig'))

def seconds(value):
    number=Decimal(str(value or 0))
    # API arithmetic can leave sub-microsecond floating-point residue. Retain
    # all real fractional seconds and preserve the original values in captures.
    integer=number.to_integral_value()
    return integer if abs(number-integer)<Decimal('0.000001') else number

def months(values):
    return {key:seconds(value) for key,value in values.items() if seconds(value)}

def save_csv(name,rows):
    with (OUT/name).open('w',newline='',encoding='utf-8-sig') as output:
        writer=csv.DictWriter(output,fieldnames=list(rows[0]))
        writer.writeheader();writer.writerows(rows)

def cards(capture,field='modules',phase='after'):
    return {str(row['id']):dict(title=row.get('title'),completed=row.get('completedActivityCount',0),
             total=row.get('activityCount',0)) for row in capture[phase]['catalogue'].get(field,[])}

def tally(values):
    return f"{sum(r['completed'] for r in values.values())}/{sum(r['total'] for r in values.values())}"

def main():
    normalized=read('population-free-normalized.private.json')
    bulk={env:read(env+'-bulk'+('-retained' if env=='production' else '')+'.private.json') for env in ('development','production')}
    metadata=read('population-source-metadata.private.json')
    owners={env:{r['uuid']:r for r in data['owners']} for env,data in bulk.items()}
    snapshots={env:read(env+'-population-registers.private.json') for env in bulk}
    # Initial workers used a legacy scope label for compact reads. The resume
    # receipt proves the same imported MVCC snapshot; require its timestamp and
    # compact shape rather than mistaking that label for a full API capture.
    captures={env:{r['identity']['uuid']:r for path in (OUT/(env+'-full')).glob('*.private.json')
        if (r:=json.loads(path.read_text())).get('captured_at','')>=normalized['snapshots'][env]['as_of']
        and 'home' not in r.get('after',{})} for env in bulk}
    population={row['uuid'] for row in normalized['rows']}
    assert len(population)==539
    assert all(set(captures[env])==population for env in bulk),'Population capture incomplete'
    assert all(data['snapshot']['as_of']==normalized['snapshots'][env]['as_of'] for env,data in bulk.items())
    registers={env:defaultdict(list) for env in bulk}
    register_fields=('occurrence_id','module_catalogue_id','attendance_status','attendance_basis',
        'teams_attendance_status','attended_seconds','attendance_report_id','qr_attendance_id',
        'parallel_source_occurrence_id','parallel_source_module_id','current_report','occurrence_status')
    for env,data in snapshots.items():
        for item in data['registers']:
            registers[env][item['owner_uuid']].append(tuple(str(item.get(key) or '') for key in register_fields))
    output=[];details=[];summary=Counter();deltas=[]
    for normalized_row in normalized['rows']:
        uuid=normalized_row['uuid'];owner=owners['development'][uuid]
        base=dict(name=owner['full_name'],enrolment_id=owner['enrolment_id'],uuid=uuid)
        row=dict(base)
        dev,prod=(captures[env][uuid] for env in ('development','production'))
        if dev.get('status')=='no_enrolment' or prod.get('status')=='no_enrolment':
            summary['no_enrolment']+=1
            row.update(dev_seconds='',production_seconds='',seconds_difference='',dev_activities='',production_activities='',
                dev_free_seconds='',production_free_seconds='',dev_ksb='',production_ksb='',
                hours_match='',monthly_match='',ksb_match='',activities_match='',module_completion_match='',
                free_hours_match='',free_completion_match='',attendance_match='',compared_dimensions_match=False,
                verdict='UNRESOLVED',root_cause='No valid Enrolment-linked projection; no zero-value projection invented')
            output.append(row);continue
        assert dev['status']==prod['status']=='projected'
        assert not dev['after']['catalogue'].get('blocked') and not prod['after']['catalogue'].get('blocked')
        summary['linked']+=1
        assert dev['rollback_catalogue_equal'],'Catalogue rollback failed'
        summary['catalogue_rollback_pass']+=1
        d,p=(normalized_row['environments'][env] for env in ('development','production'))
        dc,pc=cards(dev),cards(prod)
        df,pf=cards(dev,'freeCourseCards'),cards(prod,'freeCourseCards')
        flags=dict(hours_match=seconds(d['main_seconds'])==seconds(p['main_seconds']),
            monthly_match=months(d['monthly_seconds'])==months(p['monthly_seconds']),
            ksb_match=(d['ksb_completed'],d['ksb_total'])==(p['ksb_completed'],p['ksb_total']),
            activities_match=tally(dc)==tally(pc),
            module_completion_match={k:(v['completed'],v['total']) for k,v in dc.items()}=={k:(v['completed'],v['total']) for k,v in pc.items()},
            free_hours_match=seconds(d['free_seconds'])==seconds(p['free_seconds']),
            free_completion_match={k:(v['completed'],v['total']) for k,v in df.items()}=={k:(v['completed'],v['total']) for k,v in pf.items()},
            attendance_match=sorted(registers['development'][uuid])==sorted(registers['production'][uuid]))
        for flag,value in flags.items():summary[flag]+=value
        equal=all(flags.values());summary['compared_dimensions_match' if equal else 'compared_dimensions_differ']+=1
        row.update(dev_seconds=str(seconds(d['main_seconds'])),production_seconds=str(seconds(p['main_seconds'])),
            seconds_difference=str(seconds(d['main_seconds'])-seconds(p['main_seconds'])),
            dev_activities=tally(dc),production_activities=tally(pc),dev_free_seconds=str(seconds(d['free_seconds'])),
            production_free_seconds=str(seconds(p['free_seconds'])),dev_ksb=f"{d['ksb_completed']}/{d['ksb_total']}",
            production_ksb=f"{p['ksb_completed']}/{p['ksb_total']}",**flags,compared_dimensions_match=equal,
            verdict='MATCH' if equal else 'UNRESOLVED',
            root_cause='All compared snapshot dimensions match; hosted/individual API routes not certified' if equal else
                'Differences in '+', '.join(k.removesuffix('_match') for k,v in flags.items() if not v)+
                '; numerical differences do not establish which source evidence is eligible')
        output.append(row)
        for dimension,av,bv in [('KSB achieved/total',row['dev_ksb'],row['production_ksb']),
                               ('Free Course seconds',row['dev_free_seconds'],row['production_free_seconds'])]:
            if av!=bv:details.append(dict(base,activity='Learner total',module_id='',dimension=dimension,
                dev_value=av,production_value=bv,root_cause='Canonical evidence and/or assigned curriculum differs; eligibility not inferred from totals',verdict='UNRESOLVED'))
        source_totals={env:defaultdict(Decimal) for env in bulk};titles={};module_ids={}
        for env in bulk:
            metric=bulk[env]['metrics'][str(owners[env][uuid]['enrolment_id'])]
            free={str(r['id']) for r in normalized_row['environments'][env]['excluded_records']}
            for entry in metric['_audit_exact']['accepted_records']:
                if entry['is_free'] or str(entry['id']) in free:continue
                source=metadata[env][uuid].get(str(entry['id']),{})
                key=(source.get('source_system'),source.get('source_activity_id'),source.get('source_attempt_key') or '')
                if not key[0] or not key[1]:
                    canonical=source.get('canonical_activity_key')
                    # IDs are comparable only for generated attendance facts;
                    # otherwise preserve the environment-specific unmatched row.
                    key=('canonical',canonical) if canonical else ('attendance',entry['id']) if str(entry['id']).startswith('attendance:') else (env,entry['id'])
                source_totals[env][key]+=seconds(entry['seconds'])
                titles[key]=source.get('component_title') or source.get('module_title') or 'Unresolved source activity '+str(entry['id'])
                module_ids[key]=source.get('module_ref') or ''
        for key in source_totals['development'].keys()|source_totals['production'].keys():
            av,bv=(source_totals[e].get(key,Decimal(0)) for e in ('development','production'))
            if av!=bv:details.append(dict(base,activity=titles[key],module_id=module_ids[key],dimension='Accepted source seconds',
                dev_value=str(av),production_value=str(bv),root_cause='Owned source/attempt evidence has a different accepted allocation or is absent; requires eligibility review',verdict='UNRESOLVED'))
        for kind,a,b in [('Training Plan module',dc,pc),('Free Course',df,pf)]:
            for ident in sorted(a.keys()|b.keys()):
                av,bv=a.get(ident),b.get(ident)
                if av==bv:continue
                details.append(dict(base,activity=(av or bv)['title'],module_id=ident,dimension=kind,
                    dev_value=f"{av['completed']}/{av['total']}" if av else 'NOT IN SCOPE',
                    production_value=f"{bv['completed']}/{bv['total']}" if bv else 'NOT IN SCOPE',
                    root_cause='Curriculum scope differs' if av is None or bv is None or av['total']!=bv['total'] else 'Completion evidence differs; individual eligibility needs review',
                    verdict='UNRESOLVED'))
        for month in sorted(d['monthly_seconds'].keys()|p['monthly_seconds'].keys()):
            av,bv=seconds(d['monthly_seconds'].get(month,0)),seconds(p['monthly_seconds'].get(month,0))
            if av!=bv:details.append(dict(base,activity=month,module_id='',dimension='Monthly accepted seconds',
                dev_value=str(av),production_value=str(bv),root_cause='Accepted evidence and/or reporting allocation differs; no month moved by this fix',verdict='UNRESOLVED'))
        if dev['before']['catalogue']!=dev['after']['catalogue']:
            summary['local_completion_changed']+=1
            deltas.append(dict(base,delivery_mode=dev.get('delivery_mode'),before=tally(cards(dev,phase='before')),after=tally(dc),rollback=True))
        if dev.get('delivery_mode')=='lazy':
            summary['lazy_learners']+=1
            assert dev['before']['catalogue']==dev['after']['catalogue'],'Recorded/Lazy changed'
            summary['lazy_unchanged']+=1
        assert cards(dev,'freeCourseCards','before')==df,'Free completion changed'
    save_csv('fresh-539-comparison-status.private.csv',output)
    save_csv('fresh-539-named-differences.private.csv',details)
    save_csv('population-completion-deltas.private.csv',deltas)
    summary.update(population=539)
    result=dict(status='LOCAL_SNAPSHOT_COMPARISON; HOSTED_ACCEPTANCE_PENDING',counts=dict(summary),
        comparison_scope='Canonical catalogue, exact normalized main/Free seconds, monthly allocations, KSB counts, module completion and saved attendance',
        limitations=['KSB weights and mappings require separate per-card evidence; count equality alone is insufficient',
            'Full Home/Dashboard/Monthly Logs/Attendance API replay completed for Helena only; shared-reader comparison is not 539 hosted/API checks',
            'Concurrent allocation code changed during execution; do not certify this as the final deployment source state'],
        snapshot_family=normalized['snapshots'],hosted_dev_verified=False,deployment='NOT RUN',production_writes=0)
    (OUT/'fresh-539-comparison-summary.json').write_text(json.dumps(result,indent=2))
    files=['backend/learner_api/live_session_progress.py','backend/learner_api/my_learning.py','backend/learner_api/my_learning_ksbs.py',
        'backend/curriculum_api/module_progress_metrics.py','backend/learner_api/canonical_learning.py',
        'backend/learner_api/extra_activity_progress.py','backend/learner_api/verified_month_allocations.py',
        'backend/learner_api/verified_milena_late_approval.py']
    (OUT/'final-workspace-source-hashes.json').write_text(json.dumps({f:hashlib.sha256((ROOT/f).read_bytes()).hexdigest() for f in files},indent=2))
    print(json.dumps(result['counts']))

if __name__=='__main__':main()
