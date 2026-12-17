"""Module progress counts read a narrow component projection (no DB)."""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

from . import learner_detail, module_progress

METADATA = {'module_titles': {'M1': 'Module'},
            'weeks': [('W1', 'M1', 'Week 1', 1, 0)], 'quiz_links': {}}
ROWS = [
    ('C1', 'W1', 'M1', 'reading', 'Read', 'Body', {'uploadedFileUrl': 'https://x/a.pdf'}, None,
     0, None, False, None, False),
    # A video kept only by its resource URL, and one with nothing left: dropped.
    ('C2', 'W1', 'M1', 'video', 'Watch', '', {'resourceUrl': 'https://x/b'}, None,
     1, None, False, None, False),
    ('C3', 'W1', 'M1', 'video', 'Gone', '', {}, None, 2, None, False, None, False),
]


def _resolve(**options):
    cursor = MagicMock()
    cursor.fetchall.side_effect = [list(ROWS)] + [[] for _ in range(10)]
    connection = MagicMock()
    connection.cursor.return_value.__enter__.return_value = cursor
    with patch.object(learner_detail, 'connections', {'enrolment': connection}):
        _, _, components = learner_detail._resolve_from_master(
            [], [], [], assigned_modules=[{'moduleId': 'M1'}], resolved_metadata=METADATA,
            compact=True, routing_only=True, live_session_ids=False, strict=True, **options)
    statement = next(call.args[0] for call in cursor.execute.call_args_list
                     if 'FROM curriculum.components' in call.args[0])
    return components, statement


class ProgressCountsProjectionTests(SimpleTestCase):
    def test_counts_projection_omits_display_bodies_and_ksb_rows(self):
        _, sql = _resolve(progress_counts=True)
        self.assertIn("'' AS description", sql)
        self.assertIn('NULL AS ksb_mappings', sql)
        self.assertNotIn('ksb_component_mappings', sql)
        self.assertNotIn('_pointLegacySettings', sql)
        for key in ('legacySettings', 'componentFiles', 'reflectionPrompt', 'assignmentBrief',
                    'teamsAttendees', 'uploadedFileName'):
            self.assertIn(f"'{key}'", sql.split('THEN settings_json::jsonb - ARRAY[', 1)[1].split(']', 1)[0])
        # Keys the count reads stay: URLs, source type, quiz and live identities.
        omitted = sql.split('THEN settings_json::jsonb - ARRAY[', 1)[1].split(']', 1)[0]
        for key in ('videoUrl', 'embedCode', 'resourceUrl', 'uploadedFileUrl', 'podcastUrl',
                    'uploadSource', 'powerpointSource', 'linkedQuizId', 'teamsLiveSessionId',
                    'sessionDate', 'recordingSeriesId', 'durationMinutes'):
            self.assertNotIn(f"'{key}'", omitted)

    def test_default_projection_is_unchanged(self):
        _, sql = _resolve()
        self.assertIn('description AS description', sql)
        self.assertIn('ksb_component_mappings', sql)
        self.assertIn('_pointLegacySettings', sql)
        self.assertNotIn("'legacySettings'", sql.split('THEN settings_json::jsonb - ARRAY[', 1)[1].split(']', 1)[0])

    def test_counts_projection_keeps_the_same_components(self):
        def identity(rows):
            return [(row['componentId'], row['moduleId'], row['type'], row['isQuiz']) for row in rows]
        full, _ = _resolve()
        narrow, _ = _resolve(progress_counts=True)
        self.assertEqual(identity(narrow), identity(full))
        self.assertEqual([row['componentId'] for row in narrow], ['C1', 'C2'])

    def test_only_canonical_module_progress_requests_the_counts_projection(self):
        source = SimpleNamespace(pk=201, aptem_id=None)
        profile = SimpleNamespace(pk=101, enrolment_id=201)
        empty = ({'components': [], 'quizAttempts': []}, [], [], {})
        with patch('learner_api.canonical_learning.require_profile', return_value={'id': 101}), \
             patch('learner_api.student_activity_access.student_activity_available', return_value=False), \
             patch('learner_api.live_session_progress.read_live_credits', return_value=[]), \
             patch('learner_api.attendance_learning.with_learning_requirements', side_effect=lambda s, c, **k: c), \
             patch.object(module_progress, 'read_native_progress', return_value=empty) as read:
            module_progress.canonical_module_progress(source, profile)
            self.assertIs(read.call_args.kwargs.get('counts_only'), True)
            module_progress.canonical_module_facts(source, profile)
            self.assertNotIn('counts_only', read.call_args.kwargs)

    def test_read_native_progress_forwards_the_flag(self):
        seen = []

        def resolve(*args, **kwargs):
            seen.append(kwargs.get('progress_counts'))
            raise RuntimeError('stop after the reader options')
        source = SimpleNamespace(pk=201, _canonical_training_plan=True)
        with patch('learner_api.learning_plan.effective_training_plan', return_value=[{'moduleId': 'M1'}]), \
             patch('learner_api.mappers.get_training_plan', return_value=None), \
             patch('learner_api.mappers.flatten_training_plan', return_value=([], [], [])), \
             patch.object(learner_detail, '_resolve_from_master', side_effect=resolve):
            for flag in (True, False):
                with self.assertRaises(RuntimeError):
                    module_progress.read_native_progress(source, SimpleNamespace(pk=101), counts_only=flag)
        self.assertEqual(seen, [True, None])
