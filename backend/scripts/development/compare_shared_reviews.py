"""Compare the Reviews card and the exact due-review membership privately."""
import argparse
from collections import Counter
import json
from pathlib import Path


def load(folder, environment):
    result={}
    paths=list(folder.glob(environment+'-*-reviews.private.json'))
    if not paths:paths=list(folder.glob(environment+'-reviews.private.json'))
    for path in paths:
        rows=json.loads(path.read_text())['learners']
        if result.keys()&rows.keys():raise RuntimeError('Overlapping review shards')
        result.update(rows)
    return result


def due_reviews(learner, today):
    events={r['eventKey']:r for r in learner['facts'] if r['source']!='student-support' and r['status']!='cancelled'}
    result={}
    for key,row in events.items():
        day=str(row.get('targetDate') or row.get('date') or '')[:10]
        if not day or day>today:continue
        parts=key.split(':')
        if len(parts)>1 and parts[0]!='imported-review' and parts[1]==str(learner['profile_id']):parts[1]='learner'
        identity=':'.join(parts)
        if identity in result:raise RuntimeError('Ambiguous normalized review identity')
        result[identity]={'completed':row['status']=='completed','targetDate':day}
    return result


def compare(source,dev,today):
    counts=Counter();diff={}
    for uuid in source.keys()&dev.keys():
        a,b=source[uuid],dev[uuid]
        if a['status']=='no_enrolment' and b['status']=='no_enrolment':counts['no_enrolment_both']+=1;continue
        if a['status']!='verified' or b['status']!='verified':
            counts['unverified']+=1;diff[uuid]={'source':a,'development':b};continue
        af,bf=due_reviews(a,today),due_reviews(b,today)
        same=a['summary']==b['summary']
        counts['card_matches' if same else 'card_differs']+=1
        exact=af==bf
        counts['due_membership_and_completion_match' if exact else 'due_membership_or_completion_differs']+=1
        if not same or not exact:
            diff[uuid]={'source':a,'development':b,'source_due':af,'development_due':bf}
    return dict(counts),diff


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('folder',type=Path)
    parser.add_argument('--overlay',type=Path,action='append',default=[])
    parser.add_argument('--today',default='2026-12-26')
    args=parser.parse_args()
    a,b=load(args.folder,'production'),load(args.folder,'development')
    for folder in args.overlay:
        a.update(load(folder,'production'));b.update(load(folder,'development'))
    counts,diff=compare(a,b,args.today)
    out=args.overlay[-1] if args.overlay else args.folder
    summary={'coverage':{'production':len(a),'development':len(b)},'compared':len(a.keys()&b.keys()),'counts':counts}
    (out/'review-comparison.json').write_text(json.dumps(summary))
    (out/'review-differences.private.json').write_text(json.dumps(diff))
    print(json.dumps(summary))


if __name__=='__main__':main()
