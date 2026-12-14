"""Real transition-table triggers, synthetic owners, isolated PostgreSQL only."""
import importlib
import json
from types import SimpleNamespace

from .test_chart_cache_postgres import ChartInputCacheTests


fix = importlib.import_module('learner_api.migrations.0046_component_chart_owner_lookup')


class ComponentChartOwnerTests(ChartInputCacheTests):
    def setUp(self):
        super().setUp()
        self.editor = SimpleNamespace(connection=SimpleNamespace(vendor='postgresql', cursor=self.db.cursor))
        with self.db.transaction():
            fix.install(None, self.editor)

    def revisions(self):
        return dict(self.db.execute('SELECT learner_id,revision FROM "Coach".chart_input_revision').fetchall())

    def test_component_change_invalidates_both_reference_paths_and_attendance(self):
        self.db.execute('''INSERT INTO "Learner".learner_progress_entries
            (id,learner_id,component_ref,curriculum_component_ref)
            VALUES (10,1,'20',NULL),(11,2,NULL,'20'),(12,1,'20','20')''')
        self.db.execute('''INSERT INTO curriculum.live_session_learner_attendance
            (id,learner_profile_id,module_catalogue_id) VALUES (1,3,'M1'),(2,4,'OTHER')''')
        self.db.execute("INSERT INTO curriculum.components(id,module_catalogue_id,value) VALUES (20,'M1','old')")
        before = self.revisions()
        self.db.execute("UPDATE curriculum.components SET value='new' WHERE id=20")
        after = self.revisions()
        for owner in (1,2,3):
            self.assertEqual(after[owner], before[owner]+1)
        self.assertEqual(after[4], before[4])
        self.db.execute('UPDATE curriculum.components SET value=value WHERE id=20')
        self.assertEqual(self.revisions(), after)
        with self.db.transaction(force_rollback=True):
            self.db.execute("UPDATE curriculum.components SET value='rolled back' WHERE id=20")
        self.assertEqual(self.revisions(), after)
        self.db.execute("UPDATE curriculum.components SET module_catalogue_id='OTHER' WHERE id=20")
        moved = self.revisions()
        for owner in (1,2,3,4):
            self.assertEqual(moved[owner], after[owner]+1)
        self.db.execute('DELETE FROM curriculum.components WHERE id=20')
        deleted = self.revisions()
        for owner in (1,2,4):
            self.assertEqual(deleted[owner], moved[owner]+1)
        self.assertEqual(deleted[3], moved[3])

    def test_selective_component_lookup_uses_indexes_on_large_ledger(self):
        self.db.execute('''INSERT INTO "Learner".learner_progress_entries
            (id,learner_id,component_ref,curriculum_component_ref)
            SELECT n,1,n::text,(n+200000)::text FROM generate_series(1,100000) n''')
        self.db.execute('ANALYZE "Learner".learner_progress_entries')
        prefix = "WITH changed AS (SELECT jsonb_build_object('id',n::text,'module_catalogue_id','M1') AS row FROM generate_series(50,66) n) "
        query = prefix + fix.OWNERS
        def explain(sql):
            result = self.db.execute('EXPLAIN (ANALYZE, FORMAT JSON) '+sql).fetchone()[0]
            return (json.loads(result) if isinstance(result, str) else result)[0]
        plan = explain(query)
        def nodes(node):
            yield node
            for child in node.get('Plans', []):
                yield from nodes(child)
        scans = [n for n in nodes(plan['Plan']) if n.get('Relation Name') == 'learner_progress_entries']
        self.assertEqual(len(scans), 2)
        self.assertTrue(all('Index' in n['Node Type'] for n in scans), plan)
        self.assertEqual(self.db.execute(query).fetchall(), [(1,)])
        with self.db.transaction(force_rollback=True):
            fix.uninstall(None, self.editor)
            baseline = explain(prefix + fix.chart.SPECS[fix.COMPONENT_EVENT][2])
            self.assertEqual(self.db.execute(prefix + fix.chart.SPECS[fix.COMPONENT_EVENT][2]).fetchall(), [(1,)])
        print('Component owner lookup: 100000 progress rows / 17 components; baseline_ms=',
              baseline['Execution Time'], 'fixed_ms=', plan['Execution Time'])

    def test_reverse_restores_owner_contract(self):
        with self.db.transaction():
            fix.uninstall(None, self.editor)
        self.test_component_change_invalidates_both_reference_paths_and_attendance()
