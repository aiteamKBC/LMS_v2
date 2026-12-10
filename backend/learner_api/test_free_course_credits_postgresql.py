"""FC-H03 real PostgreSQL constraints, concurrency, lifecycle and isolation."""
import importlib
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

from django.db import connections, DatabaseError, transaction

from .free_course_credits import CreditConflict, read_credits, write_credit

CLUSTER_DIRECTORY = None
POLICY = '00000000-0000-0000-0000-000000000001'
NO_AWARD = '00000000-0000-0000-0000-000000000002'


class FreeCourseCreditTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if CLUSTER_DIRECTORY is None:
            raise RuntimeError('Use the isolated FC-H03 runner')
        with connections['enrolment'].cursor() as c:
            c.execute("SELECT current_setting('data_directory'),current_setting('neon.branch_id',true)")
            directory, branch = c.fetchone()
            assert Path(directory).resolve() == Path(CLUSTER_DIRECTORY).resolve() and not branch
            c.execute('''CREATE SCHEMA "Learner"; CREATE SCHEMA curriculum; CREATE SCHEMA "Audit";
              CREATE TABLE "Learner".learners(id bigint PRIMARY KEY,enrolment_id bigint,aptem_id bigint);
              CREATE TABLE curriculum.free_courses(id text PRIMARY KEY,status text);
              CREATE TABLE curriculum.free_course_weeks(id text PRIMARY KEY,course_id text REFERENCES curriculum.free_courses(id));
              CREATE TABLE curriculum.free_programme_components(id varchar PRIMARY KEY,free_module_id text REFERENCES curriculum.free_course_weeks(id),expected_otjh numeric,deleted_at timestamptz);
              CREATE TABLE curriculum.historical_components(id varchar PRIMARY KEY);
              CREATE TABLE "Learner".learner_free_courses(id bigint PRIMARY KEY,learner_id bigint REFERENCES "Learner".learners(id),free_course_ref text REFERENCES curriculum.free_courses(id),UNIQUE(learner_id,free_course_ref));
              CREATE TABLE "Learner".learner_free_course_historical_activities(assignment_id bigint REFERENCES "Learner".learner_free_courses(id),historical_component_ref varchar REFERENCES curriculum.historical_components(id),PRIMARY KEY(assignment_id,historical_component_ref));
              CREATE TABLE "Learner".learner_progress_entries(id bigint PRIMARY KEY,learner_id bigint,free_course_ref text,free_component_ref text,actual_seconds bigint,accepted boolean,monthly_target_id bigint,reporting_month text,kind text,completed boolean,source_payload jsonb,deleted_at timestamptz,ksbs jsonb DEFAULT '[]',ksb_evidence_accepted boolean DEFAULT true);
              CREATE TABLE "Learner".learner_activity_sources(id bigint PRIMARY KEY,learner_id bigint,canonical_progress_id bigint REFERENCES "Learner".learner_progress_entries(id),actual_seconds bigint);
              CREATE TABLE "Learner".subject_activity_attempts(id uuid PRIMARY KEY,learner_id bigint,free_component_ref text,historical_component_ref text,answers jsonb,completed boolean,source_activity_fk bigint,
                enrolment_id bigint,aptem_id bigint,group_id bigint,activity_id bigint,definition jsonb,score_percent numeric,submitted_at timestamptz);
              CREATE TABLE "Learner".learner_free_course_progress(id bigint PRIMARY KEY,learner_id bigint,component_ref text,is_completed boolean);
              CREATE TABLE "Learner".ksb_learner_free_course_progress(id bigint PRIMARY KEY,progress_id bigint,evidence jsonb);
              CREATE TABLE "Learner".learner_monthly_targets(id bigint PRIMARY KEY,learner_id bigint,report_month text,month_status text,target_hours numeric,actual_seconds_total bigint,actual_updated_at timestamptz,actual_summary jsonb);
              CREATE TABLE "Learner".learner_monthly_signatures(learner_id bigint,report_month text);
              CREATE TABLE "Learner".manual_month_finalization_events(id bigint,learner_id bigint,report_month text,event_type text);
              CREATE TABLE "Learner".monthly_audit_signoffs(learner_id text,report_month text);
              CREATE TABLE "Audit".monthly_audit_signoffs(learner_id text,report_month text);
              CREATE TABLE "Learner".learner_training_plan_components(id bigint,planned_hours numeric);
              CREATE VIEW "Learner".programme_progress_entries AS SELECT * FROM "Learner".learner_progress_entries
                WHERE free_course_ref IS NULL AND free_component_ref IS NULL;''')
            # Real reporting invalidator, wired to fixture Progress to detect leakage.
            from .monthly_actual_event_contract import INVALIDATOR_SQL, event_definition, direct
            c.execute(INVALIDATOR_SQL)
            c.execute(event_definition(0, direct('learner_id'), ['id','learner_id','actual_seconds','accepted']))
            for op in ('INSERT','UPDATE','DELETE'):
                refs=('OLD TABLE AS old_rows ' if op!='INSERT' else '')+('NEW TABLE AS new_rows' if op!='DELETE' else '')
                c.execute(f'''CREATE TRIGGER monthly_actual_event_0_{op.lower()} AFTER {op} ON "Learner".learner_progress_entries
                  REFERENCING {refs} FOR EACH STATEMENT EXECUTE FUNCTION "Learner".monthly_actual_event_0()''')
            topology_sql = "SELECT tgname,tgenabled,pg_get_triggerdef(oid),pg_get_functiondef(tgfoid) FROM pg_trigger WHERE NOT tgisinternal AND tgname LIKE 'monthly_actual_event_0_%' ORDER BY tgname"
            c.execute(topology_sql)
            existing_triggers = c.fetchall()
            cls.migration = importlib.import_module('learner_api.migrations.0044_free_course_credits')
            cls.migration.install(None, SimpleNamespace(connection=connections['enrolment'], execute=c.execute))
            c.execute(topology_sql)
            assert c.fetchall() == existing_triggers, 'Migration changed pre-existing reporting triggers'
            for relation in ('"Learner".free_course_credits','"Learner".free_course_credit_sources',
                             '"Learner".free_course_credit_revisions','curriculum.free_course_credit_policy_versions'):
                c.execute('SELECT count(*) FROM '+relation)
                assert c.fetchone()==(0,), 'Schema migration must not seed credits or policies'

    def sql(self, query, args=None):
        with connections['enrolment'].cursor() as c:
            c.execute(query, args)
            return c.fetchall() if c.description else None

    def setUp(self):
        self.sql('''TRUNCATE "Learner".free_course_credit_revisions,"Learner".free_course_credit_sources,
          "Learner".free_course_credits,curriculum.free_course_credit_policy_versions,
          "Learner".learner_free_course_historical_activities,"Learner".learner_free_courses,
          "Learner".learner_activity_sources,"Learner".learner_progress_entries,"Learner".subject_activity_attempts,
          "Learner".learner_free_course_progress,"Learner".ksb_learner_free_course_progress,
          "Learner".learner_monthly_targets,"Learner".learner_monthly_signatures,
          "Learner".manual_month_finalization_events,"Learner".monthly_audit_signoffs,"Audit".monthly_audit_signoffs,
          "Learner".learner_training_plan_components,
          curriculum.historical_components,curriculum.free_programme_components,curriculum.free_course_weeks,
          curriculum.free_courses,"Learner".learners''')
        self.sql('''INSERT INTO "Learner".learners VALUES(419,1419,2419),(431,1431,2431),(999,1999,2999);
          INSERT INTO curriculum.free_courses VALUES('A','active'),('B','active');
          INSERT INTO curriculum.free_course_weeks VALUES('WA','A'),('WB','B');
          INSERT INTO curriculum.free_programme_components VALUES('A1','WA',99,NULL),('A2','WA',1,NULL),('B1','WB',2,NULL);
          INSERT INTO curriculum.historical_components VALUES('H1'),('H2');
          INSERT INTO "Learner".learner_free_courses VALUES(1,419,'A'),(2,431,'A'),(3,999,'B');
          INSERT INTO "Learner".learner_free_course_historical_activities VALUES(1,'H1'),(3,'H2');
          INSERT INTO "Learner".learner_progress_entries(id,learner_id,free_course_ref,free_component_ref,actual_seconds,accepted,monthly_target_id,reporting_month,kind,completed,source_payload) VALUES
            (693136,419,'A','A1',8160,true,12064,'2026-10','component',true,'{}'),
            (693132,419,'A','A2',1920,true,123,'2026-10','component',true,'{}'),
            (693134,419,'A','A2',1920,true,123,'2026-10','component',true,'{}'),
            (908308,431,'A','A1',174,true,13171,'2026-10','component',true,'{}'),
            (908310,431,'A','A2',97,true,13171,'2026-10','component',true,'{}'),
            (900,419,NULL,NULL,7200,true,123,'2026-10','component',true,'{}');
          INSERT INTO "Learner".learner_activity_sources VALUES(847782,419,693136,8160);
          INSERT INTO "Learner".learner_free_course_progress VALUES(1,419,'A1',true),(2,431,'A1',true),(3,431,'A2',true);
          INSERT INTO "Learner".ksb_learner_free_course_progress VALUES(1,1,'{"synthetic":"original"}');
          INSERT INTO "Learner".learner_training_plan_components VALUES(1,15);
          INSERT INTO "Learner".learner_monthly_targets VALUES(123,419,'2026-10','open',10,7200,now(),'{}'),(13171,431,'2026-10','partially_signed',20,3600,now(),'{}'),(124,419,'2026-11','locked',10,3600,now(),'{}');
          INSERT INTO "Learner".learner_monthly_signatures VALUES(431,'2026-10');
          INSERT INTO "Learner".manual_month_finalization_events VALUES(1,419,'2026-11','finalized');''')
        self.attempt = str(uuid4())
        self.sql('INSERT INTO "Learner".subject_activity_attempts(id,learner_id,free_component_ref,answers,completed) VALUES(%s,419,\'A1\',\'{"answer":"original"}\',true)', [self.attempt])
        self.sql('''INSERT INTO curriculum.free_course_credit_policy_versions VALUES
          (%s,'A',1,'historical','historical_import','verified effective historical award','{}','{}','staff:synthetic',now(),'fixture approval'),
          (%s,'B',1,'native','no_award','no selection','{}','{}','staff:synthetic',now(),'fixture no award')''', [POLICY, NO_AWARD])

    def payload(self, seconds=8160, **changes):
        p=dict(free_course_ref='A',free_component_ref='A1',policy_version_id=POLICY,
            actual_seconds=seconds,acceptance_status='accepted',basis='manual:journal-progress',
            sources=[dict(namespace='fixture',source_relation='progress',source_key='693136',
                fingerprint='original-captured-hash',evidence_role='accepted historical evidence',capture_ref='fixture',
                progress_id=693136,activity_source_id=847782)])
        p.update(changes)
        return p

    def command(self, operation='import', version=0, payload=None, **changes):
        kw=dict(learner_id=419,credit_key='progress:693136',command_key=str(uuid4()),expected_version=version,
                operation=operation,actor_ref='staff:synthetic',reason='verified fixture decision',
                payload=self.payload() if payload is None else payload)
        kw.update(changes)
        return write_credit(**kw)

    def total(self, owner=419):
        return read_credits(owner,['A'])['A']['accepted_actual_seconds']

    def test_confirmed_correction_is_replacement_not_additive_and_preserves_other_credits(self):
        self.command()
        for ident in (693132,693134):
            p=self.payload(1920,free_component_ref='A2');p['sources'][0].update(source_key=str(ident),progress_id=ident,activity_source_id=None)
            self.command(payload=p,credit_key='progress:'+str(ident))
        before=self.total()
        self.command('correct',1,dict(actual_seconds=10080))
        self.assertEqual(self.total()-before,1920)
        self.assertEqual(self.total(),13920)
        self.assertEqual(self.sql('SELECT actual_seconds FROM "Learner".learner_progress_entries WHERE id=693136'),[(8160,)])

    def test_raphael_import_replay_preserves_existing_legacy_and_target(self):
        for ident,component,seconds in [(908308,'A1',174),(908310,'A2',97)]:
            p=self.payload(seconds,free_component_ref=component)
            p['sources'][0].update(source_key=str(ident),progress_id=ident,activity_source_id=None)
            for _ in range(2):self.command(payload=p,learner_id=431,credit_key='progress:'+str(ident))
        self.assertEqual(self.total(431),271)
        self.assertEqual(self.sql('SELECT id,actual_seconds,monthly_target_id FROM "Learner".learner_progress_entries WHERE learner_id=431 ORDER BY id'),[(908308,174,13171),(908310,97,13171)])
        self.assertEqual(self.sql('SELECT count(*) FROM "Learner".free_course_credits'),[(2,)])

    def test_command_replay_conflict_and_stale_versions(self):
        first=self.command(command_key='one')
        self.assertTrue(self.command(command_key='one')['replayed'])
        self.command('correct',1,dict(actual_seconds=10080))
        self.assertTrue(self.command(command_key='one')['replayed'])
        self.assertTrue(self.command()['replayed'])
        self.assertEqual(self.total(),10080)
        with self.assertRaises(CreditConflict):self.command(command_key='one',payload=self.payload(2))
        with self.assertRaises(CreditConflict):self.command('correct',1,dict(actual_seconds=3))
        self.assertEqual(first['credit']['version'],1)

    def test_pending_rejected_acceptance_and_revocation(self):
        self.command(payload=self.payload(50,acceptance_status='pending'))
        self.assertEqual(self.total(),0)
        self.command('decide',1,dict(acceptance_status='rejected'));self.assertEqual(self.total(),0)
        self.command('decide',2,dict(acceptance_status='accepted'));self.assertEqual(self.total(),50)
        self.command('decide',3,dict(acceptance_status='rejected'));self.assertEqual(self.total(),0)

    def test_pending_correction_and_rejection_do_not_remove_accepted_amount(self):
        self.command();proposal=self.command('propose',1,dict(actual_seconds=10080))
        self.assertEqual(self.total(),8160)
        self.command('reject_proposal',1,dict(proposal_id=proposal['revision_id']))
        self.assertEqual(self.total(),8160)
        with self.assertRaises(CreditConflict):self.command('approve_proposal',1,dict(proposal_id=proposal['revision_id']))
        proposal=self.command('propose',1,dict(actual_seconds=10080))
        self.command('approve_proposal',1,dict(proposal_id=proposal['revision_id']))
        self.assertEqual(self.total(),10080)

    def test_stale_proposal_is_not_applied(self):
        self.command();p=self.command('propose',1,dict(actual_seconds=9))
        self.command('correct',1,dict(actual_seconds=7))
        with self.assertRaises(CreditConflict):self.command('approve_proposal',2,dict(proposal_id=p['revision_id']))
        self.assertEqual(self.total(),7)

    def test_unknown_zero_and_pending_are_distinct(self):
        self.command(payload=self.payload(None))
        self.assertIsNone(self.total())
        self.assertEqual(read_credits(419,['A'])['A']['unknown_accepted_credit_count'],1)
        self.command('correct',1,dict(actual_seconds=0))
        self.assertEqual(self.total(),0)
        self.assertEqual(read_credits(419,['A'])['A']['unknown_accepted_credit_count'],0)
        for bad in (-1, True, 1.5, '1',2**63):
            with self.assertRaises(ValueError):self.command('correct',2,dict(actual_seconds=bad))

    def test_archive_reserves_sources_and_history(self):
        self.command();self.command('archive',1,{})
        self.assertEqual(self.total(),0)
        self.assertTrue(self.command()['replayed'])
        with self.assertRaises(DatabaseError):self.command(credit_key='different')
        with self.assertRaises(CreditConflict):self.command('correct',2,dict(actual_seconds=10))
        for table in ('free_course_credit_revisions','free_course_credit_sources','free_course_credits'):
            with self.assertRaises(DatabaseError):self.sql('DELETE FROM "Learner".'+table)
        self.assertEqual(self.sql('SELECT count(*) FROM "Learner".free_course_credit_revisions'),[(2,)])

    def test_wrong_learner_course_policy_and_attempt_are_rejected(self):
        cases=[dict(learner_id=999),dict(payload=self.payload(free_component_ref='B1')),
               dict(payload=self.payload(policy_version_id=NO_AWARD))]
        for kw in cases:
            with self.subTest(kw=kw),self.assertRaises(DatabaseError):self.command(**kw)
        p=self.payload();p['sources'][0]['attempt_id']=self.attempt
        self.command(payload=p)
        self.sql("INSERT INTO \"Learner\".learner_free_courses VALUES(4,999,'A')")
        p=self.payload();p['sources'][0].update(progress_id=None,activity_source_id=None,attempt_id=self.attempt)
        with self.assertRaises(DatabaseError):self.command(payload=p,learner_id=999)

    def test_external_source_identity_cannot_be_reused_by_another_learner(self):
        p = self.payload()
        p['sources'][0].update(progress_id=None, activity_source_id=None)
        self.command(payload=p)
        with self.assertRaises(DatabaseError):
            self.command(payload=p, learner_id=431, credit_key='different-owner')
        self.assertEqual(self.total(431), 0)

    def test_aliases_cannot_duplicate_the_same_legacy_award(self):
        self.command()
        p=self.payload();p['sources'][0].update(namespace='other',source_key='847782',progress_id=None)
        with self.assertRaises(DatabaseError):self.command(payload=p,credit_key='different')
        self.assertEqual(self.total(),8160)

    def test_attempt_source_progress_aliases_resolve_to_one_award(self):
        self.sql('UPDATE "Learner".subject_activity_attempts SET source_activity_fk=847782 WHERE id=%s',[self.attempt])
        p=self.payload();p['sources'][0].update(progress_id=None,activity_source_id=None,attempt_id=self.attempt,source_key=self.attempt)
        self.command(payload=p)
        with self.assertRaises(DatabaseError):self.command(credit_key='duplicate-progress')
        self.assertEqual(self.total(),8160)

    def test_occurrence_timestamps_are_preserved_without_month_allocation(self):
        p=self.payload(occurred_started_at='2026-10-01T12:00:00+00:00',occurred_ended_at='2026-10-01T13:00:00+00:00')
        original=self.command(payload=p)['credit']
        corrected=self.command('correct',1,dict(actual_seconds=10080))['credit']
        self.assertEqual(original['occurred_started_at'],corrected['occurred_started_at'])
        self.assertEqual(original['occurred_ended_at'],corrected['occurred_ended_at'])
        self.assertNotIn('monthly_target_id',corrected)

    def test_native_awards_require_policy_and_expected_hours_are_never_used(self):
        p=self.payload(None,free_course_ref='B',free_component_ref='B1',policy_version_id=NO_AWARD)
        p['sources'][0].update(progress_id=None,activity_source_id=None,source_key='native-B1')
        with self.assertRaises(DatabaseError):self.command(payload=p,learner_id=999)
        p['acceptance_status']='pending';self.command(payload=p,learner_id=999)
        self.assertEqual(read_credits(999,['B'])['B']['duration_state'],'not_applicable')
        self.assertIsNone(read_credits(999,['B'])['B']['accepted_actual_seconds'])
        with self.assertRaises(DatabaseError):self.command('decide',1,dict(acceptance_status='accepted'),learner_id=999)
        self.command();self.sql("UPDATE curriculum.free_programme_components SET expected_otjh=10000,deleted_at=now() WHERE id='A1'")
        self.assertEqual(self.total(),8160)

    def test_historical_membership_and_parent_ownership_guards(self):
        p=self.payload(10,free_component_ref=None,historical_component_ref='H1')
        p['sources'][0].update(progress_id=None,activity_source_id=None,source_key='historical-H1')
        self.command(payload=p)
        self.assertEqual(self.total(),10)
        with self.assertRaises(DatabaseError):self.sql('DELETE FROM "Learner".learner_free_course_historical_activities WHERE assignment_id=1')
        p=self.payload(free_component_ref=None,historical_component_ref='H2');p['sources'][0].update(progress_id=None,activity_source_id=None)
        with self.assertRaises(DatabaseError):self.command(payload=p,credit_key='bad-history')
        self.command(credit_key='native')
        for sql in ["UPDATE curriculum.free_programme_components SET free_module_id='WB' WHERE id='A1'",
                    "UPDATE curriculum.free_course_weeks SET course_id='B' WHERE id='WA'",
                    'UPDATE "Learner".learner_free_courses SET learner_id=999 WHERE id=1',
                    'UPDATE "Learner".learner_progress_entries SET learner_id=999 WHERE id=693136']:
            with self.assertRaises(DatabaseError):self.sql(sql)

    def test_assignment_removal_hides_but_does_not_delete_native_credit(self):
        self.command()
        self.sql('DELETE FROM "Learner".learner_free_course_historical_activities WHERE assignment_id=1')
        self.sql('DELETE FROM "Learner".learner_free_courses WHERE id=1')
        self.assertEqual(read_credits(419,['A']),{})
        self.assertEqual(self.sql('SELECT actual_seconds FROM "Learner".free_course_credits'),[(8160,)])

    def test_unaudited_sql_updates_fail_and_policies_are_immutable(self):
        self.command()
        with self.assertRaises(DatabaseError):self.sql('UPDATE "Learner".free_course_credits SET actual_seconds=3,version=2')
        with self.assertRaises(DatabaseError):self.sql("UPDATE curriculum.free_course_credit_policy_versions SET award_mode='no_award'")
        self.assertEqual(self.total(),8160)

    def test_concurrent_imports_and_corrections(self):
        def run_parallel(fn):
            barrier=Barrier(2)
            def worker(n):
                try:
                    barrier.wait(timeout=10)
                    return fn(n)
                except CreditConflict:
                    return 'conflict'
                finally:
                    connections.close_all()
            with ThreadPoolExecutor(max_workers=2) as pool:return list(pool.map(worker,range(2)))
        result=run_parallel(lambda n:self.command())
        self.assertEqual(sum(r['replayed'] for r in result),1)
        result=run_parallel(lambda n:self.command('correct',1,dict(actual_seconds=100+n)))
        self.assertEqual(result.count('conflict'),1)
        self.assertIn(self.total(),(100,101))
        self.assertEqual(self.sql('SELECT count(*) FROM "Learner".free_course_credit_revisions'),[(2,)])

    def test_programme_monthly_completion_attempt_ksb_and_plan_isolation(self):
        tables=['learner_progress_entries','learner_activity_sources','subject_activity_attempts',
                'learner_free_course_progress','ksb_learner_free_course_progress','learner_monthly_targets',
                'learner_monthly_signatures','manual_month_finalization_events','learner_training_plan_components']
        def snapshot():return {t:self.sql('SELECT to_jsonb(t) FROM "Learner".'+t+' t ORDER BY to_jsonb(t)::text') for t in tables}
        def triggers():return self.sql("SELECT tgname,tgenabled,pg_get_triggerdef(oid),pg_get_functiondef(tgfoid) FROM pg_trigger WHERE NOT tgisinternal ORDER BY tgname")
        from . import canonical_learning as canonical,monthly_actuals,monthly_log_attendance
        def projection():
            records=[json.loads(x[0]) if isinstance(x[0],str) else x[0] for x in self.sql('SELECT to_jsonb(t) FROM "Learner".learner_progress_entries t WHERE learner_id=419')]
            # Same preloaded-document contract as the production summary loader;
            # this fixture has no documents or external attendance.
            for record in records:record['_monthly_documents_loaded']=True
            with patch.object(canonical,'entries_for',return_value=records),patch.object(monthly_log_attendance,'read_rows',return_value=[]):
                states,totals,complete,recs,unallocated=monthly_actuals.project({'id':419,'enrolment_id':1419}, {'2026-10':10},journal=True)
                return states,totals,canonical.metrics_from_records(recs,{'2026-10':10})
        before,topology,calculated=snapshot(),triggers(),projection()
        self.assertEqual(calculated[1]['accepted_hours'],2)
        self.assertEqual(calculated[0]['2026-10']['actual_hours'],2)
        self.command();self.command('correct',1,dict(actual_seconds=10080))
        self.assertEqual(snapshot(),before);self.assertEqual(triggers(),topology);self.assertEqual(projection(),calculated)
        self.assertEqual(self.sql('SELECT sum(actual_seconds) FROM "Learner".programme_progress_entries'),[(7200,)])
        # Positive control: the fixture's enabled reporting invalidator really fires.
        self.sql('UPDATE "Learner".learner_progress_entries SET actual_seconds=7201 WHERE id=900')
        self.assertEqual(self.sql('SELECT actual_seconds_total FROM "Learner".learner_monthly_targets WHERE id=123'),[(None,)])

    def test_partial_unknown_and_known_aggregate_uses_one_reader(self):
        self.command(payload=self.payload(None))
        p=self.payload(1920,free_component_ref='A2');p['sources'][0].update(source_key='693132',progress_id=693132,activity_source_id=None)
        self.command(payload=p,credit_key='other')
        result=read_credits(419,['A'])['A']
        self.assertEqual(result['duration_state'],'partial')
        self.assertIsNone(result['accepted_actual_seconds'])
        self.assertEqual(result['known_accepted_seconds'],1920)
        self.assertEqual(sum(a['known_accepted_seconds'] for a in result['activities']),1920)

    def test_database_cardinality_duration_and_immutable_identity_constraints(self):
        for fields in [dict(free_component_ref=None),dict(historical_component_ref='H1')]:
            with self.assertRaises(DatabaseError):self.command(payload=self.payload(**fields))
        self.command()
        for statement in ["UPDATE \"Learner\".free_course_credits SET actual_seconds=-1,version=2",
                          "UPDATE \"Learner\".free_course_credits SET actual_seconds=NULL,duration_state='known',version=2",
                          "UPDATE \"Learner\".free_course_credits SET credit_key='renamed',version=2",
                          "UPDATE \"Learner\".free_course_credit_revisions SET reason='rewritten'",
                          "UPDATE \"Learner\".free_course_credit_sources SET fingerprint='rewritten'"]:
            with self.assertRaises(DatabaseError):self.sql(statement)

    def test_migration_order_explains_attempt_owner_route_difference(self):
        old=importlib.import_module('learner_api.migrations.0032_subject_attempt_monthly_target_link')
        from . import monthly_actual_event_contract as current
        spec=next(s for s in current.SPECS if s[0]==11)
        with transaction.atomic(using='enrolment'):
            self.sql(old.events.definition(old.EVENT_INDEX,old.events.direct('learner_id')+' UNION '+old.OLD_OWNER,[*old.OLD_FIELDS,'learner_id']))
            self.sql('''CREATE TRIGGER fc_fixture_attempt_event AFTER INSERT ON "Learner".subject_activity_attempts
              REFERENCING NEW TABLE AS new_rows FOR EACH STATEMENT EXECUTE FUNCTION "Learner".monthly_actual_event_11()''')
            self.sql('INSERT INTO "Learner".subject_activity_attempts(id,learner_id,free_component_ref) VALUES(%s,419,\'A1\')',[str(uuid4())])
            self.assertEqual(self.sql('SELECT actual_seconds_total FROM "Learner".learner_monthly_targets WHERE id=123'),[(None,)])
            self.sql('UPDATE "Learner".learner_monthly_targets SET actual_seconds_total=7200 WHERE id=123')
            self.sql(current.event_definition(11,spec[3],spec[4]))
            self.sql('INSERT INTO "Learner".subject_activity_attempts(id,learner_id,free_component_ref) VALUES(%s,419,\'A1\')',[str(uuid4())])
            self.assertEqual(self.sql('SELECT actual_seconds_total FROM "Learner".learner_monthly_targets WHERE id=123'),[(7200,)])
            self.sql('INSERT INTO "Learner".subject_activity_attempts(id,learner_id,enrolment_id,aptem_id) VALUES(%s,419,1419,2419)',[str(uuid4())])
            self.assertEqual(self.sql('SELECT actual_seconds_total FROM "Learner".learner_monthly_targets WHERE id=123'),[(None,)])
            transaction.set_rollback(True,using='enrolment')
