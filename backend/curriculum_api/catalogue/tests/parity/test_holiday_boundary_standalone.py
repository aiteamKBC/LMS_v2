"""Stdlib-only checks of actual holiday ownership and immutable pre-batch source."""
import ast
import copy
import hashlib
import importlib.util
from pathlib import Path
import unittest

import importlib.util as _read_dependencies_util
_read_dependencies_spec = _read_dependencies_util.spec_from_file_location('read_dependencies_oracle', Path(__file__).with_name('read_dependencies_oracle.py'))
_read_dependencies = _read_dependencies_util.module_from_spec(_read_dependencies_spec)
_read_dependencies_spec.loader.exec_module(_read_dependencies)

spec = importlib.util.spec_from_file_location('holiday_oracle', Path(__file__).with_name('holiday_boundary_oracle.py'))
oracle = importlib.util.module_from_spec(spec)
spec.loader.exec_module(oracle)
ROOT, SNAPSHOT = oracle.ROOT, oracle.SNAPSHOT


def reviewed_lines(source, edits, *, reverse=False):
    """Apply fixed reviewed hunks; never learn expectations from current code.

    Offsets refer to the immutable historical definition. Both removed and
    inserted text is literal evidence, and the caller compares the entire AST.
    Unknown changes outside a hunk therefore still fail the original assertion.
    """
    lines = source.splitlines()
    if reverse:
        offset = 0
        adjusted = []
        for start, before, after in edits:
            adjusted.append((start + offset, after, before))
            offset += len(after) - len(before)
        edits = adjusted
    for start, before, after in reversed(edits):
        assert lines[start:start + len(before)] == before, ('Unreviewed delta', start)
        lines[start:start + len(before)] = after
    return '\n'.join(lines)


