"""Exercise lazy imports at their real runtime boundaries without external IO."""
import copy
import ast
import importlib.util
import inspect
import json
from pathlib import Path
from collections import defaultdict
from contextlib import nullcontext
from datetime import datetime
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from django.http import JsonResponse
from curriculum_api.meetings.api.results import curriculum_teams_meeting_artifacts


class RuntimeImportAuditTests(TestCase):
    def test_local_import_targets_including_lazy_imports_exist(self):
        """Check source without executing management commands or lazy writers."""
        root = Path(__file__).resolve().parents[3]
        from curriculum_api._moved_modules import MOVED
        missing = []
        scanned = 0
        for app in ('learner_api', 'curriculum_api'):
            for path in (root / app).rglob('*.py'):
                if 'migrations' in path.parts or 'tests' in path.parts or path.name.startswith(('test', 'run_local')):
                    continue
                package = '.'.join(path.parent.relative_to(root).parts)
                scanned += 1
                tree = ast.parse(path.read_text(encoding='utf-8-sig'))
                modules = []
                for node in ast.walk(tree):
                    if isinstance(node, ast.ImportFrom):
                        module = (importlib.util.resolve_name('.' * node.level + (node.module or ''), package)
                                  if node.level else node.module)
                        modules.append((node.lineno, module))
                        if module in ('learner_api', 'curriculum_api'):
                            modules.extend((node.lineno, module + '.' + name.name) for name in node.names)
                    elif isinstance(node, ast.Import):
                        modules.extend((node.lineno, name.name) for name in node.names)
                    elif isinstance(node, ast.Call) and node.args:
                        name = getattr(node.func, 'id', getattr(node.func, 'attr', ''))
                        if name in ('import_module', '__import__') and isinstance(node.args[0], ast.Constant):
                            modules.append((node.lineno, node.args[0].value))
                for line, module in modules:
                    if not isinstance(module, str) or module.split('.')[0] not in ('learner_api', 'curriculum_api'):
                        continue
                    prefix, _, name = module.rpartition('.')
                    if prefix == 'curriculum_api' and name in MOVED:
                        module = MOVED[name]
                    target = root.joinpath(*module.split('.'))
                    if not target.with_suffix('.py').exists() and not target.is_dir():
                        missing.append((str(path.relative_to(root)), line, module))
        self.assertGreater(scanned, 100)
        self.assertEqual(missing, [])


class ArtifactImportTests(TestCase):
    def setUp(self):
        self.series = {'id': 'S', 'module_catalogue_id': 'M',
                       'organizer_email': 'synthetic@example.invalid',
                       'online_meeting_id': 'MEETING', 'join_url': 'https://example.invalid/join'}
        self.occurrence = {'id': 'O', 'live_session_id': 'S'}
        self.artifacts = [
            {'id': 'R', 'occurrence_id': 'O', 'artifact_type': 'recording', 'metadata': {}},
            {'id': 'T', 'occurrence_id': 'O', 'artifact_type': 'transcript',
             'metadata': {'lmsTranscriptTimeline': {'cues': ['synthetic']}}},
            {'id': 'OLD', 'occurrence_id': 'O', 'artifact_type': 'recording',
             'metadata': {'lmsRetainedDuplicate': {'version': 1, 'targetOccurrenceId': 'OTHER'}}},
        ]
        self.attendance = [{'id': 'A', 'occurrence_id': 'O', 'total_attendance_seconds': 600,
                            'display_name': 'Synthetic participant', 'intervals': [], 'raw_data': {}}]
        self.kw = {name: Mock(name=name) for name, p in
                   inspect.signature(curriculum_teams_meeting_artifacts).parameters.items()
                   if p.kind == p.KEYWORD_ONLY}
        for key in self.kw:
            if key.startswith('LIVE_'):
                self.kw[key] = key
        self.kw.update(JsonResponse=JsonResponse, datetime=datetime, defaultdict=defaultdict,
            clean_str=lambda x: str(x or ''), parse_json_value=lambda x, default: x or default,
            stamp_live_session_instants=lambda x: x,
            graph_timezone_iana=lambda x: 'Europe/London',
            teams_schedule_settings=lambda *a, **k: {},
            transaction=SimpleNamespace(atomic=nullcontext))
        self.kw['authoring_fetch_all'].side_effect = self.fetch
        self.kw['teams_module_session_limit'].return_value = 52
        self.kw['read_events'].return_value = []
        self.kw['off_schedule_runs'].return_value = []
        self.kw['attendance_report_rosters'].side_effect = lambda series, rows, **kw: rows
        self.kw['stored_leftover_slots'].return_value = []

    def fetch(self, table, *args):
        return copy.deepcopy({
            'LIVE_SESSIONS_TABLE': [self.series],
            'LIVE_SESSION_OCCURRENCES_TABLE': [self.occurrence],
            'LIVE_SESSION_ARTIFACTS_TABLE': self.artifacts,
            'LIVE_SESSION_ATTENDANCE_TABLE': self.attendance,
        }.get(table, []))

    def test_get_returns_recording_and_transcript_without_writes(self):
        original = copy.deepcopy((self.artifacts, self.attendance))
        response = curriculum_teams_meeting_artifacts(SimpleNamespace(method='GET'), 'S', **self.kw)
        self.assertEqual(response.status_code, 200)
        occurrence = json.loads(response.content)['occurrences'][0]
        self.assertEqual([a['id'] for a in occurrence['artifacts']], ['R', 'T'])
        self.assertNotIn('lmsTranscriptTimeline', occurrence['artifacts'][1]['metadata'])
        self.assertEqual(occurrence['attendance'], self.attendance)
        self.assertEqual((self.artifacts, self.attendance), original)
        for name in ('authoring_delete', 'authoring_upsert', 'update_authoring_rows',
                     'upsert_live_session_artifact', 'microsoft_graph_request',
                     'sync_verified_teams_attendance_reporting', 'queue_sync'):
            self.kw[name].assert_not_called()

    def test_worker_resolves_both_artifact_types_using_existing_occurrence(self):
        self.artifacts = [self.artifacts[0]]
        self.attendance = []
        self.kw['live_session_meeting_groups'].return_value = [('BASE', [self.occurrence])]
        self.kw['get_graph_settings'].return_value = {'base_url': 'https://example.invalid'}
        self.kw['collection'].side_effect = lambda request, path, base: (
            [] if path.endswith('attendanceReports') else [{'id': 'GRAPH'}])
        self.kw['completion_to_reopen'].return_value = False
        self.kw['stored_run_is_delivery'].return_value = True
        self.kw['resolve_directory_accounts'].return_value = {'resolved': 0, 'notFound': 0, 'denied': 0}
        self.kw['sync_verified_teams_attendance_reporting'].return_value = 0
        self.kw['graph_item_with_occurrence_link'].side_effect = lambda artifact, *a: artifact
        response = curriculum_teams_meeting_artifacts(
            SimpleNamespace(method='POST', session_result_worker=True), 'S', **self.kw)
        self.assertEqual(response.status_code, 200)
        saved = self.kw['upsert_live_session_artifact'].call_args_list
        self.assertEqual([c.args[1] for c in saved], ['transcript', 'recording'])
        self.assertTrue(all(c.args[0]['id'] == 'O' for c in saved))
        self.kw['authoring_delete'].assert_not_called()


