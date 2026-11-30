from contextlib import nullcontext
from unittest.mock import patch

from django.test import SimpleTestCase

from . import free_course_ksbs, free_course_progress, monthly_log_sources


class Cursor:
    def __init__(self, *, exists=True, rows=()):
        self.exists = exists
        self.rows = list(rows)
        self.calls = []
        self.rowcount = 0

    def execute(self, sql, params=None):
        self.calls.append((sql, params))
        if sql.startswith('INSERT INTO'):
            self.rowcount = 1

    def fetchone(self):
        return (free_course_ksbs.RELATION if self.exists else None,)

    def fetchall(self):
        return self.rows


class FreeCourseKsbProjectionTests(SimpleTestCase):
    def test_pre_schema_window_is_a_safe_noop_for_projection(self):
        cursor = Cursor(exists=False)
        self.assertEqual(free_course_ksbs.project_configured_evidence(
            7, 'component-1', 'course-1', cursor=cursor,
        ), 0)
        self.assertEqual(len(cursor.calls), 1)

    def test_configured_projection_is_owned_completed_active_and_idempotent(self):
        cursor = Cursor()
        self.assertEqual(free_course_ksbs.project_configured_evidence(
            7, 'component-1', 'course-1', cursor=cursor,
        ), 1)
        sql, params = cursor.calls[1]
        self.assertEqual(params, [7, 'component-1', 'course-1'])
        for invariant in (
            'curriculum.ksb_free_course_mappings',
            "mapping.status='active'",
            "progress.status='active'",
            'progress.deleted_at IS NULL',
            'progress.is_completed IS TRUE',
            'ON CONFLICT (free_course_progress_id,evidence_key) DO NOTHING',
        ):
            self.assertIn(invariant, sql)
        self.assertNotIn('ksb_component_mappings', sql)

    def test_course_achievement_preserves_evidence_and_deduplicates_definitions(self):
        cursor = Cursor(rows=[
            ('course-1', 10, 'K1', 'Knowledge', 3, 2),
            ('course-1', None, 'K-old', 'Unresolved history', 1, 0),
            ('course-2', 11, 'S1', 'Skill', 1, 1),
        ])
        result = free_course_ksbs.achievements_by_course(
            7, ['course-1', 'course-2'], cursor=cursor,
        )
        self.assertEqual(result['course-1']['evidenceCount'], 4)
        self.assertEqual(result['course-1']['achievedEvidenceCount'], 2)
        self.assertEqual(result['course-1']['achievedDefinitionCount'], 1)
        self.assertFalse(result['course-1']['definitions'][1]['resolved'])
        self.assertEqual(result['course-2']['achievedDefinitionCount'], 1)
        sql, params = cursor.calls[1]
        self.assertEqual(params, [7, ['course-1', 'course-2']])
        self.assertIn('progress.learner_id=%s', sql)
        self.assertIn('progress.free_course_ref=ANY(%s)', sql)
        self.assertIn("evidence.mapping_status='verified'", sql)
        self.assertIn('evidence.is_excluded IS FALSE', sql)

    def test_completion_projects_on_first_save_and_retry(self):
        with patch.object(free_course_progress.transaction, 'atomic', return_value=nullcontext()), \
             patch.object(free_course_progress, 'save_activity_state', return_value=True), \
             patch('learner_api.free_course_ksbs.project_configured_evidence') as project:
            self.assertTrue(free_course_progress.save_completion(
                7, 'component-1', 'course-1', '2026-11-29T12:00:00Z',
            ))
        project.assert_called_once_with(7, 'component-1', 'course-1')

    def test_withdrawn_completion_does_not_project(self):
        with patch.object(free_course_progress.transaction, 'atomic', return_value=nullcontext()), \
             patch.object(free_course_progress, 'save_activity_state', return_value=False), \
             patch('learner_api.free_course_ksbs.project_configured_evidence') as project:
            self.assertFalse(free_course_progress.save_completion(
                7, 'component-1', 'course-1', '2026-11-29T12:00:00Z',
            ))
        project.assert_not_called()

    def test_main_monthly_log_source_excludes_legacy_free_course_rows(self):
        with patch.object(monthly_log_sources, 'query', return_value=[]) as read:
            self.assertEqual(monthly_log_sources._progress({'id': 7}), [])
        sql, params = read.call_args.args
        self.assertEqual(params, [7])
        self.assertIn('p.free_course_ref IS NULL', sql)
        self.assertIn('p.free_component_ref IS NULL', sql)

