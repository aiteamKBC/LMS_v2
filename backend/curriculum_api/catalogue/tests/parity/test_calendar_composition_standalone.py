"""Exact moved-source contracts and synthetic calendar reads; no Django startup."""
import ast
import copy
from datetime import date, datetime, timedelta, timezone
import hashlib
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace
import sys
import unittest
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT.parent))
from curriculum_api.catalogue.tests.parity import calendar_composition_oracle as oracle

MANIFEST = oracle.SNAPSHOT['manifest']


from curriculum_api.catalogue.tests.parity.test_holiday_boundary_standalone import reviewed_lines

# Batch 2 GB scope, and approved Batch 3A normalized configuration only.
APPROVED_CALENDAR_EDITS = {'cohort_selected_holidays_by_id': [(3,
                                     [],
                                     ["        if cohort.get('_calendar_error'):",
                                      "            return ([], cohort['_calendar_error'])"]),
                                    (11,
                                     ['    return query(cohorts, holiday_rows, '
                                      'read_overview_calendar=read_overview_calendar)'],
                                     ['    return query(prepare_calendar_rows(cohorts, modules=False), '
                                      'holiday_rows, read_overview_calendar=read_overview_calendar)'])],
 'cohort_selected_holidays_by_cohort': [(7,
                                         ['    return query(cohort_ids, '
                                          'authoring_rows_by_id=authoring_rows_by_id, '
                                          'COHORT_AUTHORING_DETAILS_TABLE=COHORT_AUTHORING_DETAILS_TABLE, '
                                          'COHORT_ROWS_ORDER=COHORT_ROWS_ORDER, logger=logger, '
                                          'get_holiday_rows=get_holiday_rows, '
                                          'read_cohort_calendar=read_cohort_calendar)'],
                                         ['    return query(cohort_ids, authoring_rows_by_id=lambda *a, **k: '
                                          'prepare_calendar_rows(authoring_rows_by_id(*a, **k), '
                                          'modules=False), '
                                          'COHORT_AUTHORING_DETAILS_TABLE=COHORT_AUTHORING_DETAILS_TABLE, '
                                          'COHORT_ROWS_ORDER=COHORT_ROWS_ORDER, logger=logger, '
                                          'get_holiday_rows=get_holiday_rows, '
                                          'read_cohort_calendar=read_cohort_calendar)'])],
 'serialize_cohort_authoring_detail': [(11,
                                        ['    return query(row, holiday_rows, '
                                         'get_holiday_rows_safe=get_holiday_rows_safe, '
                                         'read_policy_calendar=read_policy_calendar, '
                                         'programme_deleted_row=programme_deleted_row)'],
                                        ['    return query(prepare_calendar_rows([row], modules=False)[0], '
                                         'holiday_rows, get_holiday_rows_safe=get_holiday_rows_safe, '
                                         'read_policy_calendar=read_policy_calendar, '
                                         'programme_deleted_row=programme_deleted_row)'])],
 'cohort_authoring_detail_rows': [(0, [], ['@curriculum_read_scope()'])],
 'policy_holidays': [(4,
                      ['        rows = legacy_rows'],
                      ['        rows = england_calendar_rows(legacy_rows)'])],
 'module_policy': [(0, [], ['@curriculum_read_scope()']),
                   (1,
                    [],
                    ['    if any((key in (module or {}) for key in FIELDS)):',
                     '        prepared = prepare_calendar_rows([module])[0]',
                     "        if prepared.get('_calendar_error'):",
                     "            raise CalendarUnavailable(prepared['_calendar_error'])",
                     "        return prepared['_effective_calendar_policy']"]),
                   (6,
                    ['        return read_policy(fetch_cohort_row(cohort_id) or {})', '    return None'],
                    ['        parent = fetch_cohort_row(cohort_id)',
                     '        if parent is None:',
                     "            raise CalendarUnavailable('The parent delivery calendar is unavailable.')",
                     '        policy = read_policy(parent)',
                     '        if policy is not None:',
                     '            return policy',
                     '    return {**effective_configuration({}, None, calendar_countries()), '
                     "'excludedHolidayIds': [], 'manualHolidays': []}"])],
 'module_holidays': [(4,
                      ['    own = read_policy(module)'],
                      ['    own = read_policy(module) if not any((key in module for key in FIELDS)) or '
                       'has_explicit_configuration(module) else None'])],
 'policy_write': [(0, [], ['@curriculum_read_scope()']),
                  (1,
                   ['    policy = merge_policy(payload, stored)',
                    "    if policy is not None and (not has_column(table, 'calendar_policy')):",
                    "        raise ValueError('Apply curriculum migration 0090 before saving delivery "
                    "calendars.')"],
                   ["    if payload.get('sessionHolidays') or payload.get('session_holidays'):",
                    "        raise ValueError('Saving private calendar closures is unavailable until their "
                    "storage is approved.')"]),
                  (6,
                   ["    if policy is not None and policy['country'] != 'GB' and "
                    "policy['observePublicHolidays']:",
                    '        stored = stored or {}'],
                   ['    stored = stored or {}',
                    "    value = payload.get('calendarPolicy') if 'calendarPolicy' in payload else "
                    "payload.get('calendar_policy')",
                    '    for row in (payload, stored):',
                    "        previous = row.get('calendarPolicy') if 'calendarPolicy' in row else "
                    "row.get('calendar_policy')",
                    '        if isinstance(previous, str):',
                    '            import json',
                    '            previous = json.loads(previous) if previous else None',
                    "        closures = row.get('sessionHolidays', row.get('session_holidays'))",
                    '        if isinstance(closures, str):',
                    '            import json',
                    '            closures = json.loads(closures) if closures else []',
                    "        if closures or (isinstance(previous, dict) and previous.get('manualHolidays')):",
                    "            raise ValueError('Saving private calendar closures is unavailable until "
                    "their storage is approved.')",
                    '    reference = calendar_countries()',
                    '    effective = None',
                    '    if isinstance(value, dict) and any((key in stored for key in FIELDS)):',
                    '        try:',
                    '            effective = read_policy(stored, reference=reference) if table == '
                    'COHORT_AUTHORING_DETAILS_TABLE else module_policy(stored)',
                    '        except ValueError:',
                    '            effective = None',
                    '    update = policy_column_update(value, stored, reference, effective=effective)',
                    '    if any((not has_column(table, field) for field in FIELDS)):',
                    "        raise ValueError('Normalized delivery calendar storage is unavailable.')",
                    '    proposed = {**stored_configuration(stored), **stored, **update}',
                    '    if table == COHORT_AUTHORING_DETAILS_TABLE:',
                    '        policy = read_policy(proposed, reference=reference)',
                    '    else:',
                    '        policy = module_policy(proposed)',
                    "    if policy['country'] != 'GB' and policy['observePublicHolidays']:"]),
                  (13,
                   ["    return {'calendar_policy': json_db_value(policy) if policy is not None else None}"],
                   ['    return update'])]}