# Approved Batch 1 decision storage and Batch 2 SC-02/03/04 only.
APPROVED_HOLIDAY_EDITS = {'views.py:curriculum_holiday_detail': [(3,
                                         ['    rows = [item for item in '
                                          'get_holiday_rows(include_archived=True) if '
                                          "clean_str(item.get('id')) == identifier]",
                                          '    if not rows:'],
                                         ['    try:',
                                          '        found = resolve_holiday_identity(identifier, '
                                          'get_holiday_rows(include_archived=True))',
                                          '        if calendar_holidays.in_use():',
                                          '            calendar_holidays.holiday_row(identifier)',
                                          '    except AmbiguousHolidayIdentity as exc:',
                                          '        return json_error(str(exc), status=409)',
                                          '    if not found:']),
                                        (6,
                                         ['    return JsonResponse(serialize_holiday_row(rows[0]))'],
                                         ['    return JsonResponse(serialize_holiday_row(found))']),
                                        (14,
                                         ['    found = calendar_holidays.local_row(identifier)'],
                                         ['    try:',
                                          '        found = calendar_holidays.holiday_row(identifier)',
                                          '    except AmbiguousHolidayIdentity as exc:',
                                          '        return json_error(str(exc), status=409)',
                                          "    if found and holiday_row_source(found) != 'authored':",
                                          '        return json_error(HOLIDAY_READ_ONLY_MESSAGE, '
                                          'status=405)']),
                                        (24,
                                         ['        calendar_holidays.archive_local(identifier)'],
                                         ['        '
                                          "calendar_holidays.archive_local(rows[0].get('calendar_holiday_id') "
                                          'or identifier)']),
                                        (53,
                                         ['    calendar_holidays.update_local(identifier, updates)'],
                                         ['    '
                                          "calendar_holidays.update_local(rows[0].get('calendar_holiday_id') "
                                          'or identifier, updates)'])],
 'calendar_holidays.py:_shape': [(0,
                                  ['_id, kind, record_id, label, start, end, category, color, notes, '
                                   'archived, division, bunting, fetched_at, created_at, updated_at = '
                                   'record'],
                                  ['_id, kind, record_id, label, start, end, category, color, notes, '
                                   'archived, division, bunting, fetched_at, created_at, updated_at, '
                                   'country_code, country_calendar_id = record',
                                   "ownership = {'calendar_holiday_id': _id, 'source_kind': kind, "
                                   "'country_code': country_code, 'country_calendar_id': "
                                   'country_calendar_id}',
                                   'source = holiday_row_source(ownership)']),
                                 (2,
                                  ["    return {'id': record_id, 'title': label, 'holiday_date': start, "
                                   "'division': division or '', 'notes': notes or '', 'bunting': "
                                   "bool(bunting), 'fetched_at': fetched_at, 'created_at': created_at, "
                                   "'updated_at': updated_at}",
                                   "return {'id': record_id, 'label': label, 'start_date': start, "
                                   "'end_date': end, 'type': category or '', 'color': color or '', 'notes': "
                                   "notes or '', 'is_archived': bool(archived), 'created_at': created_at, "
                                   "'updated_at': updated_at}"],
                                  ["    return {**ownership, 'id': record_id, 'title': label, "
                                   "'holiday_date': start, 'division': division or '', 'notes': notes or '', "
                                   "'bunting': bool(bunting), 'fetched_at': fetched_at, 'created_at': "
                                   "created_at, 'updated_at': updated_at}",
                                   "row = {**ownership, 'id': record_id, 'label': label, 'start_date': "
                                   "start, 'end_date': end, 'type': category or '', 'color': color or '', "
                                   "'notes': notes or '', 'is_archived': bool(archived), 'created_at': "
                                   "created_at, 'updated_at': updated_at}",
                                   "if kind == 'country_official':",
                                   '    row.update(source=source, country=country_code)',
                                   'return row'])],
 'calendar_holidays.py:rows': [(6,
                                ["where = 'where not (source_kind = %s and is_archived)'",
                                 'params = [OFFICIAL]'],
                                ["where = 'where not (source_kind = %s and is_archived) and not (source_kind "
                                 "= %s and is_archived)'",
                                 "params = [OFFICIAL, 'country_official']"]),
                               (12,
                                ["    cursor.execute(f'select {_COLUMNS} from {_ref(TABLE)} {where} order by "
                                 "start_date, label', params)",
                                 '    return [_shape(record) for record in cursor.fetchall()]'],
                                ["    cursor.execute(f'select {_COLUMNS}, public_identity_count from (select "
                                 '{_COLUMNS}, count(*) over (partition by source_record_id) as '
                                 'public_identity_count from {_ref(TABLE)}) calendar_rows {where} order by '
                                 "start_date, label', params)",
                                 "    return [{**_shape(record[:-1]), **({'_ambiguous_public_id': True} if "
                                 'record[-1] > 1 else {})} for record in cursor.fetchall()]'])],
 'calendar_holidays.py:local_row': [(2,
                                     ["    cursor.execute(f'select {_COLUMNS} from {_ref(TABLE)} where "
                                      "source_kind = %s and source_record_id = %s', [LOCAL, str(identifier "
                                      "or '').strip()])",
                                      '    record = cursor.fetchone()',
                                      'return _shape(record) if record else None'],
                                     ["    cursor.execute(f'select {_COLUMNS} from {_ref(TABLE)} where "
                                      "source_kind = %s and (source_record_id = %s or id = %s)', [LOCAL, "
                                      "str(identifier or '').strip(), str(identifier or '').strip()])",
                                      '    records = [_shape(record) for record in cursor.fetchall()]',
                                      'return resolve_holiday_identity(identifier, records)'])],
 'calendar_holidays.py:official_exists': [(1,
                                           ["    cursor.execute(f'select 1 from {_ref(TABLE)} where "
                                            "source_kind = %s and source_record_id = %s limit 1', [OFFICIAL, "
                                            "str(identifier or '').strip()])"],
                                           ["    cursor.execute(f'select 1 from {_ref(TABLE)} where "
                                            "source_kind in (%s, %s) and source_record_id = %s limit 1', "
                                            "[OFFICIAL, 'country_official', str(identifier or "
                                            "'').strip()])"])],
 'calendar_holidays.py:create_local': [(13,
                                        ['return local_row(number)'],
                                        ["    return local_row(f'{LOCAL}:{number}')"])],
 'calendar_holidays.py:update_local': [(10,
                                        ['    cursor.execute(f"update {_ref(TABLE)} set {\', \'.join(sets)} '
                                         'where source_kind = %s and source_record_id = %s", [*params, '
                                         "LOCAL, str(identifier or '').strip()])"],
                                        ['    cursor.execute(f"update {_ref(TABLE)} set {\', \'.join(sets)} '
                                         'where source_kind = %s and id = (select id from {_ref(TABLE)} '
                                         'where source_kind = %s and (id = %s or source_record_id = %s))", '
                                         "[*params, LOCAL, LOCAL, str(identifier or '').strip(), "
                                         "str(identifier or '').strip()])"])],
 'calendar_holidays.py:apply_official': [(2,
                                          ['    A removed date a cohort still names '
                                           '(``cohort_calendar_holidays``, RESTRICT)'],
                                          ['    A removed date a cohort or module still names (both '
                                           'relationships RESTRICT)']),
                                         (8, [], ["module_choices = _ref('module_calendar_holidays')"]),
                                         (11,
                                          ["            cursor.execute(f'insert into "
                                           '{table}\\n                            (id, source_kind, '
                                           'source_record_id, label, start_date, end_date, category, '
                                           'notes,\\n                             division, bunting, '
                                           'fetched_at, is_archived, is_system_marker, created_at, '
                                           'updated_at)\\n                        values (%s, %s, %s, %s, '
                                           '%s, %s, %s, %s, %s, %s, %s, false, false, %s, '
                                           '%s)\\n                        on conflict (source_kind, '
                                           'source_record_id) do update set\\n                            '
                                           'label = excluded.label, start_date = excluded.start_date, '
                                           'end_date = excluded.end_date,\\n                            '
                                           'notes = excluded.notes, bunting = excluded.bunting, fetched_at = '
                                           'excluded.fetched_at,\\n                            is_archived = '
                                           "false, updated_at = excluded.updated_at', "
                                           '[f"england:{item[\'id\']}", OFFICIAL, item[\'id\'], '
                                           "item['title'], item['date'], item['date'], OFFICIAL_CATEGORY, "
                                           "item['notes'], division, item['bunting'], now, now, now])"],
                                          ['            cursor.execute(f"insert into '
                                           '{table}\\n                            (id, source_kind, '
                                           'source_record_id, label, start_date, end_date, category, '
                                           'notes,\\n                             division, bunting, '
                                           'fetched_at, is_archived, is_system_marker, created_at, '
                                           'updated_at,\\n                             '
                                           'country_code)\\n                        values (%s, %s, %s, %s, '
                                           '%s, %s, %s, %s, %s, %s, %s, false, false, %s, %s, '
                                           "'GB')\\n                        on conflict (source_kind, "
                                           'source_record_id) do update set\\n                            '
                                           'label = excluded.label, start_date = excluded.start_date, '
                                           'end_date = excluded.end_date,\\n                            '
                                           'notes = excluded.notes, bunting = excluded.bunting, fetched_at = '
                                           'excluded.fetched_at,\\n                            is_archived = '
                                           'false, updated_at = excluded.updated_at", '
                                           '[f"england:{item[\'id\']}", OFFICIAL, item[\'id\'], '
                                           "item['title'], item['date'], item['date'], OFFICIAL_CATEGORY, "
                                           "item['notes'], division, item['bunting'], now, now, now])"]),
                                         (15,
                                          ["            cursor.execute(f'delete from {table} "
                                           'h\\n                         where h.source_kind = %s and '
                                           'h.start_date = %s\\n                           and not exists '
                                           "(select 1 from {choices} c where c.calendar_holiday_id = h.id)', "
                                           "[OFFICIAL, item['date']])"],
                                          ["            cursor.execute(f'select id from {table} where "
                                           "source_kind = %s and start_date = %s order by id for update', "
                                           "[OFFICIAL, item['date']])",
                                           "            cursor.execute(f'delete from {table} "
                                           'h\\n                         where h.source_kind = %s and '
                                           'h.start_date = %s\\n                           and not exists '
                                           '(select 1 from {choices} c where c.calendar_holiday_id = '
                                           'h.id)\\n                           and not exists (select 1 from '
                                           "{module_choices} m where m.calendar_holiday_id = h.id)', "
                                           "[OFFICIAL, item['date']])"])],
 'calendar_holidays.py:cohort_choices': [(1,
                                          ["sql = f'select h.cohort_id::text, ch.source_record_id::text, "
                                           'h.is_selected, h.is_excluded from {_ref(CHOICES_TABLE)} h join '
                                           "{_ref(TABLE)} ch on ch.id = h.calendar_holiday_id'"],
                                          ["identity_column = ', ch.id' if with_identity else ''",
                                           "sql = f'select h.cohort_id::text, ch.source_record_id::text, "
                                           'h.decision{identity_column} from {_ref(CHOICES_TABLE)} h join '
                                           "{_ref(TABLE)} ch on ch.id = h.calendar_holiday_id'"]),
                                         (9,
                                          ['    for cohort_id, holiday_id, is_selected, is_excluded in '
                                           'cursor.fetchall():'],
                                          ['    for record in cursor.fetchall():',
                                           '        cohort_id, holiday_id, decision = record[:3]',
                                           '        value = (holiday_id, record[3]) if with_identity else '
                                           'holiday_id']),
                                         (11,
                                          ['        if is_selected:',
                                           "            entry['selected'].append(holiday_id)",
                                           '        if is_excluded:',
                                           "            entry['excluded'].append(holiday_id)"],
                                          ["        if decision == 'include':",
                                           "            entry['selected'].append(value)",
                                           "        if decision == 'exclude':",
                                           "            entry['excluded'].append(value)"])],
 'calendar_holidays.py:store_cohort_choices': [(14, ['choices = cohort_choices(cohort_ids)'], []),
                                               (19,
                                                ['with connection.cursor() as cursor:'],
                                                ['with transaction.atomic(), connection.cursor() as cursor:',
                                                 '    choices = cohort_choices(cohort_ids, '
                                                 'with_identity=True)',
                                                 '    supplied = list(dict.fromkeys([*(selected or []), '
                                                 '*(excluded or [])]))',
                                                 '    candidates = []',
                                                 '    if supplied:',
                                                 "        cursor.execute(f'select source_record_id, id from "
                                                 '{_ref(TABLE)} where source_record_id = any(%s) or id = '
                                                 "any(%s)', [supplied, supplied])",
                                                 "        candidates = [{'id': public, "
                                                 "'calendar_holiday_id': canonical} for public, canonical in "
                                                 'cursor.fetchall()]',
                                                 '    resolved = {value: resolve_holiday_identity(value, '
                                                 'candidates) for value in supplied}',
                                                 '',
                                                 '    def supplied_pairs(values):',
                                                 "        return [(resolved[value]['id'], "
                                                 "resolved[value]['calendar_holiday_id']) for value in "
                                                 'values if resolved[value] is not None]']),
                                               (22,
                                                ['        want_selected = selected if selected is not None '
                                                 "else current.get('selected', [])",
                                                 '        want_excluded = excluded if excluded is not None '
                                                 "else current.get('excluded', [])",
                                                 '        wanted = list(dict.fromkeys([*want_selected, '
                                                 '*want_excluded]))'],
                                                ['        want_selected = supplied_pairs(selected) if '
                                                 "selected is not None else current.get('selected', [])",
                                                 '        want_excluded = supplied_pairs(excluded) if '
                                                 "excluded is not None else current.get('excluded', [])",
                                                 '        excluded_ids = {canonical for _, canonical in '
                                                 'want_excluded}',
                                                 '        decisions = dict.fromkeys((canonical for _, '
                                                 "canonical in want_selected), 'include')",
                                                 '        decisions.update(dict.fromkeys((canonical for _, '
                                                 "canonical in want_excluded), 'exclude'))"]),
                                               (26,
                                                ['        calendar_ids = {}',
                                                 '        if wanted:',
                                                 "            cursor.execute(f'select source_record_id, id "
                                                 "from {_ref(TABLE)} where source_record_id = any(%s)', "
                                                 '[wanted])',
                                                 '            calendar_ids = dict(cursor.fetchall())'],
                                                []),
                                               (31,
                                                ["            row['holiday_ids'] = [value for value in "
                                                 'want_selected if value in calendar_ids and value not in '
                                                 'want_excluded]',
                                                 "            row['excluded_holiday_ids'] = [value for value "
                                                 'in want_excluded if value in calendar_ids]',
                                                 '        for record_id in wanted:',
                                                 '            calendar_id = calendar_ids.get(record_id)',
                                                 '            if not calendar_id:',
                                                 '                continue',
                                                 '            is_excluded = record_id in want_excluded',
                                                 "            cursor.execute(f'insert into "
                                                 '{_ref(CHOICES_TABLE)} (cohort_id, calendar_holiday_id, '
                                                 "is_selected, is_excluded) values (%s, %s, %s, %s)', "
                                                 '[cohort_id, calendar_id, record_id in want_selected and '
                                                 '(not is_excluded), is_excluded])'],
                                                ["            row['holiday_ids'] = [public for public, "
                                                 'canonical in want_selected if canonical not in '
                                                 'excluded_ids]',
                                                 "            row['excluded_holiday_ids'] = [public for "
                                                 'public, _ in want_excluded]',
                                                 '        for calendar_id, decision in decisions.items():',
                                                 "            cursor.execute(f'insert into "
                                                 '{_ref(CHOICES_TABLE)} (cohort_id, calendar_holiday_id, '
                                                 "decision) values (%s, %s, %s)', [cohort_id, calendar_id, "
                                                 'decision])'])]}


