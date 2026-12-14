"""SELECT-only Dev compatibility. No migrations, fixtures or data changes."""
import json
import unittest
from contextlib import ExitStack
from django.db import connections
from curriculum_api.catalogue.api.web_week_points import read_configurations
from .studio_points import learner_points
from .web_week_points import project_points


class SharedPointsExistingSchemaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        for alias in ('default', 'enrolment'):
            with connections[alias].cursor() as c:
                c.execute("SELECT current_database(),current_setting('neon.branch_id',true),current_setting('transaction_read_only')")
                if c.fetchone() != ('neondb','br-raspy-sky-abvs8lq9','on'):
                    raise RuntimeError('Only attested read-only Dev permitted')

    def test_existing_store_preserves_json_and_empty_points(self):
        with connections['default'].cursor() as c:
            c.execute('SELECT week_id,module_id,points_json,revision FROM curriculum.web_week_points ORDER BY week_id')
            rows=c.fetchall()
        self.assertTrue(rows)
        actual=read_configurations([r[0] for r in rows])
        self.assertEqual(actual,{w:{'moduleId':m,'points':json.loads(p),'revision':r} for w,m,p,r in rows})
        # Explicit empty Points remain stored and are not filtered by the projector.
        sample={'W':{'moduleId':'M','points':[{'id':'EMPTY','title':'Empty','componentIds':[]}]}}
        self.assertEqual(project_points([('A','W','M')],sample)['weeks']['W']['points'],sample['W']['points'])

    def test_studio_reads_without_proposed_table_or_migration(self):
        with connections['default'].cursor() as c:
            c.execute("SELECT to_regclass('curriculum.studio_week_points')")
            self.assertIsNone(c.fetchone()[0])
            c.execute("SELECT count(*) FROM public.django_migrations WHERE app='curriculum_api' AND name LIKE '0104%'")
            self.assertEqual(c.fetchone()[0],0)
            c.execute('''SELECT l.enrolment_id,l.learner_type FROM "Learner".learners l
                WHERE l.enrolment_id IS NOT NULL AND l.learner_type IN ('commercial','apprenticeship')
                AND EXISTS (SELECT 1 FROM "Learner".learner_training_plan_modules pm WHERE pm.learner_id=l.id)
                ORDER BY l.id LIMIT 3''')
            owners=c.fetchall()
        self.assertTrue(owners)
        statements=[]
        def select_only(execute,sql,params,many,context):
            if sql.lstrip().split(None,1)[0].upper() not in ('SELECT','WITH'):
                raise AssertionError('Non-read SQL forbidden')
            if 'studio_week_points' in sql:
                raise AssertionError('Proposed table dependency')
            statements.append(sql)
            return execute(sql,params,many,context)
        with ExitStack() as stack:
            for alias in ('default','enrolment'):
                stack.enter_context(connections[alias].execute_wrapper(select_only))
            for owner,kind in owners:
                self.assertIn('weeks',learner_points(kind,owner))
        self.assertTrue(statements)