def replace_exact(tree, before, after):
    """Reverse one reviewed AST node, retaining the original full-file guard."""
    expected = ast.parse(before).body[0]
    replacement = ast.parse(after).body[0] if after else None
    if isinstance(expected, ast.Expr):
        expected = expected.value
        replacement = replacement.value if replacement else None
    hits = []
    class Replace(ast.NodeTransformer):
        def generic_visit(self, node):
            if ast.dump(node) == ast.dump(expected):
                hits.append(node)
                return copy.deepcopy(replacement)
            return super().generic_visit(node)
    result = Replace().visit(tree)
    assert len(hits) == 1, ('Unreviewed source delta', before, len(hits))
    return result


def historical_input(raw, relative):
    if relative in {'catalogue/domain/read_contracts.py', 'catalogue/infrastructure/session_plan_composition.py'}:
        from .canonical_dev_contracts import restore_tree
        return restore_tree(raw, 'curriculum_api/' + relative)
    # 3D.1 adds only the reviewed batch-calendar read before tutor projection
    # and its public export. Reverse those exact nodes, never the frozen source.
    if relative == 'delivery_calendar.py':
        # 3D.3 adds the reviewed fresh material export; algorithms remain frozen.
        raw = replace_exact(raw, 'from .catalogue.infrastructure.module_calendar import hydrate_module_calendars, calendar_review_material', None)
    elif relative == 'catalogue/infrastructure/tutor_availability_composition.py':
        raw = replace_exact(raw, 'from curriculum_api.delivery_calendar import hydrate_module_calendars', None)
        raw = replace_exact(raw, 'module_rows = hydrate_module_calendars(surviving_authoring_module_rows(module_rows))', None)
    if relative == 'country_calendars.py':
        # Later Dev exposes recorded failures and catches unavailable reference
        # data. Reverse these exact adapter changes before the immutable 3C.5
        # line-indexed delta; keep its hash and historical fingerprints intact.
        raw = replace_exact(raw,
            'from .catalogue.domain.calendar_policy import CalendarReferenceUnavailable', None)
        raw = replace_exact(raw,
            'from .catalogue.infrastructure.country_calendar_sync import RecordedSyncFailure, record_failure, synchronize',
            'from .catalogue.infrastructure.country_calendar_sync import record_failure, synchronize')
        handler = next(n for n in ast.walk(raw) if isinstance(n, ast.ExceptHandler)
                       and ast.unparse(n.type) == '(CalendarUnavailable, CalendarReferenceUnavailable)')
        handler.type = ast.Name(id='CalendarUnavailable', ctx=ast.Load())
        # Explicit 3C.5 orchestration change only. Reverse these frozen literal
        # hunks, then keep the complete pre-3C fingerprints below unchanged.
        approved = ROOT / 'catalogue/tests/fixtures/country_sync_3c5_reviewed_edits.json'
        assert hashlib.sha256(approved.read_bytes()).hexdigest() == '9a788cd7dc00e63fbad93ebccc5ab6958812b1a8311cad19f7b8d29f9cb0e63a'
        raw = ast.parse(reviewed_lines(ast.unparse(raw), json.loads(approved.read_text())['hunks'], reverse=True))
        # Batch 3C exact reviewed source delta. The reconstructed pre-3C file
        # matches the task-start SHA256, including existing Batch 3A changes.
        # Reverse only these literal hunks; retain every historical fingerprint.
        delta = ROOT / 'catalogue/tests/fixtures/country_sync_3c_reviewed_edits.json'
        assert hashlib.sha256(delta.read_bytes()).hexdigest() == '4369728754747b77bfb519d72be8148721ee731fa25bc59c7ad210a6a01b5458'
        raw = ast.parse(reviewed_lines(ast.unparse(raw), json.loads(delta.read_text())['hunks'], reverse=True))
        # Batch 3A changes reference validation only; all provider/sync/storage
        # statements are still compared with the immutable historical source.
        for before, after in (
            ('from .catalogue.infrastructure.calendar_country_reads import calendar_countries',
             'from .calendar_policy import COUNTRIES'),
            ('reference = calendar_countries()', None),
            ("country == 'GB' or country not in reference or not reference[country]['is_supported'] or not 2000 <= year <= 2100",
             "country == 'GB' or country not in {item[0] for item in COUNTRIES} or not 2000 <= year <= 2100"),
        ):
            raw = replace_exact(raw, before, after)
    return raw


