"""Real Studio persistence/migration on a new verified loopback PostgreSQL cluster.

No configured LMS DB is used. External service calls are forbidden. Synthetic
curriculum/learner fixtures only; the real Studio migration/store/readers run.
"""
import copy
import importlib
import json
import os
import socket
from pathlib import Path
import sys
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'backend'))


def run(config):
    port=config['port']
    local=f'postgresql://postgres@127.0.0.1:{port}/postgres'
    os.environ.update(DJANGO_SETTINGS_MODULE='config.settings',DJANGO_USE_SQLITE='false',
        DB_POOL='false',DATABASE_URL=local,DATABASEURL=local,Database_url=local,
        ENROLMENT_DATABASE_URL=local,NEW_ENDPOINT_URL='',ASSISTANT_CONVERSATIONS_DATABASE_URL='',
        TICKETING_DATABASE_URL='',AUDIT_DATABASE_URL='',AUDIT_CLONE_DATABASE_URL='',KBC_ATTENDANCE_DATABASE_URL='',
        RUN_APP_ON_TEST_BRANCH='false',USE_SECURITY_TEST_BRANCH='false',CURRICULUM_WARM='0',CACHE_URL='',REDIS_URL='',NEON_BRANCH_ID='')
    os.environ['LASR-ADUTIOD-CLNE']=''
    sys.argv=[sys.argv[0],'shell']
    import django
    from django.conf import settings
    settings.CACHES={'default':{'BACKEND':'django.core.cache.backends.locmem.LocMemCache'}}
    assert set(settings.DATABASES)=={'default','enrolment'}
    for configured in settings.DATABASES.values():
        assert configured['HOST']=='127.0.0.1' and int(configured['PORT'])==port and configured['NAME']=='postgres'
    from django.db.backends.base.base import BaseDatabaseWrapper
    original_ensure=BaseDatabaseWrapper.ensure_connection
    def local_connection(db):
        configured=db.settings_dict
        assert configured['HOST']=='127.0.0.1' and int(configured['PORT'])==port and configured['NAME']=='postgres'
        return original_ensure(db)
    BaseDatabaseWrapper.ensure_connection=local_connection
    original_connect=socket.socket.connect
    def local_socket(sock,address):
        # Windows implements asyncio's internal socketpair using its own fresh
        # loopback listener. Permit only that stdlib caller, never arbitrary ports.
        frame=sys._getframe(1)
        caller=frame.f_code
        internal_pair=(caller.co_filename==socket.__file__ and caller.co_name=='_fallback_socketpair'
                       and isinstance(address,tuple) and address[0]=='127.0.0.1')
        # Twisted's Windows waker similarly connects two sockets it just made.
        server=frame.f_locals.get('server')
        internal_waker=(frame.f_globals.get('__name__')=='twisted.internet._signals'
                        and caller.co_name=='__init__' and sock is frame.f_locals.get('client')
                        and isinstance(server,socket.socket) and server.getsockname()==address
                        and isinstance(address,tuple) and address[0]=='127.0.0.1')
        if not (internal_pair or internal_waker) and (not isinstance(address,tuple) or address[:2]!=('127.0.0.1',port)):
            raise AssertionError('External network forbidden in isolated rehearsal')
        return original_connect(sock,address)
    socket.socket.connect=local_socket
    import requests, urllib.request
    def deny(*a,**kw):raise AssertionError('External services forbidden in isolated rehearsal')
    requests.sessions.Session.request=deny;urllib.request.urlopen=deny
    django.setup()
    from django.db import connection,connections,transaction,IntegrityError
    from curriculum_api.catalogue.infrastructure import studio_week_points as store
    from curriculum_api.catalogue.api.web_week_points import RevisionConflict, read_configurations as shared_read
    from learner_api import studio_points as reader
    from learner_api.web_week_points import project_points
    from learner_api.weekly_certificate import point_progress
    from coach_api.weekly_learning import activity_completion,progress_index
    from learner_api.weekly_hours import activity_hours_index,selected_activity_hours
    from learner_api.progress_rules import progress_counts_as_achieved
    migration=importlib.import_module('curriculum_api.migrations.0104_studio_week_points')
    assert set(settings.DATABASES)=={'default','enrolment'}
    for db in settings.DATABASES.values():
        assert db['HOST']=='127.0.0.1' and int(db['PORT'])==port and db['NAME']=='postgres'
    with connection.cursor() as c:
        c.execute("SELECT host(inet_server_addr()),inet_server_port(),current_setting('neon.branch_id',true)")
        assert c.fetchone()==('127.0.0.1',port,None)
        c.execute('''CREATE SCHEMA curriculum;CREATE SCHEMA "Learner";
          CREATE TABLE curriculum.modules(module_catalogue_id text PRIMARY KEY,title text,status text);
          CREATE TABLE curriculum.weeks(id text PRIMARY KEY,module_catalogue_id text REFERENCES curriculum.modules(module_catalogue_id),title text,status text,display_order int,UNIQUE(id,module_catalogue_id));
          CREATE TABLE curriculum.components(id text PRIMARY KEY,week_id text REFERENCES curriculum.weeks(id),module_catalogue_id text REFERENCES curriculum.modules(module_catalogue_id),type text,title text,status text,display_order int,expected_otjh numeric);
          CREATE TABLE curriculum.web_week_points(week_id text PRIMARY KEY,module_id text,points_json text,revision int,updated_by bigint,updated_at timestamptz);
          CREATE TABLE "Learner".learner_training_plan_modules(id bigint PRIMARY KEY,learner_id bigint,curriculum_module_id text,position int);
          CREATE TABLE "Learner".learner_training_plan_weeks(id bigint PRIMARY KEY,plan_module_id bigint,curriculum_week_id text,position int);
          CREATE TABLE "Learner".learner_training_plan_components(id bigint PRIMARY KEY,plan_week_id bigint,curriculum_component_id text,position int);
          CREATE TABLE "Learner".learner_progress_entries(id bigint GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,learner_id bigint,component_ref text,kind text,quiz_ref text,passed bool,submitted_at timestamptz,actual_seconds int,ksb_code text,grade numeric,session_ref text UNIQUE);
          INSERT INTO curriculum.modules VALUES('M1','Synthetic PMP','active'),('M2','Other module','active');
          INSERT INTO curriculum.weeks VALUES('W1','M1','Session','active',1),('W2','M2','Other','active',1);
          INSERT INTO curriculum.components VALUES('R1','W1','M1','reading','Reading','active',1,0.5),('Q1','W1','M1','quiz','Quiz','active',2,0.25),('EXTRA','W1','M1','reading','Unmatched','active',3,0),('OTHER','W2','M2','reading','Other','active',1,1),('HIDDEN','W1','M1','reading','Hidden','inactive',4,0);
          INSERT INTO "Learner".learner_training_plan_modules VALUES(10,1,'M1',1),(20,2,'M2',1);
          INSERT INTO "Learner".learner_training_plan_weeks VALUES(11,10,'W1',1),(21,20,'W2',1);
          INSERT INTO "Learner".learner_training_plan_components VALUES(1,11,'R1',1),(2,11,'Q1',2),(3,11,'EXTRA',3),(4,21,'OTHER',1);
          INSERT INTO curriculum.web_week_points VALUES('W1','M1','[{"id":"SHARED","title":"Existing shared Point","componentIds":["R1","Q1"]}]',4,99,now());''')
    # Minimal synthetic columns used by the actual shared Weekly reader. Calendar
    # placement and live/external evidence are deterministic test doubles only.
    with connection.cursor() as c:
        c.execute("""ALTER TABLE curriculum.modules ADD COLUMN start_date date DEFAULT '2026-12-07',ADD COLUMN end_date date DEFAULT '2026-12-13',
          ADD COLUMN sessions_number int DEFAULT 1,ADD COLUMN cohort_id text,ADD COLUMN group_id text,
          ADD COLUMN session_overrides jsonb DEFAULT '{}',ADD COLUMN weekly_schedule jsonb DEFAULT '{}',
          ADD COLUMN calendar_country_code text,ADD COLUMN observe_public_holidays bool DEFAULT false,
          ADD COLUMN weekend_days_mode text,ADD COLUMN weekend_days int[],ADD COLUMN week_boundary_mode text,
          ADD COLUMN week_starts_on int,ADD COLUMN schedule_mode text,ADD COLUMN source_type text,ADD COLUMN source_id text,
          ADD COLUMN session_week_day text,ADD COLUMN session_start_time text,ADD COLUMN session_end_time text;
          ALTER TABLE curriculum.weeks ADD COLUMN week_number int DEFAULT 1,ADD COLUMN summary text DEFAULT '',
          ADD COLUMN learning_outcomes jsonb DEFAULT '[]',ADD COLUMN holiday_note_enabled bool DEFAULT false,ADD COLUMN holiday_note text DEFAULT '';
          ALTER TABLE curriculum.components ADD COLUMN settings_json jsonb DEFAULT '{"readingContent":"Synthetic resource"}',ADD COLUMN live_sessions_link text;
          CREATE TABLE curriculum.groups(group_id text,session_week_day text,session_start_time text,session_end_time text);
          CREATE TABLE curriculum.source_courses(source_system text,source_course_ref text,curriculum_module_ref text,source_payload jsonb,deleted_at timestamptz);
          CREATE TABLE curriculum.quiz_component_links(component_id text,quiz_id bigint);
          CREATE TABLE curriculum.quizzes(id bigint PRIMARY KEY,title text,duration int,time_unit text,questions int);
          INSERT INTO curriculum.quizzes VALUES(6151,'Synthetic quiz',15,'minutes',15);
          INSERT INTO curriculum.quiz_component_links VALUES('Q1',6151);
          CREATE TABLE curriculum.ksb_standard_definitions(id bigint PRIMARY KEY,ksb_code text,ksb_description text,standard_ref text,standard_version text);
          CREATE TABLE curriculum.ksb_component_mappings(id bigint,component_id text,standard_ksb_id bigint,status text,classification text,weight numeric,weight_class text,source_type text,source_id text);
          INSERT INTO curriculum.ksb_standard_definitions VALUES(1,'K1','Knowledge','S1','1'),(2,'S1','Skill','S1','1');
          INSERT INTO curriculum.ksb_component_mappings VALUES(1,'R1',1,'active','main',100,NULL,NULL,NULL),(2,'Q1',2,'active','main',100,NULL,NULL,NULL);
          CREATE TABLE curriculum.live_sessions(id text,module_catalogue_id text,module_title text,start_datetime timestamp,duration_minutes int,join_url text,status text,repeat_pattern text);
          CREATE TABLE curriculum.live_session_occurrences(id text,live_session_id text,status text,scheduled_start timestamp,scheduled_end timestamp,attendance_report_id text,join_url text);
          CREATE TABLE curriculum.live_session_attendance(occurrence_id text,email text,total_attendance_seconds int);
          ALTER TABLE "Learner".learner_progress_entries ADD COLUMN module_ref text DEFAULT 'M1',ADD COLUMN accepted bool DEFAULT true;
        """)
    with connection.schema_editor() as editor:migration.forwards(None,editor)
    points=[{'id':'STUDIO','title':'Studio topic','componentIds':['R1','Q1']}]
    def sql(query,args=None):
        with connection.cursor() as c:
            c.execute(query,args)
            return c.fetchall() if c.description else []
    def query(query,args=None):
        with connection.cursor() as c:
            c.execute(query,args)
            return [dict(zip([col[0] for col in c.description],row)) for row in c.fetchall()]
    def read(owner_id=1):
        with patch.object(reader.canonical_learning,'require_profile',return_value={'id':owner_id,'learner_type':'commercial'}),patch.object(reader.canonical_learning,'query',side_effect=query):
            return reader.learner_points('commercial',7)
    protected=['curriculum.web_week_points','curriculum.components','"Learner".learner_training_plan_modules','"Learner".learner_training_plan_weeks','"Learner".learner_training_plan_components','"Learner".learner_progress_entries']
    def fingerprints():
        return {t:sql(f"SELECT count(*),md5(coalesce(string_agg(to_jsonb(t)::text,'' ORDER BY to_jsonb(t)::text),'')) FROM {t} t")[0] for t in protected}
    baseline=fingerprints()
    class Persistence(unittest.TestCase):
        def setUp(self):
            self.context=transaction.atomic();self.context.__enter__()
        def tearDown(self):
            transaction.set_rollback(True);self.context.__exit__(None,None,None)

        def test_jsonb_migration_keys_and_reverse_guard(self):
            from django.db.migrations.loader import MigrationLoader
            loader=MigrationLoader(None)
            self.assertEqual(loader.graph.leaf_nodes('curriculum_api'),[('curriculum_api','0104_studio_week_points')])
            self.assertEqual(loader.project_state().apps.get_model('curriculum_api','StudioWeekPoints')._meta.get_field('points_json').get_internal_type(),'JSONField')
            self.assertEqual(sql("SELECT data_type FROM information_schema.columns WHERE table_schema='curriculum' AND table_name='studio_week_points' AND column_name='points_json'"),[('jsonb',)])
            store.save_configuration('M1','W1',points,0,1)
            with self.assertRaises(RuntimeError),connection.schema_editor() as editor:migration.backwards(None,editor)
            for week,module in [('W1','M2'),('UNKNOWN','M1')]:
                with self.assertRaises(IntegrityError),transaction.atomic():
                    sql('INSERT INTO curriculum.studio_week_points VALUES(%s,%s,%s::jsonb,1,1,now())',[week,module,'[]'])

        def test_roundtrip_idempotency_and_stale_conflict(self):
            self.assertEqual(store.save_configuration('M1','W1',points,0,1),1)
            prior=sql('SELECT * FROM curriculum.studio_week_points')
            self.assertEqual(store.save_configuration('M1','W1',points,0,2),1)
            self.assertEqual(sql('SELECT * FROM curriculum.studio_week_points'),prior)
            changed=copy.deepcopy(points);changed[0]['title']='Changed'
            with self.assertRaises(RevisionConflict):store.save_configuration('M1','W1',changed,0,1)
            self.assertEqual(store.save_configuration('M1','W1',changed,1,1),2)
            with self.assertRaises(RevisionConflict):store.save_configuration('M1','W1',points,1,1)

        def test_duplicate_foreign_inactive_and_invalid_ids_rejected(self):
            for invalid in ([*points,*points],[{'id':'P','title':'Topic','componentIds':['R1','R1']}],
                            [{'id':'P','title':'Topic','componentIds':['OTHER']}],[{'id':'P','title':'Topic','componentIds':['HIDDEN']}],
                            [{'id':' ','title':'Topic','componentIds':['R1']}],[{'id':'../P','title':'Topic','componentIds':['R1']}],
                            [{'id':'P\n1','title':'Topic','componentIds':['R1']}],[{'id':'P','title':' ','componentIds':[]} ]):
                with self.assertRaises(ValueError):store.save_configuration('M1','W1',invalid,0,1)
            self.assertEqual(store.read_configurations(['W1']),{})

        def test_shared_fallback_override_and_explicit_empty(self):
            self.assertEqual(read()['weeks']['W1']['points'][0]['id'],'SHARED')
            store.save_configuration('M1','W1',points,0,1)
            self.assertEqual(read()['weeks']['W1']['points'],points)
            store.save_configuration('M1','W1',[],1,1)
            self.assertEqual(read()['weeks']['W1']['points'],[])
            self.assertEqual(fingerprints(),baseline)

        def test_unassigned_and_moved_components_never_grant_access(self):
            sql("INSERT INTO curriculum.components VALUES('UNASSIGNED','W1','M1','reading','Unassigned','active',5,0)")
            value=[{'id':'P','title':'Topic','componentIds':['R1','UNASSIGNED']}]
            store.save_configuration('M1','W1',value,0,1)
            self.assertEqual(read()['weeks']['W1']['points'][0]['componentIds'],['R1'])
            sql("UPDATE curriculum.components SET week_id='W2',module_catalogue_id='M2' WHERE id='R1'")
            self.assertEqual(read()['weeks']['W1']['points'],[])

        def test_archive_restore_reorder_and_copy_are_independent(self):
            store.save_configuration('M1','W1',points,0,1)
            sql("UPDATE curriculum.weeks SET status='inactive' WHERE id='W1'")
            self.assertEqual(read(),{'weeks':{}})
            with self.assertRaises(ValueError):store.save_configuration('M1','W1',[],1,1)
            sql("UPDATE curriculum.weeks SET status='active',display_order=9 WHERE id='W1'")
            sql("UPDATE curriculum.components SET display_order=8 WHERE id='R1'")
            self.assertEqual(read()['weeks']['W1']['points'],points)
            sql("INSERT INTO curriculum.weeks SELECT 'COPY',module_catalogue_id,title,status,display_order FROM curriculum.weeks WHERE id='W1'")
            sql("INSERT INTO curriculum.components SELECT id||'-COPY','COPY',module_catalogue_id,type,title,status,display_order,expected_otjh FROM curriculum.components WHERE week_id='W1'")
            self.assertEqual(store.read_configurations(['COPY']),{})
            self.assertEqual(store.read_configurations(['W1'])['W1']['points'],points)

        def test_parent_delete_restrict_and_scoped_cleanup(self):
            store.save_configuration('M1','W1',points,0,1)
            store.save_configuration('M2','W2',[{'id':'O','title':'Other','componentIds':['OTHER']}],0,1)
            with self.assertRaises(IntegrityError),transaction.atomic():sql("DELETE FROM curriculum.weeks WHERE id='W1'")
            self.assertEqual(store.release_module_configuration('M1'),1)
            self.assertIn('W2',store.read_configurations(['W2']))
            sql("DELETE FROM curriculum.components WHERE module_catalogue_id='M1'")
            sql("DELETE FROM curriculum.weeks WHERE module_catalogue_id='M1'")
            sql("DELETE FROM curriculum.modules WHERE module_catalogue_id='M1'")

        def test_existing_module_delete_workflow_removes_metadata_and_rolls_back_failures(self):
            from curriculum_api.catalogue.api.lifecycle_commands import permanent_module_delete_response
            from django.http import JsonResponse
            from unittest.mock import Mock
            import logging
            store.save_configuration('M1','W1',points,0,1)
            store.save_configuration('M2','W2',[{'id':'O','title':'Other','componentIds':['OTHER']}],0,1)
            def delete_rows(table,where,args):
                return sql('DELETE FROM '+table+' WHERE '+where+' RETURNING *',args)
            arguments=dict(AUTHORING_KSB_MAPPINGS_TABLE='unused',AUTHORING_MODULES_TABLE='curriculum.modules',
                DatabaseError=IntegrityError,IntegrityError=IntegrityError,JsonResponse=JsonResponse,
                MODULE_CHILD_AUTHORING_TABLES=['curriculum.components','curriculum.weeks'],clean_str=lambda value:str(value or ''),
                curriculum_row_effectively_deleted=lambda row:True,delete_rows=delete_rows,
                invalidate_curriculum_cache=Mock(),json_error=lambda message,status,**kwargs:JsonResponse({'error':message},status=status),
                ksb_mapping_placement=None,log_curriculum_decision=Mock(),logger=logging.getLogger(__name__),
                module_teams_calendar_block_response=lambda mid:None,permanent_delete_reference_refusal=lambda *args:None,
                transaction=transaction,release_studio_points=store.release_module_configuration)
            row={'module_catalogue_id':'M1'}
            # A later child failure must also restore the removed Studio configuration.
            with patch.dict(arguments,delete_rows=Mock(side_effect=IntegrityError('synthetic restriction'))):
                self.assertEqual(permanent_module_delete_response(row,**arguments).status_code,409)
            self.assertIn('W1',store.read_configurations(['W1']))
            response=permanent_module_delete_response(row,**arguments)
            self.assertEqual(response.status_code,200)
            self.assertEqual(store.read_configurations(['W1']),{})
            self.assertIn('W2',store.read_configurations(['W2']))

        def test_outer_rollback_preserves_all_records(self):
            with self.assertRaises(RuntimeError),transaction.atomic():
                store.save_configuration('M1','W1',points,0,1)
                raise RuntimeError('simulated later failure')
            self.assertEqual(store.read_configurations(['W1']),{})
            self.assertEqual(fingerprints(),baseline)

        def test_existing_programme_delete_workflow_is_fk_safe_and_scoped(self):
            from curriculum_api.catalogue.application.programme_deletion import permanently_delete_programme_structure
            from unittest.mock import Mock
            store.save_configuration('M1','W1',points,0,1)
            store.save_configuration('M2','W2',[{'id':'O','title':'Other','componentIds':['OTHER']}],0,1)
            def clause(column,values):
                return (f'"{column}"=ANY(%s)',[values]) if values else ('',[])
            def any_clause(clauses):
                valid=[(where,args) for where,args in clauses if where]
                return (' OR '.join(where for where,args in valid),[v for where,args in valid for v in args])
            removed=permanently_delete_programme_structure(
                {'candidates':['P1'],'childIds':{'moduleIds':['M1'],'weekIds':['W1'],'componentIds':['R1','Q1','EXTRA','HIDDEN']}},True,
                AUTHORING_COMPONENTS_TABLE='components',AUTHORING_KSB_MAPPINGS_TABLE='ksb_component_mappings',
                AUTHORING_MODULES_TABLE='modules',AUTHORING_WEEKS_TABLE='weeks',COHORT_AUTHORING_DETAILS_TABLE='cohorts',
                GROUPS_TABLE='groups',LIVE_SESSIONS_TABLE='live_sessions',calendar_holidays=Mock(),group_coaches=Mock(),
                curriculum_in_clause=clause,curriculum_where_any=any_clause,
                delete_rows=lambda table,where,args:sql('DELETE FROM curriculum.'+table+' WHERE '+where+' RETURNING *',args),
                table_exists=lambda table:sql('SELECT to_regclass(%s)',['curriculum.'+table])[0][0] is not None,
                invalidate_curriculum_cache=Mock(),log_curriculum_storage=Mock(),programme_config_key_column=lambda:'programme_id',
                refuse_if_programme_owns_content=Mock(side_effect=AssertionError('Force path only')),
                unhook_programme_reusables=Mock())
            self.assertEqual(removed['studio_week_points'],1)
            self.assertEqual(sql("SELECT module_catalogue_id FROM curriculum.modules"),[('M2',)])
            self.assertIn('W2',store.read_configurations(['W2']))

        def test_bidirectional_canonical_progress_and_hours_projection(self):
            from coach_api import weekly_learning as weekly
            from learner_api import certificates,weekly_certificate
            class ProgressRows:
                def filter(self,*a,**kw):return self
                def values(self,*fields):
                    return query('SELECT '+','.join(fields)+' FROM "Learner".learner_progress_entries WHERE learner_id=1')
            source=SimpleNamespace(pk=7,email='synthetic@example.test',
                _canonical_profile={'id':1,'_canonical_plan_only':True},_canonical_training_plan=[{'moduleId':'M1'}])
            context=SimpleNamespace(source=source,profile=SimpleNamespace(progress_entries=ProgressRows()))
            def calendar(modules,spine,*a,**kw):
                for module in modules:
                    spine[module['id']]['curriculumSlots']=[{'date':'2026-12-07','slotNumber':1,'sessionNumber':1,'weekId':'W1','weekTitle':'Session','type':'live-session'}]
            def views():
                with patch('learner_api.learning_plan.install_canonical_training_plan_module_ids'), \
                     patch('learner_api.training_plan_dashboard.attach_curriculum_slots',side_effect=calendar), \
                     patch('learner_api.attendance_lectures.read_native_occurrences',return_value=[]), \
                     patch.object(weekly,'read_weekly_live_evidence',return_value=([],[])), \
                     patch.object(reader.canonical_learning,'weekly_hour_records',side_effect=lambda owner:query('SELECT * FROM "Learner".learner_progress_entries WHERE learner_id=1')):
                    tab=weekly.read_weekly_learning(context,module_id='M1',physical_week_id='W1',module_navigation=True,home_projection=False)
                    studio=weekly.read_weekly_learning(context,module_id='M1',physical_week_id='W1',module_navigation=True,home_projection=True)
                self.assertEqual(tab,studio)
                selected=tab['selectedWeek']
                with patch.object(weekly_certificate,'read_dashboard_weekly',return_value=tab), \
                     patch.object(certificates,'_load_source',return_value=source), \
                     patch.object(certificates,'_learner_identity',return_value={'id':7}):
                    eligibility=certificates._module_eligibility('commercial',7,'week:M1:W1',{})
                return {'tab':selected,'studio':studio['selectedWeek'],'weeks':tab['weeks'],
                        'certificate':eligibility,
                        'achieved':selected['summary']['achievedKsbCount']}
            before=views();self.assertFalse(before['certificate']['eligible'])
            store.save_configuration('M1','W1',points,0,1);self.assertEqual(views(),before)
            sql('''INSERT INTO "Learner".learner_progress_entries(learner_id,component_ref,kind,passed,submitted_at,actual_seconds,ksb_code,session_ref)
                VALUES(1,'R1','component',NULL,now(),600,'K1','studio-session')''')
            result=views();self.assertEqual(result['tab'],result['studio']);self.assertEqual(result['tab']['activities'][0]['status'],'completed')
            sql('''INSERT INTO "Learner".learner_progress_entries(learner_id,component_ref,kind,quiz_ref,passed,submitted_at,actual_seconds,ksb_code,grade,session_ref)
                VALUES(1,'Q1','quiz','6151',true,now(),300,'S1',90,'tab-session')''')
            result=views();self.assertEqual(result['tab'],result['studio']);self.assertEqual(result['studio']['activities'][1]['status'],'completed')
            self.assertEqual(result['studio']['summary']['otjhHours'],0.25);self.assertEqual(result['achieved'],2)
            self.assertEqual(result['certificate']['trackableDone'],2)
            self.assertTrue(result['certificate']['eligible'])
            before=views();store.save_configuration('M1','W1',points,0,1);self.assertEqual(views(),before)
            self.assertEqual(sql('SELECT count(*),sum(actual_seconds),max(grade) FROM "Learner".learner_progress_entries'),[(2,900,90)])

    result=unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(Persistence))
    assert fingerprints()==baseline
    # Concurrent tests require committed fixture rows and separate DB connections.
    def concurrent(values):
        barrier=Barrier(2)
        def worker(value):
            barrier.wait(timeout=10)
            try:return store.save_configuration('M1','W1',value,0,1,db=connections['default'])
            except RevisionConflict:return 'conflict'
            finally:connections.close_all()
        with ThreadPoolExecutor(max_workers=2) as pool:return list(pool.map(worker,values))
    equal=concurrent([points,points]);assert equal==[1,1]
    assert sql('SELECT count(*) FROM curriculum.studio_week_points')==[(1,)]
    store.release_module_configuration('M1')
    other=[{'id':'P2','title':'Other title','componentIds':['R1']}]
    unequal=concurrent([points,other]);assert unequal.count(1)==1 and unequal.count('conflict')==1
    store.release_module_configuration('M1')
    with connection.schema_editor() as editor:migration.backwards(None,editor)
    assert sql("SELECT to_regclass('curriculum.studio_week_points')")==[(None,)]
    with connection.schema_editor() as editor:migration.forwards(None,editor)
    package=os.environ.get('STUDIO_SESSION24_PACKAGE')
    if package:
        directory=Path(package).resolve()
        assert directory==ROOT.joinpath('.local/studio-pmp-relationships').resolve()
        snapshot=json.loads((directory/'snapshot.json').read_text(encoding='utf8'))
        proposal=json.loads((directory/'proposal.json').read_text(encoding='utf8'))
        mid,wid=proposal['moduleId'],proposal['weekId']
        # The exact reviewed curriculum IDs/titles; learner records remain synthetic.
        sql('INSERT INTO curriculum.modules(module_catalogue_id,title,status) VALUES(%s,%s,%s)',[mid,snapshot['module'][0]['title'],'active'])
        sql('INSERT INTO curriculum.weeks(id,module_catalogue_id,title,status,display_order) VALUES(%s,%s,%s,%s,1)',[wid,mid,snapshot['week'][0]['title'],'active'])
        for component in snapshot['components']:
            sql('INSERT INTO curriculum.components(id,week_id,module_catalogue_id,type,title,status,display_order,expected_otjh) VALUES(%s,%s,%s,%s,%s,%s,%s,%s)',
                [component[k] for k in ['id','week_id','module_catalogue_id','type','title','status','display_order','expected_otjh']])
        for owner_id,plan_id,assigned in [(3,30,snapshot['components']),(4,40,[snapshot['components'][0],snapshot['components'][-1]])]:
            sql('INSERT INTO "Learner".learner_training_plan_modules VALUES(%s,%s,%s,1)',[plan_id,owner_id,mid])
            sql('INSERT INTO "Learner".learner_training_plan_weeks VALUES(%s,%s,%s,1)',[plan_id+1,plan_id,wid])
            for position,component in enumerate(assigned,1):
                sql('INSERT INTO "Learner".learner_training_plan_components VALUES(%s,%s,%s,%s)',[plan_id*100+position,plan_id+1,component['id'],position])
        sql('''CREATE SCHEMA login;CREATE SCHEMA enrolment;
          CREATE TABLE login."Login_accounts"(id bigint,"Subject_id" bigint,"Is_active" bool,"Role" text,"Subject_type" text);
          CREATE TABLE enrolment."Staff_users"(id bigint,"Access" text,"Access_extra" text);
          INSERT INTO login."Login_accounts" VALUES(99,99,true,'staff','staff');
          INSERT INTO enrolment."Staff_users" VALUES(99,'curriculum','');
          SET lms.studio_actor_id='99'; SET lms.studio_rehearsal='SESSION24_ISOLATED';''')
        before_seed=fingerprints()
        apply_sql=(directory/'session24-apply.sql').read_text(encoding='utf8')
        reversal_sql=(directory/'session24-reversal.sql').read_text(encoding='utf8')
        def body(script):return script[script.index('DO $studio$'):script.index('END $studio$;')+len('END $studio$;')]
        sql(apply_sql)  # The distributed review script must roll back by default.
        assert store.read_configurations([wid])=={}
        with transaction.atomic():sql(body(apply_sql))
        receipt=sql('SELECT * FROM curriculum.studio_week_points WHERE week_id=%s',[wid])
        assert store.read_configurations([wid])[wid]['points']==proposal['points']
        assert read(3)['weeks'][wid]['points']==proposal['points']
        assert read(4)['weeks'][wid]['points']==[]
        with transaction.atomic():sql(body(apply_sql))
        assert sql('SELECT * FROM curriculum.studio_week_points WHERE week_id=%s',[wid])==receipt
        assert fingerprints()==before_seed
        sql("SELECT set_config('lms.studio_applied_at',%s,false)",[receipt[0][5].isoformat()])
        sql(reversal_sql)
        assert sql('SELECT * FROM curriculum.studio_week_points WHERE week_id=%s',[wid])==receipt
        with transaction.atomic():sql(body(reversal_sql))
        assert store.read_configurations([wid])=={}
        assert fingerprints()==before_seed
        # Refuse drift, unauthorized actors, mismatched receipts and later edits.
        from django.db import DatabaseError
        with transaction.atomic():
            sql("UPDATE curriculum.components SET status='inactive' WHERE id=%s",[proposal['points'][0]['componentIds'][0]])
            try:
                with transaction.atomic():sql(body(apply_sql))
            except DatabaseError:pass
            else:raise AssertionError('Scope drift was accepted')
            transaction.set_rollback(True)
        sql("SET lms.studio_actor_id='100'")
        try:
            with transaction.atomic():sql(body(apply_sql))
        except DatabaseError:pass
        else:raise AssertionError('Unverified actor was accepted')
        sql("SET lms.studio_actor_id='99'")
        sql("SET lms.studio_rehearsal='UNAPPROVED'")
        try:
            with transaction.atomic():sql(body(apply_sql))
        except DatabaseError:pass
        else:raise AssertionError('Unapproved target was accepted')
        sql("SET lms.studio_rehearsal='SESSION24_ISOLATED'")
        with transaction.atomic():sql(body(apply_sql))
        try:
            with transaction.atomic():sql(body(reversal_sql))
        except DatabaseError:pass
        else:raise AssertionError('Old receipt was accepted')
        store.save_configuration(mid,wid,[],1,99)
        try:
            with transaction.atomic():sql(body(apply_sql))
        except DatabaseError:pass
        else:raise AssertionError('Later revision was overwritten')
        assert fingerprints()==before_seed
        print('SESSION24: exact 3/18 seed, default rollback, committed readback, idempotency, guarded reversal, drift/actor/receipt/revision refusals: PASS')
    print(json.dumps({'unitTests':result.testsRun,'passed':result.wasSuccessful(),'concurrentIdentical':equal,'concurrentDifferent':unequal,
                      'migrationForwardReverseForward':'PASS','protectedFingerprintsEqual':fingerprints()==(before_seed if package else baseline)}))
    connections.close_all()
    return result.wasSuccessful()


if __name__=='__main__':
    from scripts import test_source_activity_ksbs_postgres as isolated
    isolated.run=run
    raise SystemExit(isolated.main())
