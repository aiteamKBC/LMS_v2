"""Nine-point review assessments without reinterpreting saved scores or source data."""
from copy import deepcopy
from datetime import datetime, timezone
import os
from pathlib import Path
import re
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.db import connections
from django.test import SimpleTestCase

from . import migrated_skills_radar as radar
from .migrated_reviews import render_sections, validate_answers
from .migrated_template_sync import synchronize_locked


OLD_LEVELS = [{'value': str(n), 'label': f'Original level {n}'} for n in range(1, 6)]
VALUES = [str(n) for n in range(1, 10)]


def source(identity='synthetic-a'):
    return SimpleNamespace(source_value=identity, label=f'Programme {identity}', items=[
        {'code': 'K1', 'description': 'Explain principles'},
        {'code': 'S1', 'description': 'Apply a skill'},
        {'code': 'B1', 'description': 'Demonstrate a behaviour'},
    ])


def snapshot(section):
    return {'templateSource': {'family': 'PR_SKILLS_RADAR'}, 'sections': [section]}


def imported(maximum=5):
    return [{'value': {'competency': {'id': 11, 'name': 'Imported standard'}, 'characteristics': [{
        'id': 22, 'competenceId': 11, 'name': 'Imported question',
        'levels': [{'level': n, 'description': f'Original level {n}', 'characteristicsLevelId': n + 100}
                   for n in range(1, maximum + 1)],
        'assessments': [{'characteristicsLevelId': maximum + 100, 'assessmentType': 'User',
                         'completedDate': '2026-11-01'}],
    }]}}]


