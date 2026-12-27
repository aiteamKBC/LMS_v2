"""Restore exact missing completed subject attempts; never replace an ID collision.

Private source snapshot required. All original attempts, plan membership,
documents and signatures remain intact. Preview, rollback rehearsal, then apply.
"""
import argparse
import json
import os
from pathlib import Path
from uuid import uuid4
from psycopg.types.json import Jsonb
from restore_my_progress_retired_evidence import connect, dev_writer, fetch, preservation
from restore_production_plan_coverage import secure_folder


def event(row):
    return (row['enrolment_id'], str(row['aptem_id']), row['group_id'], row['activity_id'],
            row['kind'], row['started_at'], row['submitted_at'])


def validate(row):
    timing = row.get('definition', {}).get('studyTime', {})
    if (row.get('kind') not in ('activity', 'quiz') or row.get('completed') is not True
            or not row.get('submitted_at') or timing.get('version') != 1
            or type(timing.get('verifiedSeconds')) is not int or timing['verifiedSeconds'] < 0):
        raise ValueError('Only original completed measured subject attempts')


def attempts(db, enrolments):
    return [r['record'] for r in db.execute('SELECT to_jsonb(a) record FROM "Learner".subject_activity_attempts a WHERE enrolment_id=ANY(%s) ORDER BY id', [enrolments])]


