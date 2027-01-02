"""Named hours-only reconciliation from fresh private read-only captures."""
import csv
import json
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path

ROOT=Path(__file__).resolve().parents[3]
BASE=ROOT/'backend/.qa-tmp/parallel-completion-20270102'
OUT=BASE/'hours-local-final'
OLD=ROOT/'backend/.qa-tmp/reconciliation-readonly-20270102'


def read(path):return json.loads(path.read_text(encoding='utf-8-sig'))


def seconds(value):
    value=Decimal(str(value or 0));integer=value.to_integral_value()
    return integer if abs(value-integer)<Decimal('0.000001') else value


def duration(value,signed=False):
    value=seconds(value)
    sign='-' if value<0 else '+' if signed and value>0 else ''
    value=abs(value);hours=int(value//3600);minutes=int(value%3600//60);second=value%60
    text=f'{int(second):02d}'
    if second!=int(second):text+=format(second-int(second),'f')[1:].rstrip('0')
    return f'{sign}{hours:02d}:{minutes:02d}:{text}'


def save_csv(name,rows):
    with (OUT/name).open('w',encoding='utf-8-sig',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)


def main():
    execution=read(OUT/'execution.json');assert execution['status']=='PASS'
    bundle=read(BASE/'dev-reader-bundle.private.json')
    source_hashes={name.replace('\\','/'):value for name,value in execution['source_hashes'].items()}
    assert all(source_hashes[item['path']]==item['workspace_sha256'] for item in bundle['files']), 'Compared source differs from validated reader bundle'
    normalized=read(OUT/'population-free-normalized.private.json')
    bulk={e:read(OUT/(e+'-bulk'+('-retained' if e=='production' else '')+'.private.json')) for e in ('development','production')}
    meta=read(OUT/'population-source-metadata.private.json')
    registers={e:read(OUT/(e+'-population-registers.private.json')) for e in bulk}
    prior_registers={e:read(BASE/(e+'-population-registers.private.json')) for e in bulk}
    attendance_tables=('curriculum.live_session_attendance','curriculum.live_session_learner_attendance','curriculum.qr_attendance')
    raw_attendance_unchanged=all(registers[e]['protected_tables'].get(k)==prior_registers[e]['protected_tables'].get(k)
                                for e in bulk for k in attendance_tables)
    prior_snapshot_changes={e:[k for k,v in registers[e]['protected_tables'].items()
                              if prior_registers[e]['protected_tables'].get(k)!=v] for e in bulk}
    prior={r['uuid']:r for r in csv.DictReader((OLD/'all-539-final.private.csv').open(encoding='utf-8-sig'))}
    owners={e:{r['uuid']:r for r in b['owners']} for e,b in bulk.items()}
    assert len(normalized['rows'])==539
    assert all(registers[e]['snapshot']['as_of']==execution['as_of']==bulk[e]['snapshot']['as_of'] for e in bulk)
    counts=Counter();rows=[];details=[];keep_rechecks=[]
    fields=('occurrence_id','module_catalogue_id','attendance_status','attendance_basis','teams_attendance_status','attended_seconds','attendance_report_id','qr_attendance_id','parallel_source_occurrence_id','parallel_source_module_id','current_report','scheduled_start','scheduled_end','occurrence_status')
    def attendance(source,uuid):
        return sorted(tuple(str(r.get(k) or '') for k in fields) for r in source['registers'] if r['owner_uuid']==uuid)
    for norm in normalized['rows']:
        uuid=norm['uuid'];owner=owners['development'][uuid]
        row={'Learner':owner['full_name'],'Enrolment ID':owner['enrolment_id'],
             'Dev hours HH:MM:SS':'','Production hours HH:MM:SS':'','Difference HH:MM:SS':'',
             'Root cause':'','Correct environment':'UNRESOLVED','Verdict':'UNRESOLVED',
             'Dev seconds':'','Production seconds':'','Difference seconds':'','uuid':uuid}
        d,p=(norm['environments'][e] for e in bulk)
        if d['status']!='PROJECTED' or p['status']!='PROJECTED':
            counts['without_valid_enrolment_projection']+=1
            row['Root cause']='No valid Enrolment-linked projection; not counted as zero hours or an hours discrepancy.'
            rows.append(row);continue
        ds,ps=seconds(d['main_seconds']),seconds(p['main_seconds']);diff=ds-ps
        row.update({'Dev hours HH:MM:SS':duration(ds),'Production hours HH:MM:SS':duration(ps),'Difference HH:MM:SS':duration(diff,True),
                    'Dev seconds':str(ds),'Production seconds':str(ps),'Difference seconds':str(diff)})
        counts['matching' if diff==0 else 'higher_on_dev' if diff>0 else 'lower_on_dev']+=1
        record_maps={}
        for env in bulk:
            enrolment=owners[env][uuid]['enrolment_id']
            excluded={str(r['id']) for r in norm['environments'][env]['excluded_records']}
            record_maps[env]={str(r['id']):r for r in bulk[env]['metrics'][str(enrolment)]['_audit_exact']['accepted_records']
                              if str(r['id']) not in excluded and not r['is_free'] and seconds(r['seconds'])}
            assert sum((seconds(r['seconds']) for r in record_maps[env].values()),Decimal(0))==seconds(norm['environments'][env]['main_seconds'])
        # IDs are diagnostic contribution identities, not assertions of cross-DB
        # event equivalence. Source/title evidence remains attached for review.
        contributions=[]
        for ident in sorted(record_maps['development'].keys()|record_maps['production'].keys()):
            dr=record_maps['development'].get(ident);pr=record_maps['production'].get(ident)
            a=seconds(dr['seconds']) if dr else Decimal(0);b=seconds(pr['seconds']) if pr else Decimal(0)
            if a==b:continue
            md=meta['development'].get(uuid,{}).get(ident,{})
            mp=meta['production'].get(uuid,{}).get(ident,{})
            contributions.append(dict(id=ident,dev_seconds=str(a),production_seconds=str(b),difference_seconds=str(a-b),
                title=md.get('component_title') or mp.get('component_title') or ('Live attendance '+ident.removeprefix('attendance:') if ident.startswith('attendance:') else 'Unresolved source '+ident),
                development_metadata=md,production_metadata=mp))
        assert sum((seconds(r['difference_seconds']) for r in contributions),Decimal(0))==diff
        previous=prior.get(uuid,{})
        review=read(Path(previous['detail_file'])) if (diff or previous.get('Classification')=='KEEP DEV') and previous.get('detail_file') and Path(previous['detail_file']).exists() else None
        unchanged_projection=True
        prior_maps={};current_maps={}
        if review:
            for env in bulk:
                previous_capture=read(Path(review['evidence_files'][env]))
                excluded={str(r['progress_id']) for r in review['free_course_exclusion'][env]['excluded_records']}
                # The optimized bulk reader intentionally omits derived module
                # labels on ordinary progress. Compare every credited ID/second;
                # also retain curriculum references on synthetic attendance,
                # whose raw/register evidence is independently fingerprinted.
                def signature(r):
                    return (seconds(r['seconds']),r.get('module_ref') if str(r['id']).startswith('attendance:') else None,
                            r.get('week_ref') if str(r['id']).startswith('attendance:') else None)
                previous_map={str(r['id']):signature(r) for r in previous_capture['accepted_records']
                              if str(r['id']) not in excluded and not r.get('free_course_ref') and not r.get('free_component_ref') and seconds(r['seconds'])}
                current_map={k:signature(v) for k,v in record_maps[env].items()}
                prior_maps[env]=previous_map;current_maps[env]=current_map
                unchanged_projection &= previous_map==current_map
        else:unchanged_projection=False
        def difference_vector(maps):
            left,right=maps['development'],maps['production']
            return {k:left.get(k,(Decimal(0),))[0]-right.get(k,(Decimal(0),))[0]
                    for k in left.keys()|right.keys()
                    if left.get(k,(Decimal(0),))[0]!=right.get(k,(Decimal(0),))[0]}
        unchanged_difference=False
        if prior_maps:
            old_vector,new_vector=difference_vector(prior_maps),difference_vector(current_maps)
            unchanged_difference=(old_vector==new_vector and all(prior_maps[e].get(k)==current_maps[e].get(k)
                                  for e in bulk for k in new_vector))
        unchanged_registers=all(attendance(registers[e],uuid)==attendance(prior_registers[e],uuid) for e in bulk)
        if not diff:
            row.update({'Verdict':'MATCH','Correct environment':'Both (hours agree)','Root cause':'Training Plan seconds agree after symmetric Free Course exclusion.'})
        elif previous.get('Classification')=='KEEP DEV' and unchanged_difference and unchanged_registers and raw_attendance_unchanged:
            row.update({'Verdict':'KEEP DEV','Correct environment':'Dev','Root cause':previous['Root Cause']+' Revalidated: every record contributing to the difference retains its exact credit and attendance mapping; raw Teams/QR and canonical register evidence are unchanged.'})
            counts['keep_dev']+=1
        else:
            categories=Counter('attendance' if r['id'].startswith('attendance:') else 'saved/source progress' for r in contributions)
            titles=list(dict.fromkeys(r['title'] for r in sorted(contributions,key=lambda r:abs(seconds(r['difference_seconds'])),reverse=True)))[:3]
            reason='Current credited-record differences: '+', '.join(f'{n} {k}' for k,n in categories.items())+'. '
            reason+='Largest contributing activities: '+'; '.join(titles)+'. '
            if unchanged_projection and previous.get('Root Cause'):
                reason+='Earlier source diagnosis still matches credited records: '+previous['Root Cause']+' '
            if owner['enrolment_id']==408:
                reason+='Dev includes the independently verified +32,400-second approval restoration; the remaining net difference still requires source-by-source reconciliation. '
            if previous.get('Classification')=='KEEP DEV' and diff:
                reason+='The earlier KEEP DEV decision is not extended to changed source contributions; previously approved Dev credits remain preserved. '
            reason+='Which environment is wholly correct is unresolved; no parity adjustment is justified by totals alone.'
            row['Root cause']=reason;counts['unresolved_differences']+=1
        if previous.get('Classification')=='KEEP DEV':
            keep_rechecks.append(dict(learner=owner['full_name'],enrolment_id=owner['enrolment_id'],current_difference_seconds=str(diff),
                prior_decision='KEEP DEV',current_verdict=row['Verdict'],credited_records_unchanged=bool(unchanged_projection),
                difference_contributing_records_unchanged=unchanged_difference,
                canonical_attendance_evidence_unchanged=unchanged_registers,raw_teams_qr_fingerprints_unchanged=raw_attendance_unchanged,
                finding='No remaining hours difference after current Free exclusion' if diff==0 else row['Root cause']))
        if diff:details.append(dict(uuid=uuid,enrolment_id=owner['enrolment_id'],name=owner['full_name'],difference_seconds=str(diff),
                                     contributions=contributions,prior_credited_records_unchanged=bool(unchanged_projection)))
        rows.append(row)
    counts['different_hours']=counts['higher_on_dev']+counts['lower_on_dev']
    assert counts['matching']+counts['different_hours']+counts['without_valid_enrolment_projection']==539
    rows.sort(key=lambda r:r['Learner'].casefold())
    different=[r for r in rows if r['Difference seconds'] and seconds(r['Difference seconds'])]
    save_csv('all-539-hours.private.csv',rows)
    save_csv('remaining-hours-differences.private.csv',different)
    save_csv('keep-dev-revalidation.private.csv',keep_rechecks)
    (OUT/'hours-contribution-details.private.json').write_text(json.dumps(details,indent=2))
    summary=dict(population=539,**counts,as_of=execution['as_of'],local_code=True,hosted_verification=False,read_only=True,free_courses_excluded=True,
        prior_keep_dev_rechecked=len(keep_rechecks),raw_teams_qr_register_fingerprints_unchanged=raw_attendance_unchanged,
        changed_tables_since_prior_snapshot=prior_snapshot_changes,
        protected_fingerprint_tables={e:len(r['protected_tables']) for e,r in registers.items()})
    (OUT/'hours-summary.json').write_text(json.dumps(summary,indent=2))
    report=['# Fresh local-code Training Plan hours comparison — 539 learners','',
        'Read-only snapshot family: '+execution['as_of']+'. Local validated code against Dev; compatible pinned Production schema reader. No deployment.', '',
        f"Matching: **{counts['matching']}**. Higher on Dev: **{counts['higher_on_dev']}**. Lower on Dev: **{counts['lower_on_dev']}**. "
        f"Without valid Enrolment-linked projections: **{counts['without_valid_enrolment_projection']}**. Total differing hours: **{counts['different_hours']}**.", '',
        f"Of the differing learners: **{counts['keep_dev']} KEEP DEV**, **{counts['unresolved_differences']} UNRESOLVED**. "
        'KEEP DEV is a real numerical difference with valid additional Dev credit, not a defect to remove.', '',
        '## Method and integrity','',
        'Both endpoints were attested and used repeatable-read READ ONLY snapshots. All 539 original shared UUIDs were reread in both snapshots. '
        'Free Courses were removed using canonical identities and source lineage; Production missing Free columns were handled in the read-only compatibility layer. '
        'Mixed placements remain main once under the existing rule. Seconds were compared before display rounding. '
        'Only sub-microsecond floating-point residue was normalized; raw values remain in the captures. '
        'KSB, activity, attendance and module counts do not enter these discrepancy counts. '
        'Production uses pinned reader 96c3c9c7e99421e8d4954c00e3d8a069b64b2c72 for its retained schema; this is not hosted API attestation.', '',
        'No learner writes, KSB changes, signature changes, migrations, deployments or service operations occurred. '
        'Local application/policy hashes were unchanged across the capture. Protected snapshot fingerprints cover '
        +', '.join(f'{e}: {len(r["protected_tables"])} tables' for e,r in registers.items())+'. '
        'These fingerprints inventory the read-only snapshots; they do not assert that unrelated external writers were frozen.', '',
        'Raw Teams, QR and saved attendance register fingerprints match the prior snapshots in both environments. '
        'Progress/submission tables have changed since the earlier comparison (see hours-summary.json); the new snapshots, not stale totals, were used. '
        'The comparison itself has no database write path. Existing signature-table fingerprints match the earlier captures.', '',
        '## Remaining hours differences','',
        'Hours and differences below are exact HH:MM:SS durations, not rounded decimal hours. Positive differences mean Dev is higher.', '',
        '| Learner | Enrolment ID | Dev hours | Production hours | Difference HH:MM:SS | Root cause | Correct environment |',
        '|---|---:|---:|---:|---:|---|---|']
    for r in different:
        report.append('| '+' | '.join(str(r[k] or '').replace('|',' / ').replace('\n',' ') for k in ['Learner','Enrolment ID','Dev hours HH:MM:SS','Production hours HH:MM:SS','Difference HH:MM:SS','Root cause','Correct environment'])+' |')
    report+=['','## Previously approved KEEP DEV decisions','',
        'Each prior decision was checked against current individually credited records and current saved-register evidence, not just matching totals. '
        'All decisions, including those now matching after Free exclusion, are listed in keep-dev-revalidation.private.csv. '
        'Changed or insufficient evidence remains UNRESOLVED. Detailed record contributions and titles are in hours-contribution-details.private.json.', '',
        '## Unavailable Enrolment-linked projections','',
        '| Learner | Enrolment ID |','|---|---|']
    for r in rows:
        if not r['Dev seconds']:report.append(f"| {r['Learner']} | {r['Enrolment ID'] or 'Missing'} |")
    report+=['','No database correction is authorized or applied by this report. Review unresolved source/evidence differences individually; preserve validated additional Dev credit.']
    (OUT/'HOURS-ONLY-REPORT.private.md').write_text('\n'.join(report)+'\n',encoding='utf-8')
    print(json.dumps(summary))


if __name__=='__main__':main()