class RebuildImportTests(TestCase):
    def test_non_wide_layout_keeps_existing_review_without_database_access(self):
        from curriculum_api.tutor_video_layouts import inherit_reviewed_layout
        previous = SimpleNamespace(scope={'tutor_video_receipt': {}})
        self.assertIsNone(inherit_reviewed_layout(previous, object(), 'processor'))

    def test_verified_rebuild_reaches_layout_inheritance_and_keeps_player(self):
        from curriculum_api.meetings.infrastructure import tutor_video_rebuild as rebuild
        from curriculum_api.models import CurriculumVideoImport
        from curriculum_api.meetings.infrastructure import live_recording_migration as migration
        previous = SimpleNamespace(pk='PREVIOUS', scope={'tutor_video_receipt': {'source_sha256': 'a'*64}},
            video_id='VIDEO', fingerprint='F', target_id='S', component_id='A', title='Title',
            source_url='SOURCE', source_at_start='SOURCE', library_id='LIB', collection_id='COL', save=Mock())
        replacement = SimpleNamespace(pk='NEXT', scope={})
        manager = Mock()
        manager.select_for_update.return_value.get.side_effect = [
            SimpleNamespace(scope={'enabled': True, 'task_definition': 'PROCESSOR'}), previous]
        manager.get_or_create.return_value = (replacement, True)
        with patch.object(CurriculumVideoImport, 'objects', manager), \
             patch('django.db.transaction.atomic', return_value=nullcontext()), \
             patch('curriculum_api.tutor_video_jobs.configuration', return_value={'enabled': True, 'task_definition': 'PROCESSOR'}), \
             patch.object(rebuild, 'processed_source', return_value=True), \
             patch.object(migration, 'checked_previous', return_value=previous), \
             patch('curriculum_api.tutor_video_evidence.current_recording'), \
             patch('curriculum_api.tutor_video_layouts.inherit_reviewed_layout') as inherit:
            actual = rebuild.queue_visual_upgrade(previous, expected_video_id='VIDEO',
                source_sha256='a'*64, task_definition='PROCESSOR')
        self.assertIs(actual, replacement)
        inherit.assert_called_once_with(previous, replacement, 'PROCESSOR')
        self.assertEqual(previous.video_id, 'VIDEO')
        previous.save.assert_called_once_with(update_fields=['scope', 'updated_at'])
        self.assertEqual(manager.get_or_create.call_args.kwargs['defaults']['library_id'], 'LIB')
