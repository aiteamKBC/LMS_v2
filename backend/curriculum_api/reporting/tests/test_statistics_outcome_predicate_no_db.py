"""Null-safe outcome filtering retains the eligibility rule's exact pairs."""
import itertools
import sqlite3
from unittest import TestCase

from curriculum_api.reporting.infrastructure.statistics_reads import latest_progress_weights


class OutcomePredicateTests(TestCase):
    def test_sql_filter_matches_exact_pairs_including_null_and_literal_text(self):
        kinds = [None, 'quiz', ' QUIZ ', "quote'kind", 'component']
        pairs = list(itertools.product(kinds, [None, False, True]))
        accepted = [(None, True), ('quiz', True), ('component', None), ("quote'kind", False)]
        sql, params = latest_progress_weights(
            [dict(kind=kind, passed=passed) for kind, passed in accepted], [7], ['K1'],
            _STRIP_CHARS=' ', and_not_excluded=None, connection=None,
            fetch_all=lambda sql, params: (sql, params),
        )
        predicate = sql.split('where (', 1)[1].split(') and p.learner_id', 1)[0]
        with sqlite3.connect(':memory:') as db:
            db.execute('create table outcomes (kind text, passed boolean)')
            db.executemany('insert into outcomes values (?, ?)', pairs)
            rows = db.execute(
                'select kind, passed from outcomes p where ' + predicate.replace('%s', '?'),
                params[:-3],
            ).fetchall()
        self.assertEqual(set(rows), set(accepted))
        self.assertNotIn("quote'kind", sql)
        self.assertIn('and p.deleted_at is null', sql)
        self.assertIn("k.is_excluded=false AND k.mapping_status='verified'", sql)
        self.assertIn('d.standard_version=version.standard_version', sql)
