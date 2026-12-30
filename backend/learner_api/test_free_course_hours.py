"""Independent Free Course hours without ledger reads or writes."""
import os
import unittest
from unittest.mock import MagicMock, patch

from django.db import DatabaseError

from . import free_course_hours as hours


class FreeCourseHoursTests(unittest.TestCase):
    def test_empty_assignments_do_not_read_progress(self):
        with patch.object(hours, 'connections', {}) as connections:
            self.assertEqual(hours.accepted_activity_seconds(12, []), {})
            self.assertEqual(connections, {})

    def test_scopes_to_owner_and_selected_courses(self):
        course = min(hours.INCLUSION_COURSES)
        cursor = MagicMock()
        cursor.fetchall.return_value = [(course, 'C1', '1.00', None), (course, 'C2', '0.25', None)]
        connection = MagicMock()
        connection.cursor.return_value.__enter__.return_value = cursor
        with patch.object(hours, 'connections', {'enrolment': connection}):
            self.assertEqual(sum(hours.accepted_activity_seconds(12, [course, 'OTHER']).values()), 4500)
        cursor.execute.assert_called_once_with(hours.HOURS_SQL, [12, sorted([course, 'OTHER'])])

    def test_repeated_reads_do_not_add_seconds(self):
        rows = [('FREE', 'C1', '38.14', None)]
        self.assertEqual(hours.activity_seconds(rows), hours.activity_seconds(rows))
        self.assertEqual(sum(hours.activity_seconds(rows).values()), 137304)

    def test_repeated_progress_identity_fails_closed(self):
        with self.assertRaises(DatabaseError):
            hours.activity_seconds([('FREE', 'C1', '1.00', None), ('FREE', 'C1', '1.00', None)])

    def test_distinct_components_are_counted_once(self):
        self.assertEqual(hours.activity_seconds([
            ('FREE', 'C1', '1.25', None), ('FREE', 'C2', '0.00', None),
        ]), {('FREE', 'C1'): 4500, ('FREE', 'C2'): 0})

    def test_negative_or_inexact_hours_fail_closed(self):
        with self.assertRaises(DatabaseError):
            hours.activity_seconds([('FREE', 'C1', '-1.00', None)])
        with self.assertRaises(DatabaseError):
            hours.activity_seconds([('FREE', 'C1', '0.0001', None)])

    def test_historical_seconds_replace_authored_awards_including_zero(self):
        self.assertEqual(hours.activity_seconds([
            ('FREE', 'C1', '10.00', 17590),
            ('FREE', 'C2', '1.00', 0),
            ('OTHER', 'C3', '0.25', None),
            ('FREE', 'C4', None, 30),
        ]), {('FREE', 'C1'): 17590, ('FREE', 'C2'): 0,
             ('OTHER', 'C3'): 900, ('FREE', 'C4'): 30})

    def test_invalid_historical_seconds_fail_closed(self):
        for value in (-1, 1.5, '10', True):
            with self.subTest(value=value), self.assertRaises(DatabaseError):
                hours.activity_seconds([('FREE', 'C1', '1.00', value)])

    def test_repeated_historical_identity_is_not_double_counted(self):
        with self.assertRaises(DatabaseError):
            hours.activity_seconds([('FREE', 'C1', '1.00', 10)] * 2)


@unittest.skipUnless(os.environ.get('RUN_MY_LEARNING_READ_ONLY_TESTS') == '1',
                     'requires explicit read-only Development opt-in')
