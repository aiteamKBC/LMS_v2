"""Frozen-source and boundary contracts; never imports Django or settings."""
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
SNAPSHOT = json.loads((ROOT / 'tests/fixtures/legacy_snapshots/cohort_calendar_snapshot.json').read_text(encoding='utf-8'))


@lru_cache(None)
def tree(path):
    return _read_dependencies.source_tree(path)


def function(path, name):
    return deepcopy(next(n for n in tree(path).body if isinstance(n, ast.FunctionDef) and n.name == name))


class CohortCalendarContracts(unittest.TestCase):
    def test_original_read_and_rule_bodies_with_reviewed_capability_substitution(self):
        for name, entry in SNAPSHOT.items():
            source = entry['source'].replace('calendar_holidays.in_use()', 'calendar_in_use()').replace('calendar_holidays.rows()', 'calendar_rows()')
            old = ast.parse(source).body[0]
            owner = ROOT / 'domain/holiday_identity.py' if name == 'holiday_row_source' else ROOT.parent.parent.joinpath(*entry['module'].split('.')).with_suffix('.py')
            if name == 'serialize_holiday_row':
                owner = ROOT / 'application/module_calendar.py'
            new = function(owner, name)
            if name == 'serialize_holiday_row':
                # Batch 3B adds canonical identity without replacing public id.
                source = ast.unparse(old).replace("if row.get('country'):", "if row.get('country') or row.get('country_code'):").replace("item['country'] = row['country']", "item['country'] = row.get('country') or row['country_code']")
                source = source.replace('    if bank_holiday:', "    if row.get('calendar_holiday_id') or row.get('calendarHolidayId'):\n        item['calendarHolidayId'] = row.get('calendar_holiday_id') or row['calendarHolidayId']\n    if bank_holiday:")
                old = ast.parse(source).body[0]
            if name == 'cohort_holiday_details':
                # Only the approved Batch 2 ambiguity guard precedes the old
                # exclusion. Keep the frozen fixture and all other statements.
                pos = next(i for i, n in enumerate(old.body)
                           if isinstance(n, ast.Assign) and ast.unparse(n.targets[0]) == 'selected')
                old.body[pos:pos] = ast.parse(
                    "in_range_ids = {clean_str(item.get('id')) for item in in_range}\n"
                    "for identifier in excluded_set & in_range_ids:\n"
                    "    resolve_holiday_identity(identifier, holiday_rows)"
                ).body
            if name == 'holiday_row_source':
                old.body[0].value.value = old.body[0].value.value.replace(
                    'Which of the two tables a holiday row came from.',
                    'Public source classification, with normalized ownership authoritative.')
                old.body[2:2] = ast.parse(
                    "kind = row.get('source_kind')\n"
                    "if kind is not None:\n"
                    "    return {'local': HOLIDAY_SOURCE_AUTHORED, 'england_official': HOLIDAY_SOURCE_GOVUK, "
                    "'country_official': 'calendarific'}[kind]"
                ).body
            if name == 'serialize_cohort_authoring_detail':
                old_branch = next(n for n in old.body if isinstance(n, ast.If))
                new_branch = next(n for n in new.body if isinstance(n, ast.If))
                # Batch 3A: normalized inherited settings participate; an
                # unavailable projection remains a visible warning.
                expected_test = ast.parse("not calendar_error and (row.get('calendar_policy') or '_effective_calendar_policy' in row)", mode='eval').body
                self.assertEqual(ast.dump(new_branch.test), ast.dump(expected_test))
                old_branch.test = expected_test
                for statement in old.body:
                    if isinstance(statement, ast.Assign) and ast.unparse(statement.targets[0]) == 'calendar_error':
                        statement.value = ast.parse("row.get('_calendar_error') or ''", mode='eval').body
                self.assertEqual(ast.unparse(new_branch.body[0]), 'calendar_rows, calendar_error = read_policy_calendar(row, calendar_rows)')
                new_branch.body = deepcopy(old_branch.body)
            self.assertEqual([ast.dump(n) for n in new.body], [ast.dump(n) for n in old.body], name)

    def test_lazy_calendar_adapter_keeps_original_call_and_exception_mapping(self):
        name = 'serialize_cohort_authoring_detail'
        old = ast.parse(SNAPSHOT[name]['source']).body[0]
        branch = next(n for n in old.body if isinstance(n, ast.If))
        wrapper = function(ROOT.parent / 'views.py', name)
        adapter = wrapper.body[0]
        self.assertEqual(adapter.name, 'read_policy_calendar')
        self.assertEqual([ast.dump(n) for n in adapter.body[:3]], [ast.dump(n) for n in branch.body[:3]])
        old_try, new_try = branch.body[3], adapter.body[3]
        self.assertEqual(ast.dump(new_try.body[0].value.elts[0]), ast.dump(old_try.body[0].value))
        self.assertEqual(new_try.body[0].value.elts[1].value, '')
        self.assertEqual(ast.dump(new_try.handlers[0].type), ast.dump(old_try.handlers[0].type))
        self.assertEqual([ast.dump(n) for n in new_try.handlers[0].body[0].value.elts],
                         [ast.dump(n.value) for n in old_try.handlers[0].body])

    def test_signatures_scope_decorator_and_named_bindings_preserved(self):
        for name, entry in SNAPSHOT.items():
            old = ast.parse(entry['source']).body[0]
            wrapper = function(ROOT.parent / 'views.py', name)
            self.assertEqual(ast.dump(wrapper.args), ast.dump(old.args))
            self.assertEqual([ast.unparse(d) for d in wrapper.decorator_list], entry['decorators'])
            call = wrapper.body[-1].value
            self.assertEqual([ast.unparse(a) for a in call.args], [a.arg for a in old.args.args])
            self.assertEqual({k.arg: ast.unparse(k.value) for k in call.keywords}, entry['bindings'])

    def test_all_three_owners_import_without_framework_views_or_provider_edges(self):
        sys.path.insert(0, str(ROOT.parent.parent))
        for module in {entry['module'] for entry in SNAPSHOT.values()}:
            path = ROOT.parent.parent.joinpath(*module.split('.')).with_suffix('.py')
            imports = [ast.unparse(n) for n in ast.walk(tree(path)) if isinstance(n, (ast.Import, ast.ImportFrom))]
            expected = []
            if module.endswith('.application.cohort_calendar'):
                expected = ['from curriculum_api.catalogue.domain.holiday_identity import resolve_holiday_identity',
                            'from .module_calendar import serialize_holiday_row']
            elif module.endswith('.domain.holiday_selection'):
                expected = ['from curriculum_api.catalogue.domain.holiday_identity import AmbiguousHolidayIdentity, england_calendar_rows, holiday_row_source, resolve_holiday_identity']
            self.assertEqual(imports, expected)
            importlib.import_module(module)
        for forbidden in ('django', 'requests', 'curriculum_api.views', 'curriculum_api.country_calendars'):
            self.assertNotIn(forbidden, sys.modules)


if __name__ == '__main__':
    unittest.main()
