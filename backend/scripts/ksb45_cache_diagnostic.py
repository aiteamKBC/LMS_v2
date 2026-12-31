"""Read-only Dev diagnostic of the four exact cache-discrepancy owners."""
import copy
import argparse
import csv
import json
import logging.config
import os
from pathlib import Path
import sys
from unittest.mock import patch

from ksb45_dev_correction import connect, require

ROOT = Path(__file__).resolve().parents[2]
PRIVATE = ROOT / 'backend/.qa-tmp/ksb45-handoff'
sys.path.insert(0,str(ROOT/'backend'))


def verify_cache_rows(actual, expected):
    """Compare every cache field by immutable target ID, not SQL fetch order."""
    def indexed(rows):
        require(len({r['id'] for r in rows})==len(rows),'Duplicate cache target in verification')
        require(len({(r['learner_id'],r['report_month']) for r in rows})==len(rows),
                'Duplicate cache owner/month in verification')
        return {r['id']:{**{k:v for k,v in r.items() if k!='computed_at'},
                        'summary':{k:v for k,v in r['summary'].items() if k!='computed_at'}}
                for r in rows}
    require(indexed(actual)==indexed(expected),'Canonical cache projection changed')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--prepare',action='store_true')
    parser.add_argument('--verify-plan',action='store_true')
    args=parser.parse_args()
    require(not (args.prepare and args.verify_plan),'Choose preparation or verification')
    expected=json.loads((PRIVATE/'prepared-cache-plan.private.json').read_text()) if args.verify_plan else None
    with connect() as verified:
        info = verified.info
        config = dict(ENGINE='django.db.backends.postgresql', NAME=info.dbname,
            USER=info.user, PASSWORD=info.password, HOST=info.host, PORT=info.port,
            CONN_MAX_AGE=0, OPTIONS={'sslmode':'require','options':
                '-c default_transaction_read_only=on'})
    os.environ.update(DJANGO_SETTINGS_MODULE='config.settings',CURRICULUM_WARM='0',DB_POOL='false',
                      AZURE_MAIL_ENABLED='false',CACHE_URL='',REDIS_URL='')
    from django.conf import settings
    settings.DATABASES = {'default':copy.deepcopy(config),'enrolment':copy.deepcopy(config)}
    settings.CACHES = {'default':{'BACKEND':'django.core.cache.backends.locmem.LocMemCache'}}
    from django.db.backends.base.base import BaseDatabaseWrapper
    original = BaseDatabaseWrapper.ensure_connection
    def guarded(connection):
        require(all(connection.settings_dict[k] == config[k] for k in ('ENGINE','NAME','HOST','PORT','USER')),
                'Unverified database forbidden')
        return original(connection)
    import requests
    with patch.object(BaseDatabaseWrapper,'ensure_connection',guarded), \
         patch.object(logging.config,'dictConfig'), \
         patch.object(requests.sessions.Session,'request',side_effect=AssertionError('External HTTP forbidden')):
        import django
        django.setup()
        from django.db import connections, transaction
        from learner_api import monthly_actuals as monthly
        from old_otjh import repository
        rows=list(csv.DictReader((PRIVATE/'109-cache-row-investigation.private.csv').open()))
        ids=sorted({int(r['learner_id']) for r in rows})
        if args.prepare or args.verify_plan:
            from ksb45_dev_correction import Correction
            ids=Correction(PRIVATE).ids
        token=repository._query_alias.set('enrolment')
        try:
            with transaction.atomic(using='enrolment'):
                with connections['enrolment'].cursor() as cursor:
                    cursor.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
                    cursor.execute("SET LOCAL statement_timeout='60s'")
                    cursor.execute("SELECT current_database(),current_setting('neon.branch_id',true),current_setting('transaction_read_only')")
                    require(cursor.fetchone()==('neondb','br-raspy-sky-abvs8lq9','on'),'Unexpected target')
                results=[]
                prepared=[]
                from learner_api import monthly_actual_cache as writer
                from learner_api.monthly_actual_policy import eligible
                from django.utils import timezone
                computed_at=timezone.now()
                for number,ident in enumerate(ids,1):
                    owner=repository.query('''SELECT id,enrolment_id,aptem_id,programme_id,learner_type,
                        EXISTS(SELECT 1 FROM "Learner".progress_transfer_requests t WHERE t.enrolment_id=l.enrolment_id)
                        AS progress_transfer_active FROM "Learner".learners l WHERE id=%s''',[ident])[0]
                    targets={r['report_month']:float(r['target_hours']) for r in monthly.selected_targets(owner) if r['target_hours'] is not None}
                    fast=monthly.canonical.otjh_summary_bulk([owner['enrolment_id']])[owner['enrolment_id']]
                    dashboard=monthly.canonical.metrics(owner['enrolment_id'],owner=owner,targets=targets)['otjh']
                    if args.prepare or args.verify_plan:
                        standard,journal=writer._canonical_summaries(owner['enrolment_id'],owner)
                        require(abs(standard['training_plan_totals']['accepted_hours']-fast['actual'])<0.00011,
                                'Fast and monthly canonical hours disagree')
                        require(abs(dashboard['actual']-fast['actual'])<0.00011,'Dashboard hours disagree')
                        payloads=writer.build_payloads(standard,journal,computed_at=computed_at)
                        selected=repository.query('''SELECT t.id,t.report_month,t.actual_seconds_total
                            FROM "Learner".learner_monthly_targets t WHERE t.learner_id=%s AND '''+eligible('t'),[ident])
                        chosen={r['id'] for r in monthly.selected_targets(owner) if r['target_hours'] is not None}
                        for target in selected:
                            if target['id'] not in chosen:
                                continue
                            payload=payloads[target['report_month']]
                            require(payload['seconds']==target['actual_seconds_total'],'Canonical monthly seconds changed')
                            prepared.append({'id':target['id'],'learner_id':ident,'report_month':target['report_month'],
                                **payload,'computed_at':computed_at.isoformat()})
                        results.append({'learner_id':ident,'fast_hours':fast['actual'],'dashboard_hours':dashboard['actual'],
                                        'standard':standard['training_plan_totals'],'journal':journal['training_plan_totals']})
                        print('Prepared verified cache owner',number,'of',len(ids),flush=True)
                        continue
                    for journal in (False,True):
                        from learner_api import attendance_otjh
                        captured=[]
                        real_additional=attendance_otjh.additional_rows
                        def observe(records,attendance):
                            extra=real_additional(records,attendance)
                            captured.append({'rendered_rows':records,'attendance':attendance,'additional':extra})
                            return extra
                        with patch.object(attendance_otjh,'additional_rows',side_effect=observe):
                            states,totals,complete,records,unallocated=monthly.project(owner,targets,journal=journal)
                        results.append({'learner_id':ident,'journal':journal,'totals':totals,'complete':complete,
                            'states':states,'records':records,'unallocated':unallocated,
                            'attendance_trace':captured,'transfer_active':owner['progress_transfer_active'],
                            'fast_hours':fast['actual'],'dashboard_hours':dashboard['actual'],
                            'stored_snapshot_available':monthly.snapshot(owner) is not None})
                        print('Read canonical projection',number,'of',len(ids),'journal',journal,flush=True)
                if args.verify_plan:
                    (PRIVATE/'canonical-cache-verification-observed.private.json').write_text(json.dumps({
                        'rows':prepared,'hours':results},default=str,indent=2))
                    require(results==expected['hours'],'Canonical programme hours changed')
                    verify_cache_rows(prepared,expected['rows'])
                    (PRIVATE/'independent-canonical-hours-verification.json').write_text(json.dumps({
                        'status':'PASS','learners':len(ids),'cache_rows':len(prepared),
                        'hours':results},default=str,indent=2))
                    print('Independent canonical hours and cache projection verification PASS',flush=True)
                elif args.prepare:
                    (PRIVATE/'prepared-cache-plan.private.json').write_text(json.dumps({'rows':prepared,'hours':results},default=str,indent=2))
                else:
                    (PRIVATE/'four-learners-canonical-projections.private.json').write_text(json.dumps(results,default=str,indent=2))
        finally:
            repository._query_alias.reset(token)
            connections.close_all()


if __name__=='__main__':
    main()