class FreeCourseHoursSQLTests(unittest.TestCase):
    def setUp(self):
        from scripts.verify_inclusion_canonical_targets import connect_development
        self.connection = connect_development()
        self.addCleanup(self.connection.close)
        self.addCleanup(self.connection.rollback)

    def test_real_development_independent_actual_baseline(self):
        total = self.connection.execute('''SELECT coalesce(sum(component.expected_otjh),0)
          FROM "Learner".learner_free_course_progress progress
          JOIN "Learner".learners learner ON learner.id=progress.learner_id
          JOIN "Learner".learner_free_courses assignment
            ON assignment.learner_id=progress.learner_id
           AND assignment.free_course_ref=progress.free_course_ref
          JOIN curriculum.free_programme_components component
            ON component.id=progress.component_ref AND component.deleted_at IS NULL
          JOIN curriculum.free_course_weeks week
            ON week.id=component.free_module_id AND week.course_id=progress.free_course_ref
           AND week.deleted_at IS NULL AND week.status='active'
          JOIN curriculum.free_courses course ON course.id=week.course_id AND course.status='active'
          WHERE progress.is_completed IS TRUE AND progress.status='active'
            AND progress.deleted_at IS NULL''').fetchone()[0]
        self.assertEqual(str(total), '56.57')
        self.assertNotIn('learner_progress_entries', hours.HOURS_SQL)
        self.assertNotIn('learner_free_course_activity_entries', hours.HOURS_SQL)

    def synthetic(self, *, completed=True, enrolled=True, duplicate_enrollment=False,
                  deleted=False, owner=12, course='FREE', expected='0.25',
                  archived_component=False, inactive_week=False, archived_course=False,
                  historical=None, inactive_progress=False):
        from psycopg.types.json import Jsonb
        tables = [
            ('"Learner".learner_free_course_progress', [{
                'learner_id': owner, 'free_course_ref': 'FREE', 'component_ref': 'C1',
                'is_completed': completed, 'status': 'inactive' if inactive_progress else 'active',
                'historical_actual_seconds': historical,
                'deleted_at': '2026-01-01T00:00:00Z' if deleted else None}]),
            ('"Learner".learners', [{'id': 12}]),
            ('curriculum.free_programme_components', [{
                'id': 'C1', 'free_module_id': 'W1', 'expected_otjh': expected,
                'deleted_at': '2026-01-01T00:00:00Z' if archived_component else None}]),
            ('curriculum.free_course_weeks', [{
                'id': 'W1', 'course_id': course,
                'status': 'inactive' if inactive_week else 'active', 'deleted_at': None}]),
            ('curriculum.free_courses', [{
                'id': 'FREE', 'status': 'inactive' if archived_course else 'active'}]),
            ('"Learner".learner_free_courses', [
                {'id': i, 'learner_id': 12, 'free_course_ref': 'FREE'}
                for i in range(1, 3 if duplicate_enrollment else 2)
            ] if enrolled else []),
        ]
        sql = hours.HOURS_SQL
        ctes, params = [], []
        for index, (table, rows) in enumerate(sorted(tables, key=lambda item: -len(item[0]))):
            alias = f'fixture_{index}'
            sql = sql.replace(table, alias)
            ctes.append(f'{alias} AS (SELECT * FROM jsonb_populate_recordset(NULL::{table},%s::jsonb))')
            params.append(Jsonb(rows))
        return self.connection.execute('WITH ' + ','.join(ctes) + ' ' + sql, params + [12, ['FREE']]).fetchall()

    def test_canonical_identity_keeps_consumer_eligibility_filters(self):
        self.assertEqual(hours.activity_seconds(self.synthetic()), {('FREE', 'C1'): 900})
        self.assertEqual(self.synthetic(deleted=True), [])
        self.assertEqual(self.synthetic(enrolled=False), [])
        self.assertEqual(self.synthetic(completed=False), [])

    def test_historical_seconds_follow_the_same_eligibility_rules(self):
        self.assertEqual(hours.activity_seconds(self.synthetic(historical=17590)),
                         {('FREE', 'C1'): 17590})
        self.assertEqual(hours.activity_seconds(self.synthetic(historical=0)),
                         {('FREE', 'C1'): 0})
        for options in ({'completed': False}, {'deleted': True}, {'inactive_progress': True},
                        {'enrolled': False}, {'owner': 13}):
            self.assertEqual(self.synthetic(historical=17590, **options), [])

    def test_current_attempt_identity_constraint_preserves_legacy_and_canonical_paths(self):
        definitions = self.connection.execute("SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conrelid='\"Learner\".subject_activity_attempts'::regclass AND conname='subject_attempt_identity_required'").fetchone()
        self.assertIsNotNone(definitions)
        self.assertIn('source_activity_fk IS NOT NULL', definitions[0])
        self.assertIn('free_component_ref IS NOT NULL', definitions[0])
        self.assertIn('source_activity_snapshot IS NOT NULL', definitions[0])

    def test_duplicate_assignment_fails_closed(self):
        with self.assertRaises(DatabaseError):
            hours.activity_seconds(self.synthetic(duplicate_enrollment=True))

    def test_ineligible_lineage_is_excluded(self):
        for options in [{'completed': False}, {'enrolled': False}, {'deleted': True},
                        {'owner': 13}, {'course': 'OTHER'}, {'archived_component': True},
                        {'inactive_week': True}, {'archived_course': True}]:
            with self.subTest(options=options):
                self.assertEqual(self.synthetic(**options), [])
