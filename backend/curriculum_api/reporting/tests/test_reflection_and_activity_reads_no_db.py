"""The programme impact reads ship less, and return the same rows (no database).

reflection_rows: a scope with more than 1000 components no longer sends every
component id as query text to find the unlinked reflections; it reads the
unlinked ones and matches them in Python with the SQL's own coalesce rule.
progress_consumption_rows(activity_only=True): the reflection text is not read,
because its only reader (the activity trace) never looks at it.
"""
import unittest

from curriculum_api.reporting.infrastructure.progress import progress_consumption_rows
from curriculum_api.reporting.infrastructure.reflections import reflection_rows

COLUMNS = {
    'progress_entry_id', 'ksb_weights', 'id', 'learner_id', 'status',
    'learning_reflection', 'submitted_at', 'component_ref', 'activity_id',
}


class _Cursor:
    def __init__(self, conn):
        self.conn = conn
        self.description = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        self.conn.executed.append((sql, list(params or [])))
        names = self.conn.names
        self.description = [(name,) for name in names]

    def fetchall(self):
        return [tuple(row.get(name) for name in self.conn.names) for row in self.conn.rows]


class _Connection:
    vendor = 'postgresql'

    def __init__(self, rows, names):
        self.rows, self.names, self.executed = rows, names, []

    def cursor(self):
        return _Cursor(self)


def _rows_as_dicts(cursor):
    names = [d[0] for d in cursor.description]
    return [dict(zip(names, row)) for row in cursor.fetchall()]


def _quote(name):
    return f'"{name}"'


NAMES = ['progress_entry_id', 'id', 'component_ref', 'activity_id', 'submitted_at']


def _row(rid, progress_entry_id, component_ref=None, activity_id=None):
    return {'progress_entry_id': progress_entry_id, 'id': rid, 'component_ref': component_ref,
            'activity_id': activity_id, 'submitted_at': f'2026-01-{rid:02d}'}


class ReflectionRowsTests(unittest.TestCase):
    def read(self, rows, profile_ids, component_ids):
        conn = _Connection(rows, NAMES)
        out = reflection_rows(
            profile_ids, component_ids, COLUMNS,
            connection=conn, logger=None, quote_ident=_quote, rows_as_dicts=_rows_as_dicts,
        )
        return out, conn.executed

    def test_large_scope_sends_no_component_ids_and_keeps_sql_matches_in_order(self):
        scope = [f'COMP-{i}' for i in range(1500)]
        db_rows = [
            _row(1, 11),                                   # linked: its learner matched in SQL
            _row(2, None, component_ref='COMP-7'),         # unlinked, in scope
            _row(3, None, component_ref='OTHER'),          # unlinked, outside the scope
            _row(4, None, activity_id='COMP-9'),           # falls back to activity_id
            _row(5, None, component_ref='', activity_id='COMP-9'),  # '' is not null: no fallback
            _row(6, None),                                 # no component at all
            _row(7, 12, component_ref='OTHER'),            # linked rows are never filtered here
        ]
        out, executed = self.read(db_rows, ['5', '6'], scope)
        self.assertEqual([row['id'] for row in out], [1, 2, 4, 7])
        (sql, params), = executed
        self.assertEqual(params, [['5', '6']])
        self.assertIn('pe.learner_id::text = any(%s) or r."progress_entry_id" is null', ' '.join(sql.split()))
        self.assertNotIn('coalesce(r."component_ref", r."activity_id") = any', sql)

    def test_large_scope_without_learners_reads_only_unlinked(self):
        scope = [f'COMP-{i}' for i in range(1001)]
        out, executed = self.read([_row(2, None, component_ref='COMP-3'), _row(3, None, component_ref='X')], [], scope)
        self.assertEqual([row['id'] for row in out], [2])
        (sql, params), = executed
        self.assertEqual(params, [])
        self.assertIn('where r."progress_entry_id" is null', ' '.join(sql.split()))

    def test_small_scope_keeps_the_component_filter_in_sql(self):
        scope = ['COMP-1', 'COMP-2']
        rows = [_row(1, 11), _row(2, None, component_ref='ANY')]
        out, executed = self.read(rows, ['5'], scope)
        # The database filtered these rows; nothing more is dropped here.
        self.assertEqual([row['id'] for row in out], [1, 2])
        (sql, params), = executed
        self.assertEqual(params, [['5'], ['COMP-1', 'COMP-2']])
        self.assertIn(
            '(r."progress_entry_id" is null and coalesce(r."component_ref", r."activity_id") = any(%s))',
            ' '.join(sql.split()),
        )

    def test_threshold_is_more_than_one_thousand(self):
        scope = [f'COMP-{i}' for i in range(1000)]
        _out, executed = self.read([], ['5'], scope)
        self.assertEqual(executed[0][1], [['5'], scope])


class ActivityOnlyProgressReadTests(unittest.TestCase):
    def read(self, **kwargs):
        conn = _Connection([], ['learner_id', 'progress_id', 'feedback'])
        progress_consumption_rows(
            [1, 2], achieved_outcome_predicate=None, and_not_excluded=None,
            connection=conn, rows_as_dicts=_rows_as_dicts, **kwargs,
        )
        return conn.executed

    def test_activity_only_leaves_the_reflection_text_behind(self):
        (sql, params), = self.read(activity_only=True, exclude_progress_ids={3, 4})
        self.assertIn("''::text as feedback", sql)
        self.assertNotIn('p.feedback', sql)
        self.assertEqual(params, [[1, 2], [3, 4]])

    def test_activity_only_excludes_ids_through_an_anti_join(self):
        (sql, params), = self.read(activity_only=True, exclude_progress_ids={3, 'x', 4})
        flat = ' '.join(sql.split())
        self.assertIn('not exists (select 1 from unnest(%s::bigint[]) as excluded(id) where excluded.id = p.id)', flat)
        self.assertNotIn('= any(%s))', flat.split('learner_id = any(%s)')[1])
        self.assertEqual(sorted(params[1]), [3, 4])

    def test_activity_only_without_exclusions_has_no_anti_join(self):
        (sql, params), = self.read(activity_only=True)
        self.assertNotIn('not exists', sql)
        self.assertEqual(params, [[1, 2]])

    def test_the_ksb_read_still_returns_the_reflection_text(self):
        (sql, _params), = self.read()
        self.assertIn('p.feedback', sql)


if __name__ == '__main__':
    unittest.main()
