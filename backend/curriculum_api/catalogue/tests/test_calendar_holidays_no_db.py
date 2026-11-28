"""The holiday calendar on calendar_holidays: shapes, cohort choices, GOV.UK mirror.

Nothing here opens a connection: the cursor is a recording double.
"""
from datetime import date
from contextlib import ExitStack, contextmanager, nullcontext
from unittest import mock

from django.test import SimpleTestCase

from curriculum_api import calendar_holidays as ch
from curriculum_api.catalogue.infrastructure import placement_reads


class Cursor:
    def __init__(self, answers=None):
        self.answers = list(answers or [])
        self.statements = []
        self.rowcount = 1
        self._result = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        self.statements.append((' '.join(sql.split()), list(params or [])))
        if 'order by cohort_id for update' in sql:
            self._result = []
            return
        self._result = self.answers.pop(0) if self.answers else []

    def fetchall(self):
        return list(self._result)

    def fetchone(self):
        return self._result[0] if self._result else None


class Connection:
    vendor = 'postgresql'
    alias = 'default'

    def __init__(self, cursor):
        self._cursor = cursor

    def cursor(self):
        return self._cursor


@contextmanager
def patched(cursor):
    with ExitStack() as stack:
        stack.enter_context(mock.patch.object(ch, 'connection', Connection(cursor)))
        stack.enter_context(mock.patch.object(ch.transaction, 'atomic', side_effect=lambda **kwargs: nullcontext()))
        stack.enter_context(mock.patch.object(ch.transaction, 'on_commit', side_effect=lambda callback, **kw: callback()))
        yield


OFFICIAL_ROW = ('england:england-and-wales:2026-12-25', 'england_official', 'england-and-wales:2026-12-25',
                'Christmas Day', date(2026, 12, 25), date(2026, 12, 25), 'bank-holidays', None, '', False,
                'england-and-wales', True, None, None, None, 'GB', None)
LOCAL_ROW = ('local:1113', 'local', '1113', 'Staff training', date(2026, 11, 2), date(2026, 11, 3), 'Events',
             '#123456', 'note', False, None, None, None, None, None, None, None)


class ShapeTests(SimpleTestCase):
    def test_both_kinds_come_back_in_their_own_shape_and_id(self):
        cursor = Cursor([[(*OFFICIAL_ROW, 1), (*LOCAL_ROW, 1)]])
        with patched(cursor):
            official, local = ch.rows()
        self.assertEqual((official['id'], official['title'], official['holiday_date']),
                         ('england-and-wales:2026-12-25', 'Christmas Day', date(2026, 12, 25)))
        self.assertNotIn('label', official)
        self.assertEqual((local['id'], local['label'], local['type'], local['end_date']),
                         ('1113', 'Staff training', 'Events', date(2026, 11, 3)))
        # A withdrawn bank holiday kept only for a cohort's choice is not in the calendar.
        self.assertIn('not (source_kind = %s and is_archived)', cursor.statements[0][0])


