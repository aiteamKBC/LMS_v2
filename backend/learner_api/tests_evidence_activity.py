"""Exercise the library's read against isolated, synthetic activity attempts."""
import inspect
import json
import sqlite3
from unittest.mock import MagicMock, patch

from django.test import RequestFactory, SimpleTestCase

from . import evidence


class EvidenceActivityTests(SimpleTestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.executescript("""
            attach database ':memory:' as Learner;
            attach database ':memory:' as curriculum;
            create table Learner.learners (id, enrolment_id, learner_type);
            create table Learner.evidence_files
                (id, learner_profile_id, learner_kind, component_ref, section_ref, uploaded_at, status);
            create table curriculum.components
                (id, module_catalogue_id, week_id, type, tutor_validation_required,
                 coach_validation_required);
            create table Learner.learner_progress_entries
                (id integer primary key, learner_id, component_ref, module_ref, week_ref,
                 kind, passed, started_at, submitted_at, time_taken, deleted_at);
            insert into Learner.learners values (70, 17, 'apprenticeship'), (17, 70, 'commercial');
            insert into curriculum.components values ('r', 'm', 'w', 'reading', false, false);
            insert into Learner.evidence_files values
                ('first', 70, 'apprenticeship', 'r', 'r', 2, 'approved'),
                ('later', 70, 'apprenticeship', 'r', 'r', 6, 'approved'),
                ('other', 17, 'commercial', 'r', 'r', 2, 'approved');
        """)

    def attempts(self, *rows):
        self.db.executemany("""insert into Learner.learner_progress_entries
            (learner_id, component_ref, module_ref, week_ref, kind, passed, submitted_at, time_taken)
            values (?, 'r', 'm', 'w', ?, ?, ?, ?)""", rows)

    def lookup(self, kind='apprenticeship', learner_id=17):
        # SQLite returns integers for booleans. Match the PostgreSQL cursor at this boundary.
        cursor = MagicMock()
        cursor.db.vendor = 'sqlite'

        def execute(sql, params):
            cursor.fetchall.return_value = [
                (file_id, entry_kind, None if passed is None else bool(passed), clock, bool(review))
                for file_id, entry_kind, passed, clock, review in self.db.execute(sql.replace('%s', '?'), params)
            ]

        cursor.execute.side_effect = execute
        profile = self.db.execute(
            "select id from Learner.learners where enrolment_id=? and learner_type=?", (learner_id, kind),
        ).fetchone()
        return evidence._completed_evidence_activities(cursor, kind, profile[0] if profile else None)

    def test_matches_first_finish_after_upload_without_crossing_attempts_or_owners(self):
        self.attempts((70, 'component', None, 1, '09:00'), (70, 'component', None, 4, '75:09'),
                      (70, 'component', None, 5, '02:00'), (17, 'video', None, 3, '10:00'))
        self.assertEqual(self.lookup(), {'first': {'timeTaken': '75:09', 'reviewRequired': False}})
        self.assertEqual(self.lookup('commercial', 70), {'other': {'timeTaken': '10:00', 'reviewRequired': False}})
        self.assertEqual(self.lookup('commercial', 17), {})

    def test_a_new_attempt_does_not_change_an_earlier_unfinished_upload(self):
        self.attempts((70, 'component', None, 8, '05:00'))
        self.db.execute("update Learner.learner_progress_entries set started_at=5")
        self.assertEqual(self.lookup(), {'later': {'timeTaken': '05:00', 'reviewRequired': False}})

    def test_failed_or_unresolved_attempt_cannot_borrow_a_later_pass(self):
        self.attempts((70, 'component', False, 3, '01:00'), (70, 'quiz', None, 7, '02:00'),
                      (70, 'quiz', True, 8, '03:00'))
        self.assertEqual(self.lookup(), {})

    def test_missing_clock_and_review_flags_are_independent(self):
        self.attempts((70, 'component', None, 3, ''))
        for tutor, coach, component_type in [(1, 0, 'reading'), (0, 1, 'reading'), (0, 0, 'assignment')]:
            with self.subTest(tutor=tutor, coach=coach, component_type=component_type):
                self.db.execute("""update curriculum.components set tutor_validation_required=?,
                    coach_validation_required=?, type=?""", (tutor, coach, component_type))
                self.assertEqual(self.lookup(), {'first': {'timeTaken': None, 'reviewRequired': True}})

    def test_ignores_removed_or_unrelated_progress_and_unapproved_files(self):
        self.attempts((70, 'component', None, 4, '05:00'))
        self.db.commit()
        for column in ('deleted_at', 'module_ref', 'week_ref', 'component_ref'):
            with self.subTest(column=column):
                self.db.execute(f"update Learner.learner_progress_entries set {column}='other'")
                self.assertEqual(self.lookup(), {})
                self.db.rollback()
        self.db.execute("update Learner.evidence_files set status='rejected'")
        self.assertEqual(self.lookup(), {})

    def test_only_library_requests_add_activity_and_leave_deletion_and_marking_unchanged(self):
        conn = MagicMock()
        cur = conn.cursor.return_value.__enter__.return_value
        cur.fetchall.return_value = [('first', 'example.pdf', 'application/pdf', 42, 'approved',
                                      'clean', 'r', None, None, 'r', None)]
        self.attempts((70, 'component', None, 3, '75:09'))
        activities = self.lookup()
        with patch.object(evidence, '_conn', return_value=conn), \
             patch.object(evidence, 'profile_id_for_source', return_value=70) as profile, \
             patch.object(evidence, 'ensure_evidence_tables'), \
             patch.object(evidence, '_marking_status', return_value=''), \
             patch.object(evidence, '_evidence_submissions', return_value=[]), \
             patch.object(evidence, '_completed_evidence_activities', return_value=activities) as lookup:
            def listed(params):
                response = inspect.unwrap(evidence.list_evidence)(RequestFactory().get('/', params), 'apprenticeship', 17)
                return json.loads(response.content)['results'][0]
            original = listed({})
            lookup.assert_not_called()
            self.assertNotIn('completedActivity', original)
            enriched = listed({'include_activity': '1'})
            profile.assert_called_with(cur, 'apprenticeship', 17)
            lookup.assert_called_once_with(cur, 'apprenticeship', 70)
            self.assertEqual(enriched.pop('completedActivity'), activities['first'])
            self.assertEqual(enriched, original)
            self.assertEqual(enriched['markingStatus'], '')
            self.assertTrue(enriched['canDelete'])
