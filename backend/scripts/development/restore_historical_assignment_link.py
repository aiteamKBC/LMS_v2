"""Restore one historical assignment link without extending the current plan."""
import argparse
import json
import os
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[3]
sys.path[:0]=[str(ROOT/'docs/audits'),str(ROOT/'backend')]
import rehearse_accepted_assignments as base
from restore_assignment_week_links import guard_owners, source_assignment, unchanged, links, TABLE
from learner_api.learner_plan_scope import read_scope
from psycopg.rows import tuple_row
from psycopg.types.json import Jsonb


def scope(db, owner, active):
    with db.cursor(row_factory=tuple_row) as cursor:
        return read_scope(cursor,owner,active_only=active)


def main():
    ap=argparse.ArgumentParser();ap.add_argument('folder',type=Path);ap.add_argument('--apply',action='store_true');args=ap.parse_args();folder=args.folder.resolve()
    if not folder.is_relative_to((Path(os.environ['LOCALAPPDATA'])/'LMSPrivateBackups').resolve()):raise RuntimeError('Restricted evidence path required')
    initial=json.loads((folder/'historical-missing-submission.private.json').read_text())
    p,w=base.connect('production'),base.dev_writer();committed=False
    try:
        if not w.execute("SELECT pg_try_advisory_xact_lock(hashtextextended('lms:exclusive-recovery:dev:green-term-97168878',0)) ok").fetchone()['ok']:raise RuntimeError('Another reconciliation is running')
        w.execute('LOCK TABLE '+TABLE+' IN SHARE ROW EXCLUSIVE MODE')
        w.execute('LOCK TABLE curriculum.components IN SHARE MODE')
        source=base.read_submissions(p,[initial['id']],True)[initial['id']]
        if source!=initial or source_assignment(p,source['uuid'],source['row']['component_ref']):raise RuntimeError('Source historical assignment changed')
        if w.execute('SELECT id FROM '+base.SUBMISSIONS+' WHERE id::text=%s',[initial['id']]).fetchall():raise RuntimeError('Historical submission already exists')
        source_component=p.execute('SELECT id,module_catalogue_id,week_id,type FROM curriculum.components WHERE id=%s',[source['row']['component_ref']]).fetchone()
        component=w.execute('SELECT id,module_catalogue_id,week_id,type FROM curriculum.components WHERE id=%s',[source['row']['component_ref']]).fetchone()
        if component!=source_component or component['type']!='assignment':raise RuntimeError('Historical catalogue identity differs')
        owner=w.execute('''SELECT l.id,l.uuid::text,u.uuid::text account_uuid FROM ONLY "Learner".learners l
            JOIN enrolment."Created_users" u ON u.id=l.enrolment_id WHERE l.uuid::text=%s''',[source['uuid']]).fetchone()
        if not owner or owner['account_uuid']!=owner['uuid']:raise RuntimeError('Canonical owner/account differs')
        if base.owned_plan(w,owner['id'],component['id']):raise RuntimeError('Historical assignment already has ownership')
        weeks=w.execute('''SELECT to_jsonb(pw) week,to_jsonb(pm) module FROM "Learner".learner_training_plan_modules pm
            JOIN "Learner".learner_training_plan_weeks pw ON pw.plan_module_id=pm.id
            WHERE pm.learner_id=%s AND pm.curriculum_module_id=%s AND pw.curriculum_week_id=%s AND pm.retired_at IS NULL''',
            [owner['id'],component['module_catalogue_id'],component['week_id']]).fetchall()
        if len(weeks)!=1:raise RuntimeError('Existing historical week is not uniquely owned')
        manifest=dict(source=source,component=component,owner=owner,placement=weeks[0]);digest=base.digest(manifest)
        if args.apply:
            receipt=json.loads((folder/'historical-link-rehearsal.json').read_text())
            if receipt.get('status')!='PASS' or not receipt.get('rollback_verified') or receipt.get('digest')!=digest:raise RuntimeError('Exact successful rehearsal required')
        owners=guard_owners(w,folder,[owner['id']]);before=unchanged(w,owners,[]);current=scope(w,owner['id'],True)
        base.save(folder,'historical-link-manifest.private.json',manifest);base.save(folder,'historical-link-protected-before.private.json',before)
        week=weeks[0]['week']['id']
        row=w.execute('INSERT INTO '+TABLE+''' (plan_week_id,curriculum_component_id,position,retired_at)
            SELECT %s,%s,coalesce(max(position),-1)+1,clock_timestamp() FROM '''+TABLE+''' WHERE plan_week_id=%s
            RETURNING to_jsonb(learner_training_plan_components) record''',[week,component['id'],week]).fetchone()['record']
        w.execute('''INSERT INTO "Learner".learner_activity_revisions
            (learner_id,progress_id,report_month,source_system,source_ref,change_kind,before_snapshot,after_snapshot,actor,changed_at)
            VALUES (%s,NULL,NULL,'assignment_parity_restore',%s,'historical_assignment_link_restored','{}'::jsonb,%s,%s,clock_timestamp())''',
            [owner['id'],str(row['id']),Jsonb(row),folder.name])
        if scope(w,owner['id'],True)!=current or component['id'] not in {r[2] for r in scope(w,owner['id'],False)}:raise RuntimeError('Current/history visibility differs')
        after=unchanged(w,owners,[row['id']]);base.save(folder,'historical-link-protected-after.private.json',after)
        if after!=before:raise RuntimeError('Historical link altered protected data')
        p.rollback();p.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        if base.read_submissions(p,[initial['id']],True)[initial['id']]!=source or source_assignment(p,source['uuid'],component['id']):raise RuntimeError('Late source history drift')
        if args.apply:w.commit();committed=True
        else:w.rollback()
        w.close();w=None;verify=base.connect('development')
        try:
            if links(verify,[row['id']])!=({row['id']:row} if args.apply else {}) or unchanged(verify,owners,[row['id']])!=before or scope(verify,owner['id'],True)!=current:raise RuntimeError('Independent historical link verification failed')
        finally:verify.close()
        receipt=dict(status='PASS',digest=digest,committed=committed,rollback_verified=not args.apply,archived_components=1,current_plan_unchanged=True)
        base.save(folder,'historical-link-commit.json' if args.apply else 'historical-link-rehearsal.json',receipt);print(json.dumps(receipt),flush=True)
    except Exception as exc:
        base.save(folder,'historical-link-error.private.json',dict(error=type(exc).__name__,detail=str(exc),committed=committed));raise
    finally:
        if w is not None:w.rollback();w.close()
        p.close()


if __name__=='__main__':
    try:main()
    except Exception as exc:print(json.dumps({'status':'BLOCKED','error':type(exc).__name__}));raise SystemExit(1)