def tree(relative):
    from curriculum_api.catalogue.tests.parity.cache_composition_oracle import restore_tree
    raw = ast.parse((ROOT / relative).read_text(encoding='utf-8-sig'))
    return restore_tree(historical_input(raw, relative), relative)


def original(relative):
    return oracle.restore_tree(tree(relative), relative)


class OwnerImports(ast.NodeTransformer):
    def __init__(self, package='curriculum_api'):
        self.package = package

    def visit_ImportFrom(self, node):
        if node.level:
            node.module = importlib.util.resolve_name('.' * node.level + (node.module or ''), self.package)
            node.level = 0
        names = {a.name for a in node.names}
        if node.module == 'curriculum_api.country_calendars' and names == {'CalendarUnavailable'}:
            node.module = 'curriculum_api.catalogue.infrastructure.country_calendar_reads'
        if node.module == 'curriculum_api.delivery_calendar':
            node.module = 'curriculum_api.catalogue.infrastructure.' + (
                'calendar_display' if names == {'display_cohort_holidays'} else 'delivery_calendar_runtime')
        if node.module == 'curriculum_api.delivery_dashboard':
            node.module = 'curriculum_api.catalogue.api.delivery_dashboard'
        return node


class DirectCapabilities(OwnerImports):
    def visit_ImportFrom(self, node):
        if node.level == 1 and node.module is None and [a.name for a in node.names] == ['views']:
            return None
        return super().visit_ImportFrom(node)

    def visit_Assign(self, node):
        if ast.dump(node) == ast.dump(ast.parse('v = _views()').body[0]):
            return None
        return self.generic_visit(node)

    def visit_Attribute(self, node):
        if isinstance(node.value, ast.Name) and node.value.id in ('v', 'views') or (
            isinstance(node.value, ast.Call) and isinstance(node.value.func, ast.Name)
            and node.value.func.id == '_views'):
            return ast.copy_location(ast.Name(id=node.attr, ctx=node.ctx), node)
        return self.generic_visit(node)