class CohortChoiceTests(SimpleTestCase):
    def test_a_save_replaces_the_choices_and_the_returned_row_shows_them(self):
        cursor = Cursor([
            [],  # cohort_choices: nothing stored yet
            [('1113', 'local:1113'), ('england-and-wales:2026-12-25', 'england:england-and-wales:2026-12-25')],
            [],  # delete, after resolving supplied identifiers
        ])
        row = {'cohort_id': 'C-1', 'holiday_ids': ['stale']}
        with patched(cursor), mock.patch.object(ch, 'in_use', return_value=True):
            ch.store_cohort_choices({'holiday_ids': ['1113', 'GONE'],
                                     'excluded_holiday_ids': ['england-and-wales:2026-12-25']}, [row])
        self.assertEqual(row['holiday_ids'], ['1113'])
        self.assertEqual(row['excluded_holiday_ids'], ['england-and-wales:2026-12-25'])
        inserts = [params for sql, params in cursor.statements if sql.startswith('insert into')]
        self.assertEqual(inserts, [['C-1', 'local:1113', 'include'],
                                   ['C-1', 'england:england-and-wales:2026-12-25', 'exclude']])

    def test_decision_reader_keeps_public_lists_order_and_cohort_scope(self):
        cursor = Cursor([[('C-2', 'H-2', 'exclude'), ('C-1', 'H-1', 'include'),
                          ('C-1', 'H-3', 'exclude'), ('C-1', 'H-2', 'include')]])
        with patched(cursor):
            result = ch.cohort_choices(['C-2', 'C-1', 'C-1', ''])
        self.assertEqual(result, {'C-2': {'selected': [], 'excluded': ['H-2']},
                                  'C-1': {'selected': ['H-1', 'H-2'], 'excluded': ['H-3']}})
        sql, params = cursor.statements[0]
        self.assertIn('h.decision', sql)
        self.assertNotIn('is_selected', sql)
        self.assertNotIn('is_excluded', sql)
        self.assertIn('order by h.id', sql)
        self.assertEqual(params, [['C-1', 'C-2']])

    def test_empty_read_is_distinct_from_unrestricted_read(self):
        for ids, filtered, params in ((None, False, []), ([], True, [[]])):
            with self.subTest(ids=ids):
                cursor = Cursor([[]])
                with patched(cursor):
                    self.assertEqual(ch.cohort_choices(ids), {})
                sql, actual_params = cursor.statements[0]
                self.assertEqual('where h.cohort_id = any(%s)' in sql, filtered)
                self.assertEqual(actual_params, params)

    def test_partial_lists_preserve_omitted_values_and_clear_explicit_empty(self):
        current = {'C-1': {'selected': [('H-1', 'local:1')], 'excluded': [('H-2', 'local:2')]}}
        cases = [
            ({'holiday_ids': []}, [], ['H-2']),
            ({'excluded_holiday_ids': []}, ['H-1'], []),
            ({'holiday_ids': [], 'excluded_holiday_ids': []}, [], []),
            ({'holiday_ids': ['H-2']}, [], ['H-2']),
            ({'excluded_holiday_ids': ['H-1']}, [], ['H-1']),
        ]
        for payload, selected, excluded in cases:
            with self.subTest(payload=payload):
                cursor = Cursor([[('H-1', 'local:1'), ('H-2', 'local:2')]])
                row = {'cohort_id': 'C-1', 'label': 'Keep'}
                with patched(cursor), mock.patch.object(ch, 'in_use', return_value=True), \
                        mock.patch.object(ch, 'cohort_choices', return_value=current), \
                        mock.patch.object(placement_reads, 'invalidate') as invalidate:
                    ch.store_cohort_choices(payload, [row])
                self.assertEqual(row, {'cohort_id': 'C-1', 'label': 'Keep',
                                       'holiday_ids': selected, 'excluded_holiday_ids': excluded})
                inserts = [values for sql, values in cursor.statements if sql.startswith('insert into')]
                expected = [['C-1', 'local:' + value[-1], 'include'] for value in selected]
                expected += [['C-1', 'local:' + value[-1], 'exclude'] for value in excluded]
                self.assertEqual(inserts, expected)
                invalidate.assert_called_once_with()

    def test_duplicates_store_one_decision_with_exclusion_precedence(self):
        cursor = Cursor([[('H-1', 'local:1'), ('H-2', 'local:2')]])
        row = {'cohort_id': 'C-1'}
        with patched(cursor), mock.patch.object(ch, 'in_use', return_value=True), \
                mock.patch.object(ch, 'cohort_choices', return_value={}):
            ch.store_cohort_choices({'holiday_ids': ['H-1', 'H-1', 'H-2', 'MISSING'],
                                     'excluded_holiday_ids': ['H-2', 'H-2']}, [row, row])
        inserts = [values for sql, values in cursor.statements if sql.startswith('insert into')]
        self.assertEqual(inserts, [['C-1', 'local:1', 'include'], ['C-1', 'local:2', 'exclude']])
        # Preserve the existing immediate response's list multiplicity; storage is unique.
        self.assertEqual(row['holiday_ids'], ['H-1', 'H-1'])
        self.assertEqual(row['excluded_holiday_ids'], ['H-2', 'H-2'])

    def test_multiple_cohorts_keep_their_own_omitted_exclusions(self):
        current = {'C-1': {'selected': [], 'excluded': [('H-1', 'local:1')]},
                   'C-2': {'selected': [], 'excluded': [('H-2', 'local:2')]}}
        cursor = Cursor([[('H-1', 'local:1'), ('H-2', 'local:2')]])
        rows = [{'cohort_id': 'C-2'}, {'cohort_id': 'C-1'}, {'cohort_id': 'C-1'}]
        with patched(cursor), mock.patch.object(ch, 'in_use', return_value=True), \
                mock.patch.object(ch, 'cohort_choices', return_value=current) as read:
            ch.store_cohort_choices({'cohort_id': 'C-2', 'holiday_ids': ['H-1', 'H-2']}, rows)
        read.assert_called_once_with({'C-1', 'C-2'}, with_identity=True)
        inserts = [values for sql, values in cursor.statements if sql.startswith('insert into')]
        self.assertEqual(inserts, [['C-1', 'local:1', 'exclude'], ['C-1', 'local:2', 'include'],
                                   ['C-2', 'local:1', 'include'], ['C-2', 'local:2', 'exclude']])
        self.assertEqual(rows[0]['holiday_ids'], ['H-1'])
        self.assertEqual(rows[1]['holiday_ids'], ['H-2'])
        self.assertEqual(rows[2]['excluded_holiday_ids'], ['H-1'])

    def test_null_and_malformed_lists_keep_existing_no_op_contract(self):
        for value in (None, 'invalid-json', {}, 1):
            with self.subTest(value=value):
                cursor = Cursor()
                with patched(cursor), mock.patch.object(ch, 'in_use', return_value=True):
                    ch.store_cohort_choices({'cohort_id': 'C-1', 'holiday_ids': value}, [])
                self.assertEqual(cursor.statements, [])

    def test_a_save_without_holiday_lists_writes_nothing(self):
        cursor = Cursor()
        with patched(cursor), mock.patch.object(ch, 'in_use', return_value=True):
            ch.store_cohort_choices({'cohort_name': 'A', 'cohort_id': 'C-1'}, [])
        self.assertEqual(cursor.statements, [])

    def test_choices_are_put_on_cohort_rows_from_the_lookup_round_trip(self):
        from curriculum_api import curriculum_names
        cursor = Cursor()
        rows = [{'cohort_id': 'C-1'}, {'cohort_id': 'C-2'}]
        found = {'cohort_holidays': {'C-1': {'selected': ['1113'], 'excluded': ['1101']}}}
        with patched(cursor), mock.patch.object(placement_reads, 'calendar_in_use', return_value=True),                 mock.patch.object(placement_reads, 'lookups', return_value=found):
            ch.attach_cohort_choices(rows)
        self.assertEqual((rows[0]['holiday_ids'], rows[0]['excluded_holiday_ids']), (['1113'], ['1101']))
        self.assertEqual((rows[1]['holiday_ids'], rows[1]['excluded_holiday_ids']), ([], []))
        self.assertEqual(cursor.statements, [])  # no query of its own

    def test_off_the_calendar_table_nothing_is_read(self):
        cursor = Cursor()
        rows = [{'cohort_id': 'C-1'}]
        with patched(cursor), mock.patch.object(placement_reads, 'calendar_in_use', return_value=False):
            ch.attach_cohort_choices(rows)
        self.assertNotIn('holiday_ids', rows[0])
        self.assertEqual(cursor.statements, [])