class SkillsRadarScaleTests(SimpleTestCase):
    def setUp(self):
        self.enterContext(patch.object(radar, 'read_source', side_effect=AssertionError('Unexpected source read')))
        self.enterContext(patch.object(radar, 'read_programme_source', side_effect=AssertionError('Unexpected programme read')))

    def test_all_programmes_and_ksb_kinds_use_the_enrolment_nine_levels(self):
        for identity in ('synthetic-a', 'synthetic-b'):
            with self.subTest(programme=identity):
                fields = radar.build_programme_section(source(identity))['fields']
                self.assertEqual(len(fields), 9)
                for field in fields:
                    self.assertEqual(field['options'], VALUES)
                    self.assertEqual(field['skillsRadar']['levels'], radar.PROGRAMME_LEVELS)
                    self.assertIn(identity, field['key'])
        # CI mounts frontend separately from the backend-only image.
        frontend_root = Path(os.environ.get('LMS_TEST_FRONTEND_ROOT') or Path(__file__).resolve().parents[2] / 'frontend')
        reference = (frontend_root / 'src/mocks/enrolment-console.ts').read_text(encoding='utf-8')
        entries = re.findall(r"score: (\d+), label: '([^']+)', help: '([^']+)'", reference)
        expected = [{'value': score, 'label': f'{label} — {help_text}'} for score, label, help_text in reversed(entries)]
        self.assertEqual(radar.PROGRAMME_LEVELS, expected)

    def test_imported_questions_use_nine_without_converting_the_reference_ratings(self):
        for maximum in (5, 8):
            with self.subTest(original_scale=maximum):
                data = imported(maximum)
                original = deepcopy(data)
                fields = radar.build_section(data, '2026-12-01')['fields']
                for field in fields:
                    self.assertEqual(field['options'], VALUES)
                coach = fields[1]['skillsRadar']
                self.assertEqual(coach['baseline'][0]['value'], str(maximum))
                self.assertEqual(coach['baselineLevels'][-1], {'value': str(maximum), 'label': f'Original level {maximum}'})
                self.assertEqual(data, original)

    def test_new_initialization_uses_nine_for_either_question_source(self):
        for data, programme in ((imported(), None), ([], source())):
            with self.subTest(imported=bool(data)), patch.object(radar, 'read_source', return_value=(data, None)) as read, \
                    patch.object(radar, 'read_programme_source', return_value=programme):
                result = radar.expand_snapshot(snapshot(radar.marker_section()), 42)
                read.assert_called_once_with(42)
                for field in result['sections'][0]['fields']:
                    self.assertEqual(field['options'], VALUES)

    def test_unassessed_existing_questions_upgrade_in_memory_and_are_idempotent(self):
        old = snapshot(radar.build_programme_section(source(), levels=OLD_LEVELS))
        before = deepcopy(old)
        result = radar.expand_snapshot(old, 42, answers={})
        self.assertEqual(old, before)
        for field, previous in zip(result['sections'][0]['fields'], old['sections'][0]['fields']):
            self.assertEqual(field['options'], VALUES)
            self.assertEqual(field['key'], previous['key'])
            self.assertEqual(field['skillsRadar']['question'], previous['skillsRadar']['question'])
        self.assertIs(radar.expand_snapshot(result, 42, answers={}), result)

    def test_any_saved_role_freezes_its_whole_question_but_not_other_questions(self):
        for kind in ('learner', 'coach', 'goal'):
            with self.subTest(kind=kind):
                old = snapshot(radar.build_programme_section(source(), levels=OLD_LEVELS))
                key = next(f['key'] for f in old['sections'][0]['fields'][:3] if f['skillsRadar']['kind'] == kind)
                answers = {key: '5'}
                result = radar.expand_snapshot(old, 42, answers=answers)
                self.assertEqual(result['sections'][0]['fields'][:3], old['sections'][0]['fields'][:3])
                self.assertTrue(all(f['options'] == VALUES for f in result['sections'][0]['fields'][3:]))
                self.assertEqual(answers, {key: '5'})

    def test_cleared_or_carried_assessments_keep_the_original_scale(self):
        for carried in (False, True):
            with self.subTest(carried=carried):
                old = snapshot(radar.build_programme_section(source(), levels=OLD_LEVELS))
                field = old['sections'][0]['fields'][0]
                audit = {} if carried else {field['key']: {'history': [{'value': '5'}, {'value': None}]}}
                if carried:
                    field['skillsRadar']['carriedAnswer'] = '5'
                result = radar.expand_snapshot(old, 42, answers={}, answer_audit=audit)
                self.assertEqual(result['sections'][0]['fields'][:3], old['sections'][0]['fields'][:3])

    def test_existing_imported_reference_retains_its_original_scale_on_upgrade(self):
        old = snapshot(radar.build_section(imported(), None))
        for field in old['sections'][0]['fields']:
            field['options'] = [str(n) for n in range(1, 6)]
            field['skillsRadar']['levels'] = deepcopy(OLD_LEVELS)
            field['skillsRadar'].pop('baselineLevels', None)
        result = radar.expand_snapshot(old, 42, answers={})
        coach = result['sections'][0]['fields'][1]
        self.assertEqual(coach['options'], VALUES)
        self.assertEqual(coach['skillsRadar']['baselineLevels'], OLD_LEVELS)
        self.assertEqual(coach['skillsRadar']['baseline'][0]['value'], '5')

    def test_read_only_snapshot_and_other_review_families_are_unchanged(self):
        old = snapshot(radar.build_programme_section(source(), levels=OLD_LEVELS))
        self.assertIs(radar.expand_snapshot(old, 42), old)
        for family in ('PR', 'MCM', 'PSP'):
            old['templateSource']['family'] = family
            self.assertIs(radar.expand_snapshot(old, 42, answers={}), old)

    def test_signed_or_completed_sync_never_rewrites_the_frozen_definition(self):
        for status in ('awaiting-signature', 'completed'):
            overlay = SimpleNamespace(status=status, template_snapshot=snapshot(radar.build_programme_section(source(), levels=OLD_LEVELS)))
            before = deepcopy(overlay.template_snapshot)
            with patch('coach_api.migrated_template_sync.lock_template_family', side_effect=AssertionError('Frozen review')):
                self.assertFalse(synchronize_locked(overlay, 'PR_SKILLS_RADAR', 'synthetic'))
            self.assertEqual(overlay.template_snapshot, before)

    def test_editable_sync_updates_only_this_snapshot_once_without_touching_answers(self):
        old = snapshot(radar.build_programme_section(source(), levels=OLD_LEVELS))
        template = SimpleNamespace(pk=7)
        overlay = SimpleNamespace(status='scheduled', template_snapshot=old, migrated_template_id=7,
                                  learner_id=42, answers={}, meeting_intelligence={}, save=Mock())
        with patch('coach_api.migrated_template_sync.lock_template_family'), \
                patch('coach_api.migrated_template_sync.resolve_template', return_value=template), \
                patch('coach_api.migrated_template_sync.snapshot_for', return_value=deepcopy(old)):
            self.assertTrue(synchronize_locked(overlay, 'PR_SKILLS_RADAR', 'synthetic'))
            overlay.save.assert_called_once_with(update_fields=['template_snapshot', 'updated_at'])
            self.assertFalse(synchronize_locked(overlay, 'PR_SKILLS_RADAR', 'synthetic'))
        self.assertEqual(overlay.answers, {})
        self.assertEqual(old['sections'][0]['fields'][0]['options'], ['1', '2', '3', '4', '5'])
        self.assertEqual(overlay.template_snapshot['sections'][0]['fields'][0]['options'], VALUES)

    def test_nine_validates_and_renders_for_every_role_but_zero_and_ten_do_not(self):
        data = snapshot(radar.build_programme_section(source()))
        for field in data['sections'][0]['fields']:
            answers = {field['key']: '9'}
            self.assertEqual(validate_answers(data, answers), answers)
            rendered, _ = render_sections(data, answers)
            actual = next(f for f in rendered[0]['fields'] if f['id'] == field['key'])
            self.assertEqual(actual['answer'], '9')
            self.assertEqual(actual['configuration']['options'], VALUES)
            for invalid in ('0', '10'):
                with self.assertRaises(ValueError):
                    validate_answers(data, {field['key']: invalid})
        old = snapshot(radar.build_programme_section(source(), levels=OLD_LEVELS))
        with self.assertRaises(ValueError):
            validate_answers(old, {old['sections'][0]['fields'][0]['key']: '9'})

    def test_role_boundaries_still_apply_to_the_new_values(self):
        data = snapshot(radar.build_programme_section(source()))
        for field in data['sections'][0]['fields']:
            owner = field['skillsRadar']['role']
            radar.check_role_edits(data, {}, {field['key']: '9'}, owner)
            for other in {'advisor', 'participant', 'employer'} - {owner}:
                with self.assertRaises(ValueError):
                    radar.check_role_edits(data, {}, {field['key']: '9'}, other)

    def test_previous_five_point_ratings_are_not_copied_as_nine_point_ratings(self):
        from .migrated_radar_carry_forward import carry_forward_locked
        old = SimpleNamespace(template_snapshot=snapshot(radar.build_programme_section(source(), levels=OLD_LEVELS)),
                              event_key='imported-review:previous', updated_at=datetime(2026, 12, 1, tzinfo=timezone.utc))
        old.answers = {f['key']: '5' for f in old.template_snapshot['sections'][0]['fields']}
        overlay = SimpleNamespace(status='scheduled', template_snapshot=snapshot(radar.build_programme_section(source())),
                                  answers={}, meeting_intelligence={}, save=Mock())
        with patch.object(connections['default'], 'in_atomic_block', True), \
                patch('coach_api.migrated_radar_carry_forward.previous_radar', return_value=((old, '2026-12-01'), None)):
            self.assertTrue(carry_forward_locked(overlay, {}))
        self.assertEqual(overlay.answers, {})
        self.assertIn('scales', overlay.template_snapshot['sections'][0]['radarContinuation']['message'])
