"""Selected quiz ownership and SQL parity on a fresh loopback-only fixture DB."""
import ast
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def run(config):
    from scripts.test_quiz_read_projection_postgres import run as projection_parity
    if not projection_parity(config):
        return False
    import psycopg
    source_path = Path(__file__).resolve().parents[1] / 'learner_api/learner_detail.py'
    nodes = [node for node in ast.parse(source_path.read_text(encoding='utf8')).body
             if isinstance(node, ast.FunctionDef) and node.name in
             {'_activity_plan_assignments', '_activity_plan_module', '_plan_owned_placements'}]

    class NotAssigned(Exception):
        pass

    with psycopg.connect(**config, autocommit=True) as db:
        @contextmanager
        def cursor():
            with db.cursor() as current:
                yield current
        scope = {'connections': {'enrolment': SimpleNamespace(cursor=cursor)},
                 '_s': lambda value: '' if value is None else str(value).strip(),
                 'ActivityComponentNotFound': NotAssigned}
        exec(compile(ast.Module(body=nodes, type_ignores=[]), str(source_path), 'exec'), scope)
        db.execute('''CREATE SCHEMA "Learner";
            CREATE TABLE "Learner".learner_training_plan_modules
              (id integer,learner_id integer,curriculum_module_id text,position integer);
            CREATE TABLE "Learner".learner_training_plan_weeks
              (id integer,plan_module_id integer,curriculum_week_id text,position integer);
            CREATE TABLE "Learner".learner_training_plan_components
              (id integer,plan_week_id integer,curriculum_component_id text,position integer);
            INSERT INTO "Learner".learner_training_plan_modules VALUES (1,11,'M1',1),(2,22,'M2',1),(3,11,'M3',2);
            INSERT INTO "Learner".learner_training_plan_weeks VALUES (1,1,'W-SAVED',1),(2,2,'W2',1);
            INSERT INTO "Learner".learner_training_plan_components VALUES (1,1,'C0',1),(2,1,'C1',2),(3,2,'FOREIGN',1);
        ''')
        source = SimpleNamespace(pk=101)
        profile = SimpleNamespace(pk=11,enrolment_id=101)
        owner = scope['_activity_plan_assignments']

        class ScopedOwnership(unittest.TestCase):
            def test_assigned_identity_and_historical_placement_match_full_plan(self):
                modules, selected = owner(source, profile, 'C0')
                self.assertIs(scope['_activity_plan_module'](modules, 'C0'), selected)
                placements, _weeks = scope['_plan_owned_placements'](modules)
                self.assertEqual(placements['C0'], ('M1','W-SAVED'))
                self.assertEqual(list(placements), ['C0','C1'])
                self.assertEqual([m['moduleId'] for m in modules], ['M1','M3'])
                # The selected mode intersects exact ownership before its SQL.
                requested = [cid for cid in placements if cid == 'C0']
                actual = db.execute('SELECT id FROM curriculum.components WHERE id=ANY(%s)', [requested]).fetchall()
                self.assertEqual(actual, [('C0',)])

            def test_foreign_unassigned_and_missing_components_fail_closed(self):
                for component in ('FOREIGN', 'MISSING'):
                    with self.subTest(component=component), self.assertRaises(NotAssigned):
                        owner(source, profile, component)

            def test_cross_learner_profile_is_rejected_before_assignment(self):
                with self.assertRaises(NotAssigned):
                    owner(source, SimpleNamespace(pk=22,enrolment_id=202), 'C0')

            def test_duplicate_ownership_is_rejected(self):
                db.execute('INSERT INTO "Learner".learner_training_plan_weeks VALUES (3,3,\'W3\',1)')
                db.execute('INSERT INTO "Learner".learner_training_plan_components VALUES (4,3,\'C1\',1)')
                with self.assertRaises(NotAssigned):
                    owner(source, profile, 'C1')

        return unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(ScopedOwnership)).wasSuccessful()


if __name__ == '__main__':
    from scripts import test_source_activity_ksbs_postgres as isolated
    isolated.run = run
    raise SystemExit(isolated.main())
