"""Old module names resolve to the real module even when threads import them at once."""
import importlib
import shutil
import sys
import tempfile
import threading
from pathlib import Path
from unittest import mock

from django.test import SimpleTestCase

from coach_api import _moved_modules as coach_moved
from curriculum_api import _moved_modules as curriculum_moved

SLOW_TARGET = '''import time
time.sleep(0.3)
VALUE = "{name}"
from . import sibling
'''


class MovedAliasConcurrencyTests(SimpleTestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        sys.path.insert(0, str(self.root))
        self.addCleanup(sys.path.remove, str(self.root))

    def make_target(self, package):
        folder = self.root / package
        folder.mkdir()
        (folder / '__init__.py').write_text('')
        (folder / 'sibling.py').write_text('')
        (folder / 'slow.py').write_text(SLOW_TARGET.format(name=package))
        return f'{package}.slow'

    def forget(self, *names):
        for name in names:
            for key in [k for k in sys.modules if k == name or k.startswith(name + '.')]:
                sys.modules.pop(key, None)

    def import_concurrently(self, package, moved, probe):
        target_package = f'alias_race_{package}'
        target = self.make_target(target_package)
        alias = f'{package}.{probe}'
        self.addCleanup(self.forget, alias, target_package)
        results, errors = [], []

        def worker():
            try:
                # The `from <alias> import ...` statement path: the one that
                # handed out the empty placeholder (importlib.import_module
                # re-reads sys.modules after waiting and never saw it).
                module = __import__(alias, fromlist=['VALUE'])
                results.append((module, module.VALUE))
            except Exception as error:  # noqa: BLE001 - the failure is the assertion
                errors.append(repr(error))

        with mock.patch.dict(moved.MOVED, {probe: target}):
            threads = [threading.Thread(target=worker) for _ in range(4)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
            real = sys.modules[target]
            self.assertEqual(errors, [])
            self.assertEqual(len(results), 4)
            for module, value in results:
                self.assertIs(module, real)
                self.assertEqual(value, target_package)
            self.assertIs(sys.modules[alias], real)
            # The real module keeps its own identity for relative imports and reload.
            self.assertEqual(real.__spec__.name, target)
            self.assertEqual(real.__name__, target)
            self.assertEqual(real.__package__, target_package)

    def test_coach_alias_is_thread_safe(self):
        self.import_concurrently('coach_api', coach_moved, 'zz_alias_race_probe')

    def test_curriculum_alias_is_thread_safe(self):
        self.import_concurrently('curriculum_api', curriculum_moved, 'zz_alias_race_probe')

    def test_alias_of_an_already_imported_module_is_the_same_object(self):
        target_package = 'alias_race_warm'
        target = self.make_target(target_package)
        alias = 'coach_api.zz_alias_warm_probe'
        self.addCleanup(self.forget, alias, target_package)
        real = importlib.import_module(target)
        with mock.patch.dict(coach_moved.MOVED, {'zz_alias_warm_probe': target}):
            self.assertIs(importlib.import_module(alias), real)
        self.assertEqual(real.__spec__.name, target)