def main():
    ap = argparse.ArgumentParser(); ap.add_argument('--plan', type=Path, required=True)
    modes = ap.add_mutually_exclusive_group(); modes.add_argument('--apply', action='store_true'); modes.add_argument('--rehearse', action='store_true')
    args = ap.parse_args()
    if not args.plan.resolve().is_relative_to((Path(os.environ['LOCALAPPDATA'])/'LMSPrivateBackups').resolve()):
        raise ValueError('Private plan required')
    plan = json.loads(args.plan.read_text())
    if not 1 <= len(plan) <= 50:
        raise ValueError('Bounded exact reference required')
    p, d = connect('production'), connect('development')
    try:
        ids = [r['source']['id'] for r in plan]
        source = {str(r['record']['id']):r['record'] for r in p.execute('SELECT to_jsonb(a) record FROM "Learner".subject_activity_attempts a WHERE id::text=ANY(%s)', [[str(i) for i in ids]])}
        intended = []
        owners = []
        group_refs = {}
        for item in plan:
            row, owner = item['source'], item['owner']; validate(row)
            if source.get(str(row['id'])) != row:
                raise ValueError('Source attempt changed')
            a = p.execute('SELECT uuid::text FROM ONLY "Learner".learners WHERE enrolment_id=%s AND aptem_id::text=%s', [row['enrolment_id'], str(row['aptem_id'])]).fetchall()
            b = d.execute('SELECT id,uuid::text,enrolment_id,aptem_id FROM ONLY "Learner".learners WHERE uuid::text=%s', [owner['uuid']]).fetchone()
            if a != [{'uuid':owner['uuid']}] or b != owner:
                raise ValueError('Canonical owner mismatch or drift')
            values = {k:v for k,v in row.items() if k!='id'}
            values.update(enrolment_id=owner['enrolment_id'], aptem_id=owner['aptem_id'], learner_id=owner['id'])
            kind = row['definition'].get('catalogue_kind', 'material')
            links = d.execute('''SELECT a.id FROM "Learner".learner_source_course_memberships m
                JOIN curriculum.source_courses c ON c.id=m.source_course_id
                JOIN curriculum.source_activities a ON a.source_course_id=c.id AND a.source_system=c.source_system
                WHERE m.learner_id=%s AND m.deleted_at IS NULL AND c.deleted_at IS NULL AND a.deleted_at IS NULL
                AND c.source_system='old_lms' AND c.source_course_ref=%s
                AND a.source_activity_kind=%s AND a.source_activity_id=%s''',
                [owner['id'],str(row['group_id']),kind,f"{kind}:{row['activity_id']}"]).fetchall()
            if len(links)!=1:
                raise ValueError('Current owned source activity required; never recreate Free or historical placement')
            values['source_activity_fk']=links[0]['id']
            if not d.execute('SELECT 1 FROM curriculum.source_lms_groups WHERE group_id=%s',[row['group_id']]).fetchone():
                # A source course already owns this activity and membership.
                # Restore only its required legacy reference row, not a module,
                # assignment or learner membership.
                references = p.execute('''SELECT jsonb_build_object('group_id',source_course_ref::bigint,
                    'group_name',source_course_title,'first_seen',first_seen_at,'last_seen',last_seen_at) record
                    FROM curriculum.source_courses WHERE source_system='old_lms'
                    AND source_course_ref=%s AND deleted_at IS NULL''',[str(row['group_id'])]).fetchall()
                if len(references)!=1 or row['group_id']<=0:
                    raise ValueError('Missing original course reference')
                group_refs[row['group_id']]=references[0]['record']
            intended.append(values); owners.append(owner)
        enrolments = sorted({o['enrolment_id'] for o in owners})
        owner_ids = sorted({o['id'] for o in owners})
        baseline = attempts(d, enrolments)
        existing = {event(r) for r in baseline}
        if len({event(r) for r in intended}) != len(intended) or any(event(r) in existing for r in intended):
            raise ValueError('Attempt already present or ambiguous')
        # Retain one existing graph per owner solely for shared preservation.
        guard_ids = [r['id'] for r in d.execute('SELECT DISTINCT ON (learner_id) id FROM "Learner".learner_progress_entries WHERE learner_id=ANY(%s) ORDER BY learner_id,id', [owner_ids])]
        guards = fetch(d, guard_ids)
        if {r['progress']['learner_id'] for r in guards.values()} != set(owner_ids):
            raise ValueError('Missing preservation owner')
        frozen = d.execute('SELECT DISTINCT ON (learner_id,report_month) learner_id,report_month,event_type FROM "Learner".manual_month_finalization_events WHERE learner_id=ANY(%s) ORDER BY learner_id,report_month,id DESC', [owner_ids]).fetchall()
        from datetime import datetime
        from zoneinfo import ZoneInfo
        for item in plan:
            stamp = item['source']['definition']['studyTime'].get('declaredCompletedAt') or item['source']['definition']['studyTime'].get('submittedAt')
            month = datetime.fromisoformat(stamp.replace('Z','+00:00')).astimezone(ZoneInfo('Europe/London')).strftime('%Y-%m')
            if any(r['learner_id']==item['owner']['id'] and r['report_month']==month and r['event_type']=='finalized' for r in frozen):
                raise ValueError('Finalized timing scope requires review')
        folder = secure_folder('my-progress-subject-attempt-reference')
        (folder/'plan.private.json').write_text(json.dumps(plan))
        (folder/'source-group-references.private.json').write_text(json.dumps(group_refs))
    finally:
        p.close(); d.close()
    if not (args.apply or args.rehearse):
        print(json.dumps({'attempts':len(plan),'owners':len(owner_ids),'folder':str(folder)})); return
    db = dev_writer()
    try:
        db.execute('SELECT id FROM ONLY "Learner".learners WHERE id=ANY(%s) ORDER BY id FOR UPDATE', [owner_ids]).fetchall()
        db.execute('LOCK TABLE "Learner".subject_activity_attempts IN SHARE ROW EXCLUSIVE MODE')
        if attempts(db,enrolments)!=baseline:
            raise ValueError('Attempts changed')
        protected = preservation(db,guards)
        for group_id, values in group_refs.items():
            if db.execute('SELECT 1 FROM curriculum.source_lms_groups WHERE group_id=%s',[group_id]).fetchone():
                raise ValueError('Course reference changed concurrently')
            columns=','.join('"'+k+'"' for k in values)
            created=db.execute('INSERT INTO curriculum.source_lms_groups ('+columns+') SELECT '+columns+' FROM jsonb_populate_record(NULL::curriculum.source_lms_groups,%s::jsonb) RETURNING to_jsonb(source_lms_groups) record',[Jsonb(values)]).fetchone()['record']
            if created!=values:
                raise ValueError('Original course reference differs')
        new = []
        for values in intended:
            values = {**values, 'id': str(uuid4())}
            columns=','.join('"'+k+'"' for k in values)
            row=db.execute('INSERT INTO "Learner".subject_activity_attempts ('+columns+') SELECT '+columns+' FROM jsonb_populate_record(NULL::"Learner".subject_activity_attempts,%s::jsonb) RETURNING to_jsonb(subject_activity_attempts) record',[Jsonb(values)]).fetchone()['record']
            if any(row[k]!=v for k,v in values.items()):
                raise ValueError('Original attempt fields changed')
            new.append(row)
        after=attempts(db,enrolments)
        if after!=sorted(baseline+new,key=lambda r:r['id']) or preservation(db,guards)!=protected:
            raise ValueError('Existing evidence, plan or unrelated data changed')
        (folder/'before-after.private.json').write_text(json.dumps({'before':baseline,'after':after,'protected':protected},default=str))
        db.commit() if args.apply else db.rollback()
    except BaseException:
        db.rollback(); raise
    finally:db.close()
    fresh=connect('development')
    try:
        if attempts(fresh,enrolments)!=(after if args.apply else baseline) or preservation(fresh,guards)!=protected:
            raise ValueError('Independent verification failed')
        for ident, values in group_refs.items():
            result=fresh.execute('SELECT to_jsonb(g) record FROM curriculum.source_lms_groups g WHERE group_id=%s',[ident]).fetchone()
            if result!=({'record':values} if args.apply else None):
                raise ValueError('Independent course reference verification failed')
    finally:fresh.close()
    receipt={'attempts':len(plan),'owners':len(owner_ids),'applied':args.apply,'rollback_rehearsal':args.rehearse,'independently_verified':True,'folder':str(folder)}
    (folder/'receipt.json').write_text(json.dumps(receipt));print(json.dumps(receipt))


if __name__=='__main__':
    try:main()
    except Exception as error:
        print(json.dumps({'status':'blocked','error':type(error).__name__,'guard':str(error) if isinstance(error,ValueError) else None}));raise SystemExit(1)
