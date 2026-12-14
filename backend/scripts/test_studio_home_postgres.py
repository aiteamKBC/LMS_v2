"""Execute Studio's changed ownership SQL on a fresh loopback PostgreSQL only.

The calculation/HTTP contract suites remain separate; this suite deliberately
executes the production component and assignment SQL, including PostgreSQL
NULL, JSON and duplicate semantics, without invoking any shared database.
"""
import ast
from collections import defaultdict
import os
from pathlib import Path
import sys
import textwrap
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def run(config):
    port = int(config['port'])
    local = f'postgresql://postgres@127.0.0.1:{port}/postgres'
    os.environ.update(DJANGO_SETTINGS_MODULE='config.settings', DJANGO_USE_SQLITE='false',
        DB_POOL='false', DATABASE_URL=local, DATABASEURL=local, Database_url=local,
        ENROLMENT_DATABASE_URL=local, NEW_ENDPOINT_URL='', ASSISTANT_CONVERSATIONS_DATABASE_URL='',
        TICKETING_DATABASE_URL='', AUDIT_DATABASE_URL='', AUDIT_CLONE_DATABASE_URL='',
        KBC_ATTENDANCE_DATABASE_URL='', RUN_APP_ON_TEST_BRANCH='false', USE_SECURITY_TEST_BRANCH='false',
        CURRICULUM_WARM='0', CACHE_URL='', REDIS_URL='', NEON_BRANCH_ID='')
    os.environ['LASR-ADUTIOD-CLNE'] = ''
    import django
    from django.conf import settings
    settings.CACHES = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}}
    django.setup()
    from django.db import connections
    from learner_api.learning_plan import install_canonical_training_plan_modules
    from learner_api.training_plan_dashboard import rows
    from learner_api.learner_detail import _RESOURCE_URL_KEYS
    from curriculum_api.week_visibility import visible_child_sql

    settings.USE_TZ = False
    settings.TIME_ZONE = '+00:00'
    assert set(settings.DATABASES) == {'default', 'enrolment'}
    for entry in settings.DATABASES.values():
        assert entry['HOST'] == '127.0.0.1' and int(entry['PORT']) == port
        assert entry['NAME'] == 'postgres' and entry['USER'] == 'postgres'
    with connections['enrolment'].cursor() as cur:
        cur.execute("SELECT host(inet_server_addr()),inet_server_port(),current_setting('neon.branch_id',true)")
        host, actual_port, branch = cur.fetchone()
        assert host == '127.0.0.1' and actual_port == port and not branch
        cur.execute('''CREATE SCHEMA "Learner"; CREATE SCHEMA curriculum;
            CREATE TABLE curriculum.modules(module_catalogue_id text PRIMARY KEY,title text);
            CREATE TABLE curriculum.weeks(id text PRIMARY KEY,title text);
            CREATE TABLE curriculum.components(id text PRIMARY KEY,week_id text,module_catalogue_id text,
                type text,settings_json jsonb,live_sessions_link text,status text,display_order integer);
            CREATE TABLE curriculum.quiz_component_links(component_id text,quiz_id bigint);
            CREATE TABLE curriculum.quizzes(id bigint PRIMARY KEY);
            CREATE TABLE "Learner".learner_training_plan_modules(
                id bigint PRIMARY KEY,learner_id bigint,position integer,curriculum_module_id text);
            CREATE TABLE "Learner".learner_training_plan_weeks(
                id bigint PRIMARY KEY,plan_module_id bigint,position integer,curriculum_week_id text);
            CREATE TABLE "Learner".learner_training_plan_components(
                id bigint PRIMARY KEY,plan_week_id bigint,position integer,curriculum_component_id text);
            INSERT INTO curriculum.modules VALUES ('M1','Same title'),('M2','Same title'),('M3',' '),('FOREIGN','Foreign');
            INSERT INTO curriculum.weeks VALUES ('W1','Week'),('W2','Week'),('W9','Week'),('W3','Hidden'),('FW','Foreign');
            INSERT INTO "Learner".learner_training_plan_modules VALUES
                (10,407,1,'M1'),(20,407,2,'M2'),(30,407,3,'M3'),(40,285,1,'FOREIGN');
            INSERT INTO "Learner".learner_training_plan_weeks VALUES
                (11,10,1,'W1'),(12,10,2,'W2'),(21,20,1,'W9'),(31,30,1,'W3'),(41,40,1,'FW');
            INSERT INTO curriculum.quizzes VALUES (42);
        ''')
        fixture = [
            ('READ','reading',None,None,None,11),
            ('MOVED','reading','{}',None,'active',11),
            ('EMPTYVIDEO','video','{}',None,'active',11),
            ('NULLVIDEO','video','null',None,None,11),
            ('SONG','video','{"videoUrl":"https://example.test/song","source_content_type":"song"}',None,'active',11),
            ('PODCAST','podcast','{"source_content_type":"podcast"}',None,'active',11),
            ('CHAPTER','reading','{"source_content_type":"chapter_reading"}',None,'active',11),
            ('INACTIVE','reading','{}',None,'inactive',11),
            ('QUIZ1','video','{"linkedQuizId":"42"}',None,'active',11),
            ('QUIZ2','video','{"linkedQuizId":"42"}',None,'active',12),
            ('DANGLINGQUIZ','video','{"linkedQuizId":"99"}',None,'active',11),
            ('DUP','reading','{}',None,'active',11),
            ('OTHER','reading','{}',None,'active',21),
            ('BLANKMODULE','reading','{}',None,'active',31),
            ('FOREIGNCOMP','reading','{}',None,'active',41),
        ]
        for position, (cid,kind,metadata,live,status,plan_week) in enumerate(fixture,1):
            cur.execute('INSERT INTO curriculum.components VALUES (%s,%s,%s,%s,%s::jsonb,%s,%s,%s)',
                [cid,'PHYSICAL_OTHER_WEEK','PHYSICAL_OTHER_MODULE',kind,metadata,live,status,position])
            cur.execute('INSERT INTO "Learner".learner_training_plan_components VALUES (%s,%s,%s,%s)',
                [position,plan_week,position,cid])
        cur.execute('INSERT INTO "Learner".learner_training_plan_components VALUES (100,21,100,\'DUP\')')

    # Compile the exact production SQL-building statements, rather than a
    # hand-maintained equivalent query that could miss a future rule change.
    path = Path(__file__).resolve().parents[1] / 'coach_api/weekly_learning.py'
    code = path.read_text(encoding='utf8')
    start = code.index('        content_presence = ')
    end = code.index('        evidence_ids, credit_ids = ',start)
    fragment = compile(ast.parse(textwrap.dedent(code[start:end])), str(path), 'exec')

    def component_population(scoped):
        with connections['enrolment'].cursor() as cur:
            namespace = dict(cur=cur, rows=rows, _RESOURCE_URL_KEYS=_RESOURCE_URL_KEYS,
                visible_child_sql=visible_child_sql, canonical_only=True, include_weeks=True,
                content_ids={'M1','M2','M3'}, owner={'id':407}, scoped_home=scoped, defaultdict=defaultdict)
            exec(fragment, namespace)
            if not scoped:
                return namespace['components'], {}
            statement = namespace['component_sql'].replace('ORDER BY owned.week_id',
                'AND owned.module_id = %s ORDER BY owned.week_id')
            cur.execute(statement, [*namespace['component_params'],'M1'])
            return [row for row in rows(cur) if row['has_content'] or row['is_quiz']], namespace['activity_counts']

    class StudioHomeSQL(unittest.TestCase):
        def test_scoped_rows_equal_legacy_selected_module_and_global_counts(self):
            baseline, _ = component_population(False)
            actual, counts = component_population(True)
            self.assertEqual(actual,[row for row in baseline if row['module_catalogue_id']=='M1'])
            expected = defaultdict(int)
            for row in baseline:
                expected[(row['module_catalogue_id'],row['week_id'])] += 1
            self.assertEqual(counts, expected)
            self.assertEqual([row['id'] for row in actual], ['READ','MOVED','SONG','PODCAST','CHAPTER','QUIZ1','QUIZ2'])

        def test_global_ambiguity_survives_scoping_and_physical_copy_does_not_move_assignment(self):
            actual, _ = component_population(True)
            self.assertNotIn('DUP',[row['id'] for row in actual])
            self.assertEqual(next(row['week_id'] for row in actual if row['id']=='MOVED'),'W1')
            self.assertEqual([row['quiz_id'] for row in actual if row['is_quiz']],[42,42])

        def test_selected_assignment_tree_is_exact_legacy_subset(self):
            profile = SimpleNamespace(pk=407,enrolment_id=285)
            full = install_canonical_training_plan_modules(SimpleNamespace(pk=285),profile)
            scoped = install_canonical_training_plan_modules(SimpleNamespace(pk=285),profile,module_id='M1')
            self.assertEqual(scoped,[row for row in full if row['moduleId']=='M1'])
            self.assertEqual(install_canonical_training_plan_modules(SimpleNamespace(pk=285),profile,module_id='FOREIGN'),[])

        def test_identity_collision_is_rejected_before_scoped_read(self):
            with self.assertRaisesRegex(ValueError,'does not own'):
                install_canonical_training_plan_modules(SimpleNamespace(pk=285),
                    SimpleNamespace(pk=285,enrolment_id=207),module_id='M1')

        def test_scoping_cannot_replace_attached_full_membership(self):
            source = SimpleNamespace(pk=285,_canonical_training_plan=[{'moduleId':'M2'}])
            with self.assertRaisesRegex(ValueError,'fresh projection'):
                install_canonical_training_plan_modules(source,SimpleNamespace(pk=407,enrolment_id=285),module_id='M1')
            self.assertEqual(source._canonical_training_plan,[{'moduleId':'M2'}])

    return unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(StudioHomeSQL)).wasSuccessful()


if __name__ == '__main__':
    from scripts import test_source_activity_ksbs_postgres as isolated
    isolated.run = run
    raise SystemExit(isolated.main())