def tree(path):
    return _read_dependencies.source_tree(path)


def function(path, name):
    return next(n for n in tree(path).body if isinstance(n, ast.FunctionDef) and n.name == name)


class HolidaySourceContracts(unittest.TestCase):
    def test_frozen_source_is_immutable(self):
        self.assertEqual(hashlib.sha256(oracle.SNAPSHOT_PATH.read_bytes()).hexdigest(),
                         '42b8dba49a169a33158346aaa2c18b7a1053166f14892b58c9849e8b16e4d7fa')

    def test_unrelated_module_statements_remain_exact(self):
        for filename, entry in SNAPSHOT['modules'].items():
            if filename == 'calendar_holidays.py':
                # Normalize only reviewed facade deltas BEFORE the historical
                # relocation oracle matches/reorders nodes by their hashes.
                restored = ast.parse((ROOT / filename).read_text(encoding='utf-8-sig'))
                # Batch 2 adds ownership metadata and one canonical lookup facade.
                doc = restored.body[0]
                self.assertIsInstance(doc, ast.Expr)
                for approved, historical in (
                    ('One table holds three sources,', 'One table holds both halves of the calendar,'),
                    ('``country_official``\n'
                     '    Country-owned public holidays, linked to a country calendar. Their existing\n'
                     '    public source classification is ``calendarific``; they are never authored.\n', ''),
                ):
                    self.assertEqual(doc.value.value.count(approved), 1)
                    doc.value.value = doc.value.value.replace(approved, historical)
                columns = next(n for n in restored.body if isinstance(n, ast.Assign)
                               and any(isinstance(t, ast.Name) and t.id == '_COLUMNS' for t in n.targets))
                suffix = ', country_code, country_calendar_id'
                self.assertIsInstance(columns.value, ast.Constant)
                self.assertTrue(columns.value.value.endswith(suffix))
                columns.value.value = columns.value.value[:-len(suffix)]
                lookup = next(n for n in restored.body if getattr(n, 'name', None) == 'holiday_row')
                expected = ast.parse('''def holiday_row(identifier):
    from .catalogue.infrastructure.holiday_store import holiday_row as implementation
    return implementation(identifier, TABLE=TABLE, _COLUMNS=_COLUMNS, _ref=_ref,
                          _shape=_shape, connection=connection)
''').body[0]
                self.assertEqual(ast.dump(lookup), ast.dump(expected))
                restored.body.remove(lookup)
                choices = next(n for n in restored.body if getattr(n, 'name', None) == 'cohort_choices')
                self.assertEqual([a.arg for a in choices.args.kwonlyargs], ['with_identity'])
                self.assertEqual([ast.unparse(v) for v in choices.args.kw_defaults], ['False'])
                choices.args.kwonlyargs.clear()
                choices.args.kw_defaults.clear()
                for name, keyword in (('cohort_choices', 'with_identity'),
                                      ('store_cohort_choices', 'transaction')):
                    fn = next(n for n in restored.body if getattr(n, 'name', None) == name)
                    selected = [k for k in fn.body[-1].value.keywords if k.arg == keyword]
                    self.assertEqual(len(selected), 1)
                    self.assertEqual(ast.unparse(selected[0].value), keyword)
                    fn.body[-1].value.keywords.remove(selected[0])
                restored = _read_dependencies.restore_database_tree(restored, filename)
            else:
                restored = tree(ROOT / filename)
            restored = oracle.restore_module(restored, filename)
            self.assertEqual(hashlib.sha256(ast.dump(restored).encode()).hexdigest(), entry['ast_sha256'])

    def test_actual_bodies_and_sql_preserve_frozen_semantics(self):
        for key, entry in SNAPSHOT['functions'].items():
            name = key.split(':')[1]
            if name == 'curriculum_preview_cohort_end_date':
                continue  # The separate test checks BOTH pieces of this split.
            old = oracle.relocated_body(entry['source'])
            if key in APPROVED_HOLIDAY_EDITS:
                old.body = ast.parse(reviewed_lines(
                    ast.unparse(ast.Module(body=old.body, type_ignores=[])),
                    APPROVED_HOLIDAY_EDITS[key])).body
            # Batch 3A.2: fixed, reviewed transaction deltas only. All resolution,
            # decisions and replacement SQL still match the historical oracle.
            if key == 'calendar_holidays.py:store_cohort_choices':
                atomic = old.body[-2]
                self.assertIsInstance(atomic, ast.With)
                self.assertEqual(ast.unparse(old.body[-1]), 'invalidate()')
                atomic.items[0].context_expr.keywords = ast.parse(
                    'transaction.atomic(using=connection.alias)').body[0].value.keywords
                atomic.body[:0] = ast.parse('''
cursor.execute(f'select cohort_id from {_ref("cohorts")} where cohort_id = any(%s) '
               'order by cohort_id for update', [sorted(cohort_ids)])
cursor.fetchall()
''').body
                atomic.body.extend(ast.parse('transaction.on_commit(invalidate, using=connection.alias)').body)
                old.body.pop()
            if key == 'calendar_holidays.py:release_cohorts':
                atomic = old.body[-1]
                self.assertIsInstance(atomic, ast.With)
                atomic.items.insert(0, ast.parse('with transaction.atomic(using=connection.alias): pass').body[0].items[0])
                atomic.body[:0] = ast.parse('''
cursor.execute(f'select cohort_id from {_ref("cohorts")} where {where_sql} '
               'order by cohort_id for update', list(params or []))
cursor.fetchall()
''').body
                old.body[-1:-1] = ast.parse('from django.db import transaction').body
            new = function(ROOT.parent / (entry['owner'].replace('.', '/') + '.py'), name)
            self.assertEqual([ast.dump(n) for n in old.body], [ast.dump(n) for n in new.body], key)

    def test_preview_computation_and_http_guards_preserve_exact_source(self):
        entry = SNAPSHOT['functions']['views.py:curriculum_preview_cohort_end_date']
        old = ast.parse(entry['source']).body[0]
        api = function(ROOT / 'catalogue/api/cohort_preview.py', old.name)
        app = function(ROOT / 'catalogue/application/cohort_calendar.py', 'cohort_end_preview')
        self.assertEqual([ast.dump(n) for n in api.body[:3]], [ast.dump(n) for n in old.body[:3]])
        computation = copy.deepcopy(old.body[3:])
        self.assertEqual(ast.unparse(computation[-1].value.func), 'JsonResponse')
        computation[-1].value = computation[-1].value.args[0]
        self.assertEqual([ast.dump(n) for n in app.body[1:]], [ast.dump(n) for n in computation])
        self.assertEqual(ast.unparse(api.body[-1].value.func), 'JsonResponse')
        call = api.body[-1].value.args[0]
        self.assertEqual(ast.unparse(call.func), 'cohort_end_preview')
        self.assertEqual([ast.unparse(a) for a in call.args], ['payload'])
        self.assertEqual({k.arg for k in call.keywords}, {a.arg for a in app.args.kwonlyargs})
        self.assertTrue(all(ast.unparse(k.value) == k.arg for k in call.keywords))

    def test_public_contracts_bind_exact_dependencies_without_reverse_imports(self):
        for key, entry in SNAPSHOT['functions'].items():
            filename, name = key.split(':')
            old = ast.parse(entry['source']).body[0]
            if key == 'calendar_holidays.py:cohort_choices':
                old.args.kwonlyargs.append(ast.arg(arg='with_identity'))
                old.args.kw_defaults.append(ast.Constant(value=False))
            # Inspect actual facades: relocation restoration can synthesize an
            # old wrapper and must not stand in for the current public contract.
            wrapper = (next(n for n in ast.parse((ROOT / filename).read_text(encoding='utf-8-sig')).body
                            if isinstance(n, ast.FunctionDef) and n.name == name)
                       if key in {'calendar_holidays.py:cohort_choices',
                                  'calendar_holidays.py:store_cohort_choices'}
                       else function(ROOT / filename, name))
            self.assertEqual(ast.dump(wrapper.args), ast.dump(old.args), key)
            self.assertEqual([ast.unparse(d) for d in wrapper.decorator_list], entry['decorators'])
            self.assertEqual(wrapper.body[0].module, entry['owner'].removeprefix('curriculum_api.'))
            call = wrapper.body[-1].value
            self.assertEqual(ast.unparse(call.func), 'implementation')
            self.assertEqual([ast.unparse(a) for a in call.args], [a.arg for a in old.args.args])
            deps = set(entry['deps']) | {a.arg for a in old.args.kwonlyargs}
            if key == 'calendar_holidays.py:store_cohort_choices':
                deps.add('transaction')  # Approved Batch 2 atomic relationship writes.
            self.assertEqual({k.arg for k in call.keywords}, deps)
            for k in call.keywords:
                self.assertEqual(ast.unparse(k.value), ('views.' if k.arg in entry['viewrefs'] else '') + k.arg)
            callbacks = {n.name: n for n in wrapper.body if isinstance(n, ast.FunctionDef)}
            self.assertEqual(set(callbacks), set(entry['callbacks']))
            for cb, cfg in entry['callbacks'].items():
                fn = callbacks[cb]
                module = cfg['module']
                if key == 'calendar_holidays.py:store_cohort_choices' and cb == 'invalidate':
                    # The approved database-read relocation made curriculum_names
                    # a direct re-export of this same concrete invalidation owner.
                    self.assertEqual(module, 'curriculum_names')
                    module = 'catalogue.infrastructure.placement_reads'
                    facade = ast.parse((ROOT / 'curriculum_names.py').read_text(encoding='utf-8-sig'))
                    self.assertTrue(any(isinstance(n, ast.ImportFrom) and n.level == 1
                        and n.module == module and any(a.name == 'invalidate' and a.asname is None
                                                      for a in n.names) for n in facade.body))
                self.assertEqual((fn.body[0].module, fn.body[0].level), (module, 1))
                self.assertEqual(fn.body[0].names[0].name, cfg['name'])
                self.assertEqual(ast.unparse(fn.body[-1]), 'return operation' if cfg['loader'] else 'return operation(*args, **kwargs)')

    def test_concrete_owners_have_no_legacy_or_provider_imports(self):
        for owner in {e['owner'] for e in SNAPSHOT['functions'].values()}:
            for node in ast.walk(tree(ROOT.parent / (owner.replace('.', '/') + '.py'))):
                if isinstance(node, ast.Import):
                    self.assertTrue(all(a.name in {'json'} for a in node.names), owner)
                if isinstance(node, ast.ImportFrom):
                    if node.level == 1 and node.module == 'module_calendar':
                        # Same serializer moved to the pure Module calendar
                        # owner to remove the transitive legacy views cycle.
                        self.assertEqual(owner, 'curriculum_api.catalogue.application.cohort_calendar')
                        self.assertEqual([a.name for a in node.names], ['serialize_holiday_row'])
                        continue
                    if node.module == 'django.db':
                        self.assertEqual(owner, 'curriculum_api.catalogue.infrastructure.holiday_store')
                        self.assertEqual([a.name for a in node.names], ['transaction'])
                        self.assertIn(ast.dump(node), [ast.dump(n) for n in ast.walk(function(
                            ROOT / 'catalogue/infrastructure/holiday_store.py', 'release_cohorts'))])
                        continue
                    self.assertIn((node.level, node.module), {
                        (2, 'application.cohort_calendar'),
                        (0, 'curriculum_api.catalogue.domain.holiday_identity'),
                    })
                    if node.module == 'curriculum_api.catalogue.domain.holiday_identity':
                        self.assertLessEqual({a.name for a in node.names}, {
                            'AmbiguousHolidayIdentity', 'holiday_row_source', 'resolve_holiday_identity'})
        # Check the actual leaf, so allowing this import cannot hide a provider
        # or infrastructure dependency behind the approved Domain owner.
        for leaf in ('holiday_identity', 'read_contracts', 'values'):
            identity = ast.parse((ROOT / ('catalogue/domain/' + leaf + '.py')).read_text(encoding='utf-8'))
            for node in ast.walk(identity):
                if isinstance(node, ast.Import):
                    self.assertLessEqual({a.name for a in node.names}, {'re', 'json', 'math', 'hashlib'})
                elif isinstance(node, ast.ImportFrom):
                    self.assertIn(node.module, {'datetime', 'decimal', 'collections',
                        'curriculum_api.catalogue.domain.read_contracts', 'curriculum_api.catalogue.domain.values'})

    def test_reviewed_hunks_do_not_accept_unrelated_edits(self):
        for key, edits in APPROVED_HOLIDAY_EDITS.items():
            old = oracle.relocated_body(SNAPSHOT['functions'][key]['source'])
            source = ast.unparse(ast.Module(body=old.body, type_ignores=[]))
            approved = reviewed_lines(source, edits)
            self.assertEqual(reviewed_lines(approved, edits, reverse=True), source)
            # A change after a reviewed hunk survives restoration and must fail
            # the full historical comparison; it is never silently normalized.
            changed = approved + '\nunapproved_side_effect()'
            self.assertNotEqual(reviewed_lines(changed, edits, reverse=True), source)


if __name__ == '__main__':
    unittest.main()