def country_scope(prior):
    """Compile the actual old/new definitions, injecting only their read ports."""
    now = datetime(2026, 11, 23, tzinfo=timezone.utc)
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return now
    parse_date = lambda value: date.fromisoformat(value) if isinstance(value, str) else value
    parse_json = lambda value, default: json.loads(value) if isinstance(value, str) else value or default
    ports = dict(parse_date=parse_date, parse_json_value=parse_json,
                 table_exists=Mock(return_value=True), table_name=lambda name: name,
                 fetch_all=Mock(return_value=[]))
    env = dict(datetime=Clock, timedelta=timedelta, timezone=timezone,
               REFRESH_DAYS=25, EXPIRY_DAYS=30, TABLE='country_holiday_calendars', **ports)
    env['_views'] = lambda: SimpleNamespace(**ports)
    source = original('country_calendars.py') if prior else tree('catalogue/infrastructure/country_calendar_reads.py')
    wanted = {'CalendarUnavailable', 'saved_calendars', '_stamp', 'cache_status', 'holidays_for_period'}
    nodes = [n for n in source.body if getattr(n, 'name', None) in wanted]
    exec(compile(ast.Module(body=nodes, type_ignores=[]), '<actual-country-read-definitions>', 'exec'), env)
    return env, ports, now


