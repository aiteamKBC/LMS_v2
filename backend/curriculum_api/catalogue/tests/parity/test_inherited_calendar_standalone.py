"""Source fidelity and dependency checks without importing the application."""
import ast
from copy import deepcopy
from functools import lru_cache
import importlib
import json
from pathlib import Path
import sys
import unittest

import importlib.util as _read_dependencies_util
_read_dependencies_spec = _read_dependencies_util.spec_from_file_location('read_dependencies_oracle', Path(__file__).with_name('read_dependencies_oracle.py'))
_read_dependencies = _read_dependencies_util.module_from_spec(_read_dependencies_spec)
_read_dependencies_spec.loader.exec_module(_read_dependencies)

ROOT = Path(__file__).resolve().parents[2]
SNAPSHOT = json.loads((ROOT / 'tests/fixtures/legacy_snapshots/inherited_calendar_snapshot.json').read_text(encoding='utf-8'))


@lru_cache(None)
def tree(path):
    return _read_dependencies.source_tree(path)


def function(path, name):
    return deepcopy(next(n for n in tree(path).body if isinstance(n, ast.FunctionDef) and n.name == name))


def policy_branch(node):
    loop = next(n for n in node.body if isinstance(n, ast.For))
    return next(n for n in loop.body if isinstance(n, ast.If) and
                (isinstance(n.test, ast.BoolOp) or isinstance(n.test, ast.Call)))


MODULE_CACHE_BRANCH = "if module_id:\n    import json\n    fields = ('cohort_id', 'start_date', 'end_date', 'startDate', 'endDate',\n              'calendarPolicy', 'calendar_policy', 'calendar_country_code',\n              'observe_public_holidays', 'weekend_days_mode', 'weekend_days',\n              'holidayCalendar', 'holidayDecisions', 'holidayDecisionScope',\n              'resetHolidayDecisions', 'previewContext', 'calendarGeneration')\n    key = ('module', module_id, json.dumps({key: schedule[key] for key in fields if key in schedule}, sort_keys=True, default=str))\n    if cache is None:\n        return module_cohort_selected_holidays(schedule)\n    if key not in cache:\n        cache[key] = module_cohort_selected_holidays(schedule)\n    return cache[key]\n"


class InheritedCalendarContracts(unittest.TestCase):
    def test_original_bodies_except_the_two_explicit_lazy_read_adapters(self):
        for name, entry in SNAPSHOT.items():
            old = ast.parse(entry['source']).body[0]
            new = function(ROOT / 'application/inherited_calendar.py', name)
            if name == 'module_schedule_holidays':
                # Explicit Batch 3B delta, not a replacement frozen snapshot.
                before = ast.unparse(old).replace('isinstance(explicit, list) and explicit', 'isinstance(explicit, list)')
                before = before.replace('    if not cohort_id:', "    module_id = clean_str((schedule or {}).get('module_catalogue_id'))\n    if not cohort_id and not module_id:")
                branch = ast.parse(MODULE_CACHE_BRANCH).body[0]
                pos = next(i for i, n in enumerate(new.body) if isinstance(n, ast.If) and ast.unparse(n.test) == 'module_id')
                self.assertEqual(ast.dump(new.body[pos]), ast.dump(branch))
                new.body.pop(pos)
                old = ast.parse(before).body[0]
                # The docstring describes the now Module-aware cache.
                new.body[0] = deepcopy(old.body[0])
            if name == 'scheduling_holidays_from':
                branch = next(n for n in old.body if isinstance(n, ast.If) and ast.unparse(n.test) == 'excluded_set')
                # Assert the exact approved guard; compare the remaining source
                # unchanged, including the date bound and exclusion expression.
                branch.body[:0] = ast.parse(
                    "eligible_ids = {clean_str(item.get('id')) for item in serialized}\n"
                    "for identifier in excluded_set & eligible_ids:\n"
                    "    resolve_holiday_identity(identifier, holiday_rows)"
                ).body
            if name in ('cohort_selected_holidays_by_id', 'cohort_selected_holidays_by_cohort'):
                before, after = policy_branch(old), policy_branch(new)
                # Approved 3A normalized rows also require policy resolution.
                before.test = ast.BoolOp(op=ast.Or(), values=[*(before.test.values if isinstance(before.test, ast.BoolOp) else [before.test]), ast.parse("'calendar_country_code' in cohort", mode='eval').body])
                self.assertEqual(ast.dump(before.test), ast.dump(after.test))
                expected = ('calendar_rows, calendar_error = read_overview_calendar(cohort, holiday_rows)\n'
                            'if calendar_error is not None:\n    cohort["calendarError"] = calendar_error'
                            if name.endswith('_id') else
                            'calendar_rows = read_cohort_calendar(cohort, holiday_rows)')
                self.assertEqual([ast.dump(n) for n in after.body], [ast.dump(n) for n in ast.parse(expected).body])
                after.body = deepcopy(before.body)
            self.assertEqual([ast.dump(n) for n in new.body], [ast.dump(n) for n in old.body], name)

    def test_lazy_adapters_preserve_arguments_imports_and_exception_contract(self):
        for name in ('cohort_selected_holidays_by_id', 'cohort_selected_holidays_by_cohort'):
            old = policy_branch(ast.parse(SNAPSHOT[name]['source']).body[0])
            adapter = function(ROOT.parent / 'views.py', name).body[0]
            count = 3 if name.endswith('_id') else 2
            self.assertEqual([ast.dump(n) for n in adapter.body[:count]], [ast.dump(n) for n in old.body[:count]])
            if count == 3:
                before, after = old.body[3], adapter.body[3]
                self.assertEqual(ast.dump(before.body[0].value), ast.dump(after.body[0].value.elts[0]))
                self.assertIsNone(after.body[0].value.elts[1].value)
                self.assertEqual(ast.dump(before.handlers[0].type), ast.dump(after.handlers[0].type))
                self.assertEqual([ast.dump(n.value) for n in reversed(before.handlers[0].body)],
                                 [ast.dump(n) for n in after.handlers[0].body[0].value.elts])
            else:
                self.assertEqual(ast.dump(old.body[2].value), ast.dump(adapter.body[2].value))

    def test_public_signatures_and_narrow_bindings_preserved(self):
        for name, entry in SNAPSHOT.items():
            old = ast.parse(entry['source']).body[0]
            wrapper = function(ROOT.parent / 'views.py', name)
            self.assertEqual(ast.dump(old.args), ast.dump(wrapper.args))
            self.assertEqual([ast.unparse(n) for n in wrapper.decorator_list], entry['decorators'])
            call = wrapper.body[-1].value
            self.assertEqual([ast.unparse(n) for n in call.args], [n.arg for n in old.args.args])
            self.assertEqual({k.arg: ast.unparse(k.value) for k in call.keywords}, entry['bindings'])

    def test_owner_has_no_framework_legacy_or_provider_imports(self):
        self.assertEqual([ast.unparse(n) for n in ast.walk(tree(ROOT / 'application/inherited_calendar.py'))
                          if isinstance(n, (ast.Import, ast.ImportFrom))], [
            'from curriculum_api.catalogue.domain.holiday_identity import resolve_holiday_identity', 'import json'
        ])
        sys.path.insert(0, str(ROOT.parent.parent))
        importlib.import_module('curriculum_api.catalogue.application.inherited_calendar')
        for forbidden in ('django', 'requests', 'curriculum_api.views', 'curriculum_api.country_calendars'):
            self.assertNotIn(forbidden, sys.modules)


if __name__ == '__main__':
    unittest.main()
