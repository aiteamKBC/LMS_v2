"""Exercise the directory wrapper without Django startup or database access."""
import ast
from contextlib import contextmanager
import importlib.util
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import patch

BACKEND = Path(__file__).resolve().parents[3]


class DirectoryReadReuseTests(unittest.TestCase):
    def test_reuses_facts_per_learner_and_cleans_up_after_success_and_failure(self):
        spec = importlib.util.spec_from_file_location('weekly_cache_under_test', BACKEND / 'learner_api/weekly_read_cache.py')
        cache = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cache)
        reads, active = [], set()

        @cache.reuse_weekly_read
        def fact(profile):
            reads.append(profile)
            return {'value': len(reads)}

        @contextmanager
        def scope(name):
            active.add(name)
            try:
                yield
            finally:
                active.remove(name)

        def implementation(source, profile, *args, **kwargs):
            self.assertEqual(active, {'repository', 'schedule'})
            first = fact(profile)
            first['value'] = -1
            second = fact(profile)
            self.assertNotEqual(second['value'], -1)
            if profile == 'fail':
                raise ValueError('test failure')
            return second

        modules = {}
        for name, attrs in {
            'learner_api': {'canonical_learning': SimpleNamespace(require_profile=None)},
            'learner_api.my_learning': {'load_context': None, 'assemble_cards': None},
            'learner_api.weekly_read_cache': {'weekly_read_scope': cache.weekly_read_scope},
            'learner_api.subject_dates': {'schedule_read_scope': lambda: scope('schedule')},
            'old_otjh.repository': {'request_read_scope': lambda: scope('repository')},
            'curriculum_api.directory.application.progress': {'learner_progress': implementation},
        }.items():
            modules[name] = ModuleType(name)
            modules[name].__dict__.update(attrs)
        tree = ast.parse((BACKEND / 'curriculum_api/learner_directory_details.py').read_text(encoding='utf-8'))
        function = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == 'learner_progress')
        namespace = {'activity_summary': None, 'ServiceError': ValueError}
        exec(compile(ast.Module(body=[function], type_ignores=[]), '<directory wrapper>', 'exec'), namespace)
        with patch.dict(sys.modules, modules):
            run = namespace['learner_progress']
            self.assertEqual(run(None, '1', set(), '2026-12-05'), {'value': 1})
            self.assertEqual(run(None, '1', set(), '2026-12-05'), {'value': 2})
            with self.assertRaises(ValueError):
                run(None, 'fail', set(), '2026-12-05')
            self.assertFalse(active)
            self.assertIsNone(cache._reads.get())
        self.assertEqual(reads, ['1', '1', 'fail'])


if __name__ == '__main__':
    unittest.main()