class CalendarCompositionContracts(unittest.TestCase):
    def test_frozen_evidence_and_exact_remaining_source(self):
        self.assertEqual(hashlib.sha256(oracle.SNAPSHOT_PATH.read_bytes()).hexdigest(),
                         '5798dac770cf3f7de53ca58ea39ef66a5b217faf41a3c6b0119a6f86edb14a48')
        for relative, record in oracle.SNAPSHOT['source_changes'].items():
            current = tree(relative).body
            reconstructed = original(relative).body
            if relative == 'delivery_calendar.py':
                # 3D.2 adds the approved cross-context read boundary. Every
                # historical export remains byte-for-byte AST equivalent.
                additions = current[len(record['after']):]
                self.assertEqual([node.names[0].name for node in additions[:2]],
                                 ['CalendarUnavailable', 'module_stored_session_count'])
                self.assertTrue(all(isinstance(node, ast.ImportFrom) for node in additions[:2]))
                self.assertEqual([node.name for node in additions[2:]], [
                    'read_module_calendar_context', 'module_session_plan_for_count',
                    'module_session_plan_for_weeks', 'project_module_session_plan_to_weeks',
                    'calendar_read_generation'])
                self.assertEqual([ast.dump(node) for node in reconstructed[len(record['order']):]],
                                 [ast.dump(node) for node in additions])
                reconstructed = reconstructed[:len(record['order'])]
                current = current[:len(record['after'])]
            self.assertEqual([hashlib.sha256(ast.dump(n).encode()).hexdigest() for n in current], record['after'], relative)
            self.assertEqual([hashlib.sha256(ast.dump(n).encode()).hexdigest() for n in reconstructed], record['order'], relative)

    def test_all_77_bodies_signatures_and_decorators_are_preserved(self):
        old = {n.name: n for n in original('views.py').body if isinstance(n, ast.FunctionDef)}
        self.assertEqual(len(MANIFEST['functions']), 77)
        for name, owner in MANIFEST['functions'].items():
            actual = next(n for n in tree(owner.replace('.', '/') + '.py').body if getattr(n, 'name', None) == name)
            expected = OwnerImports().visit(copy.deepcopy(old[name]))
            if name in APPROVED_CALENDAR_EDITS:
                expected = ast.parse(reviewed_lines(ast.unparse(expected), APPROVED_CALENDAR_EDITS[name])).body[0]
            if name == 'policy_holidays':
                # Approved Main manual-closure exclusion also applies when
                # no explicit policy exists; canonical module calendar remains.
                expected = replace_exact(expected, 'return list(legacy_rows or [])',
                                         'return apply_holiday_choices(None, legacy_rows)')
            if name == 'cohort_authoring_payload':
                # Approved 3A rejects unsupported private closure persistence
                # and reads normalized calendar fields; all other code is exact.
                expected.body[:0] = ast.parse('''
if (cohort or {}).get('sessionHolidays') or (cohort or {}).get('session_holidays'):
    raise ValueError('Saving private calendar closures is unavailable until their storage is approved.')
''').body
                expected = replace_exact(expected, '''
def read_policy(*args, **kwargs):
    from curriculum_api.calendar_policy import read_policy as capability
    return capability(*args, **kwargs)
''', '''
def read_policy(row):
    from curriculum_api.calendar_policy import read_policy as capability
    from curriculum_api.catalogue.domain.calendar_policy import stored_configuration
    return capability({**stored_configuration(row), **row})
''')
                # Approved selection-safety injection: reads used by a writer
                # acquire the owner lock; standalone preparation keeps its port.
                expected.args.kwonlyargs.append(ast.arg(arg='fetch_cohort'))
                expected.args.kw_defaults.append(ast.Constant(value=None))
                keyword = next(k for k in expected.body[-1].value.keywords if k.arg == 'fetch_cohort_row')
                self.assertEqual(ast.unparse(keyword.value), 'fetch_cohort_row')
                keyword.value = ast.parse('fetch_cohort if fetch_cohort is not None else fetch_cohort_row', mode='eval').body
            elif name == 'persist_cohort_authoring_detail':
                expected.body[1:1] = ast.parse('''
def persist_calendar_columns(*args, **kwargs):
    nullable = set(kwargs.get('allow_null_columns') or ())
    kwargs['allow_null_columns'] = nullable | {'calendar_country_code', 'observe_public_holidays'}
    return authoring_upsert(*args, **kwargs)
''').body
                keyword = next(k for k in expected.body[-1].value.keywords if k.arg == 'authoring_upsert')
                self.assertEqual(ast.unparse(keyword.value), 'authoring_upsert')
                keyword.value = ast.Name(id='persist_calendar_columns', ctx=ast.Load())
                saved_call = expected.body.pop().value
                keyword = next(k for k in saved_call.keywords if k.arg == 'cohort_authoring_payload')
                self.assertEqual(ast.unparse(keyword.value), 'cohort_authoring_payload')
                keyword.value = ast.Name(id='prepare_locked', ctx=ast.Load())
                expected.body.extend(ast.parse('''
def read_locked_owner(ident):
    if ident and connection.vendor == 'postgresql':
        with connection.cursor() as cursor:
            cursor.execute(
                f'select cohort_id from {authoring_table_name(COHORT_AUTHORING_DETAILS_TABLE)} '
                'where cohort_id = %s for update', [ident],
            )
            cursor.fetchall()
    return fetch_cohort_row(ident)

def prepare_locked(*args, **kwargs):
    return cohort_authoring_payload(*args, **kwargs, fetch_cohort=read_locked_owner)

with transaction.atomic(using=connection.alias):
    saved = implementation()
    if saved is None:
        transaction.set_rollback(True, using=connection.alias)
    return saved
''').body)
                expected.body[-1].body[0].value = saved_call
            elif name in ('get_authoring_structure_payload', 'get_authoring_structure_payloads'):
                # Approved injection at the API composition boundary, not an
                # Application -> database dependency.
                keywords = expected.body[-1].value.keywords
                if name == 'get_authoring_structure_payload':
                    position = next(i for i, k in enumerate(keywords) if k.arg == 'source_rows')
                else:
                    self.assertEqual(ast.unparse(expected.body[-1].value.args[-1]), 'child_rows')
                    position = -1
                keywords.insert(position + 1, ast.keyword(arg='prepare_calendar_rows',
                    value=ast.Name(id='prepare_calendar_rows', ctx=ast.Load())))
            elif name == 'teams_non_delivery_reason':
                # Accepted dev merge 945451457, before 3A: the cohort holiday
                # capability was added without changing the historical body.
                expected.body[-1].value.keywords.append(ast.keyword(
                    arg='module_cohort_selected_holidays',
                    value=ast.Name(id='module_cohort_selected_holidays', ctx=ast.Load())))
            # Batch 3B changes only the calendar input at these composition
            # boundaries. Reverse each exact reviewed delta before comparing
            # every remaining statement with the immutable prior source.
            if name == 'delivery_slots_by_catalogue':
                actual = replace_exact(actual, """
if modules_by_catalogue is not None:
    modules_by_catalogue = {row['module_catalogue_id']: row for row in hydrate_module_calendars(modules_by_catalogue.values())}
""", None)
                actual = replace_exact(actual, """
def read_modules(ids):
    return hydrate_module_calendars(session_reads.module_rows(ids, authoring_fetch_all=authoring_fetch_all, modules_table=AUTHORING_MODULES_TABLE))
""", None)
                actual = replace_exact(actual, 'read_modules',
                    'partial(session_reads.module_rows, authoring_fetch_all=authoring_fetch_all, modules_table=AUTHORING_MODULES_TABLE)')
            elif name == 'build_sessions_from_authoring_modules':
                actual = replace_exact(actual, 'hydrate_module_calendars(authoring_module_rows)', 'authoring_module_rows')
            elif name in ('curriculum_sessions_from_rows', 'authored_calendar_snapshot'):
                actual = replace_exact(actual, 'hydrate_module_calendars(authoring_modules)', 'authoring_modules')
            elif name == 'teams_non_delivery_reason':
                actual = replace_exact(actual, """
def load_module_policy():
    from curriculum_api.catalogue.infrastructure.delivery_calendar_runtime import module_policy, module_holidays
    selected = {}
    def policy(module):
        selected.update(module)
        return module_policy(module)
    def holidays(_policy, _start, _end, inherited):
        return module_holidays(selected, inherited)
    return policy, holidays
""", """
def load_module_policy():
    from curriculum_api.catalogue.infrastructure.delivery_calendar_runtime import module_policy, policy_holidays
    return module_policy, policy_holidays
""")
            elif name == 'teams_calendar_sync_verdicts':
                for index, port in enumerate(('notice_timezones', 'notice_occurrences_by_module')):
                    expected.args.kwonlyargs.append(ast.arg(arg=port))
                    expected.args.kw_defaults.append(ast.Constant(value=None))
                    expected.body[-1].value.keywords.insert(index, ast.keyword(arg=port, value=ast.Name(id=port, ctx=ast.Load())))
                actual = replace_exact(actual, """
def read_calendar_inputs(table, *args, **kwargs):
    rows = authoring_fetch_all(table, *args, **kwargs)
    if table == AUTHORING_MODULES_TABLE:
        from curriculum_api.catalogue.infrastructure.module_calendar import hydrate_module_calendars
        rows = hydrate_module_calendars(rows)
    return rows
""", None)
                actual = replace_exact(actual, 'read_calendar_inputs', 'authoring_fetch_all')
            self.assertEqual(ast.dump(expected), ast.dump(actual), name)
        for actual in tree('views.py').body:
            if isinstance(actual, ast.FunctionDef):
                self.assertEqual(ast.dump(OwnerImports().visit(copy.deepcopy(old[actual.name]))),
                                 ast.dump(OwnerImports().visit(copy.deepcopy(actual))), actual.name)
        old_values = {t.id: n for n in original('views.py').body if isinstance(n, ast.Assign)
                      for t in n.targets if isinstance(t, ast.Name)}
        for name, owner in MANIFEST['constants'].items():
            actual = next(n for n in tree(owner.replace('.', '/') + '.py').body if isinstance(n, ast.Assign)
                          and any(isinstance(t, ast.Name) and t.id == name for t in n.targets))
            self.assertEqual(ast.dump(old_values[name]), ast.dump(actual), name)

    def test_calendar_and_dashboard_algorithms_keep_exact_bodies(self):
        for relative, groups in oracle.SNAPSHOT['calendar'].items():
            old = {n.name: n for n in original(relative).body if isinstance(n, (ast.FunctionDef, ast.ClassDef))}
            for owner, names in groups.items():
                actual = {n.name: n for n in tree(owner.replace('.', '/') + '.py').body if isinstance(n, (ast.FunctionDef, ast.ClassDef))}
                for name in names:
                    expected = DirectCapabilities().visit(copy.deepcopy(old[name]))
                    if name in APPROVED_CALENDAR_EDITS:
                        expected = ast.parse(reviewed_lines(ast.unparse(expected), APPROVED_CALENDAR_EDITS[name])).body[0]
                    if name == 'policy_holidays':
                        expected = replace_exact(expected, 'return list(legacy_rows or [])',
                                                 'return apply_holiday_choices(None, legacy_rows)')
                    if owner.endswith('country_calendar_reads') and name == 'holidays_for_period':
                        # Approved 3B batching injects the stored-row reader;
                        # date/year/expiry logic and the default reader stay exact.
                        expected.args.kwonlyargs.append(ast.arg(arg='read_calendars'))
                        expected.args.kw_defaults.append(ast.Constant(value=None))
                        expected = replace_exact(expected, 'saved_calendars()',
                            '(read_calendars or saved_calendars)()')
                    if name == 'module_policy':
                        expected.body[:0] = ast.parse("""
if (module or {}).get('holidayCalendar') is not None:
    return module['holidayCalendar']['effectivePolicy']
""").body
                    if name == 'module_holidays':
                        expected.body[:0] = ast.parse("""
if module.get('source_type') != 'free_course' and (module.get('module_catalogue_id') or module.get('catalogueId') or module.get('holidayCalendar')):
    from curriculum_api.catalogue.infrastructure.module_calendar import effective_module_calendar
    calendar = effective_module_calendar(module)
    return apply_holiday_choices(calendar['effectivePolicy'], calendar['effectiveHolidays'])
""").body
                        expected = replace_exact(expected, 'return list(inherited or [])', 'return apply_holiday_choices(None, inherited)')
                        expected = replace_exact(expected, 'return list(inherited)', 'return apply_holiday_choices(policy, inherited)')
                    if name == 'date_non_delivery_reason':
                        expected = ast.parse(ast.unparse(expected).replace(
                            "rows = policy_holidays(policy, module.get('start_date') or day, module.get('end_date') or day, get_holiday_rows_safe())",
                            'rows = module_holidays(module, None)')).body[0]
                    if owner == 'catalogue.api.delivery_dashboard' and name == 'read_inputs':
                        expected.body[-1].value.keywords.append(ast.keyword(
                            arg='prefetch_authoring_reads', value=ast.Name(id='prefetch_authoring_reads', ctx=ast.Load())))
                    current = OwnerImports('curriculum_api.' + owner.rsplit('.', 1)[0]).visit(copy.deepcopy(actual[name]))
                    self.assertEqual(ast.dump(expected), ast.dump(current), (owner, name))
                old_values = {t.id: n for n in original(relative).body if isinstance(n, ast.Assign)
                              for t in n.targets if isinstance(t, ast.Name)}
                for node in tree(owner.replace('.', '/') + '.py').body:
                    if isinstance(node, ast.Assign):
                        for target in node.targets:
                            if isinstance(target, ast.Name) and target.id in old_values:
                                self.assertEqual(ast.dump(old_values[target.id]), ast.dump(node), target.id)

    def test_provider_sync_and_http_authorization_bodies_remain_unchanged(self):
        for relative, names in [('country_calendars.py', ('_views', 'fetch_holidays', 'ensure_calendar', 'sync_saved', 'record_sync_failure')),
                                ('delivery_dashboard.py', ('overview', 'sessions'))]:
            old = {n.name: n for n in original(relative).body if isinstance(n, ast.FunctionDef)}
            current = {n.name: n for n in tree(relative).body if isinstance(n, ast.FunctionDef)}
            for name in names:
                self.assertEqual(ast.dump(old[name]), ast.dump(current[name]), name)

    def test_no_reverse_or_forbidden_layer_dependencies(self):
        for owner in MANIFEST['modules']:
            # Architecture rules inspect actual imports, not reconstructed ones.
            raw = ast.parse((ROOT / (owner.replace('.', '/') + '.py')).read_text(encoding='utf-8-sig'))
            for node in ast.walk(raw):
                if isinstance(node, ast.ImportFrom):
                    if node.level:
                        node.module = importlib.util.resolve_name('.' * node.level + (node.module or ''),
                            'curriculum_api.' + owner.rsplit('.', 1)[0])
                    self.assertNotEqual(node.module, 'curriculum_api.views', owner)
                    self.assertFalse(node.level == 1 and node.module is None and any(a.name == 'views' for a in node.names), owner)
                    if '.infrastructure.' in owner:
                        self.assertNotIn('.api.', node.module or '', owner)
                    if '.domain.' in owner:
                        self.assertFalse(any(x in (node.module or '') for x in ('django', '.infrastructure.', '.api.', 'settings')), owner)
                    if owner.endswith('country_calendar_reads'):
                        self.assertNotIn(node.module, ('requests', 'curriculum_api.country_calendars'))
                elif isinstance(node, ast.Import):
                    for alias in node.names:
                        self.assertNotEqual(alias.name, 'curriculum_api.views', owner)
                        if '.domain.' in owner:
                            self.assertFalse(any(x in alias.name for x in
                                ('django', 'psycopg', 'requests', 'redis', '.infrastructure.', '.api.')), owner)

    def test_approved_guard_mapping_rejects_unknown_dependency(self):
        from curriculum_api.catalogue.tests.parity.cache_composition_oracle import restore_tree
        for relative in ('catalogue/domain/read_contracts.py', 'catalogue/infrastructure/session_plan_composition.py', 'country_calendars.py'):
            raw = ast.parse((ROOT / relative).read_text(encoding='utf-8'))
            raw.body.append(ast.parse('import unapproved_dependency').body[0])
            with self.assertRaisesRegex(AssertionError, 'Unreviewed source change'):
                restored = restore_tree(historical_input(raw, relative), relative)
                if relative == 'country_calendars.py':
                    # This file's full-file guard belongs to the calendar
                    # snapshot, not the earlier cache extraction snapshot.
                    assert [hashlib.sha256(ast.dump(n).encode()).hexdigest() for n in restored.body] == oracle.SNAPSHOT['source_changes'][relative]['after'], 'Unreviewed source change'

    def test_refresh_expiry_and_missing_timestamp_parity(self):
        results = []
        for prior in (True, False):
            env, _, now = country_scope(prior)
            result = []
            for age in (0, 24, 25, 29, 30, None):
                stamp = now - timedelta(days=age) if age is not None else None
                row = dict(country='US', year=2026, fetched_at=stamp, holidays='[]', last_error='')
                actual = env['cache_status'](row)
                self.assertEqual((actual['due'], actual['expired']), (age is None or age >= 25, age is None or age >= 30))
                result.append(actual)
            results.append(result)
        self.assertEqual(*results)

    def test_multi_year_country_selection_and_duplicate_rows_parity(self):
        results = []
        for prior in (True, False):
            env, ports, now = country_scope(prior)
            rows = [dict(country=country, year=year, fetched_at=now, holidays=[{'date': value}])
                    for country, year, value in [('US', 2026, 'old'), ('GB', 2026, 'foreign'), ('US', 2026, 'new'), ('US', 2027, 'next')]]
            ports['fetch_all'].return_value = rows
            result = env['holidays_for_period']('US', '2026-12-01', '2027-02-01')
            self.assertEqual(result, [{'date': 'new'}, {'date': 'next'}])
            ports['fetch_all'].assert_called_once_with('select * from country_holiday_calendars order by country, year')
            results.append(result)
        self.assertEqual(*results)

    def test_missing_and_expired_calendar_never_fabricates_holidays(self):
        for prior in (True, False):
            for expired in (False, True):
                env, ports, now = country_scope(prior)
                ports['fetch_all'].return_value = [dict(country='US', year=2026, fetched_at=now - timedelta(days=30), holidays=[])] if expired else []
                with self.assertRaisesRegex(env['CalendarUnavailable'], 'Sync US public holidays for 2026'):
                    env['holidays_for_period']('US', '2026-10-01')

    def test_missing_dates_do_not_read_storage(self):
        for prior in (True, False):
            env, ports, _ = country_scope(prior)
            with self.assertRaisesRegex(env['CalendarUnavailable'], 'Set delivery dates'):
                env['holidays_for_period']('US', None)
            ports['fetch_all'].assert_not_called()

    def test_missing_table_preserves_empty_storage_result(self):
        for prior in (True, False):
            env, ports, _ = country_scope(prior)
            ports['table_exists'].return_value = False
            self.assertEqual(env['saved_calendars'](), [])
            ports['fetch_all'].assert_not_called()


if __name__ == '__main__':
    unittest.main()