class MirrorTests(SimpleTestCase):
    def test_a_withdrawn_date_a_cohort_names_is_archived_not_deleted(self):
        cursor = Cursor()
        with patched(cursor), mock.patch.object(ch.transaction, 'atomic', return_value=mock.MagicMock()):
            ch.apply_official({'2026-12-28': {}}, [], [], [{'date': '2026-12-26'}], 'england-and-wales')
        sqls = [sql for sql, _ in cursor.statements]
        self.assertTrue(sqls[0].endswith('order by id for update'))
        self.assertTrue(sqls[1].startswith('delete from "curriculum"."calendar_holidays" h'))
        self.assertIn('not exists (select 1 from "curriculum"."cohort_calendar_holidays" c', sqls[1])
        self.assertIn('not exists (select 1 from "curriculum"."module_calendar_holidays" m', sqls[1])
        self.assertTrue(sqls[2].startswith('update "curriculum"."calendar_holidays" set is_archived = true'))

    def test_an_added_date_is_upserted_so_a_withdrawn_one_comes_back(self):
        cursor = Cursor()
        item = {'id': 'england-and-wales:2026-12-28', 'title': 'Boxing Day', 'date': '2026-12-28',
                'notes': 'Substitute day', 'bunting': True}
        with patched(cursor), mock.patch.object(ch.transaction, 'atomic', return_value=mock.MagicMock()):
            ch.apply_official({'2026-12-28': item}, [item], [], [], 'england-and-wales')
        sql, params = cursor.statements[0]
        self.assertIn('on conflict (source_kind, source_record_id) do update', sql)
        self.assertIn('is_archived = false', sql)
        self.assertEqual(params[:3], ['england:england-and-wales:2026-12-28', 'england_official',
                                      'england-and-wales:2026-12-28'])
