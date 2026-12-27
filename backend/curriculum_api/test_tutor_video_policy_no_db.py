"""Synthetic speaker evidence only; no framework, database or network setup."""
from datetime import datetime, timezone
from types import SimpleNamespace
import unittest

from curriculum_api.tutor_video_policy import applies, binding, elect, lecturer_plan, name_key, ranges, WEIGHTS, original_representation


def people(duration=1200):
    return [
        {'id': 'teacher-one', 'name': 'Teacher One', 'role': 'presenter', 'trusted_staff': True, 'intervals': [(0, duration)]},
        {'id': 'teacher-two', 'name': 'Teacher Two', 'role': 'coorganizer', 'trusted_staff': True, 'intervals': [(0, duration)]},
        {'id': 'student', 'name': 'Learner Example', 'role': 'attendee', 'trusted_staff': False, 'intervals': [(0, duration)]},
    ]


def speech(name, start, end):
    return [{'speaker': name, 'start': tick, 'end': min(end, tick + 59.5)}
            for tick in range(start, end, 60)]


class TutorVideoPolicyTests(unittest.TestCase):
    def test_weights_are_ranking_points_not_probability(self):
        self.assertEqual(sum(WEIGHTS.values()), 100)

    def test_primary_is_actual_sustained_speaker_not_scheduled_tutor(self):
        winner, scores, reason = elect(people(), speech('Teacher Two', 0, 1200), 0, 1200)
        self.assertEqual((winner, reason), ('teacher-two', ''))
        self.assertGreaterEqual(scores[0]['score'], 95)

    def test_cover_handover_uses_recent_windows_and_preserves_timing(self):
        cues = speech('Teacher One', 0, 600) + speech('Teacher Two', 600, 1200)
        result = lecturer_plan(people(), cues, 1200)
        self.assertEqual(result['segments'], [
            {'start': 0, 'end': 600.0, 'speaker_id': 'teacher-one'},
            {'start': 600.0, 'end': 1200, 'speaker_id': 'teacher-two'},
        ])

    def test_brief_student_question_does_not_change_camera(self):
        cues = speech('Teacher One', 0, 1200) + [{'speaker': 'Learner Example', 'start': 400, 'end': 415}]
        result = lecturer_plan(people(), cues, 1200)
        self.assertEqual(result['segments'], [{'start': 0.0, 'end': 1200, 'speaker_id': 'teacher-one'}])

    def test_attendee_giving_long_presentation_is_not_promoted_to_tutor(self):
        winner, _, reason = elect(people(), speech('Learner Example', 0, 1200), 0, 1200)
        self.assertIsNone(winner)
        self.assertEqual(reason, 'no_eligible_sustained_speaker')

    def test_everyone_presenter_still_requires_a_trusted_teaching_account(self):
        roster = people()
        for row in roster:
            row['role'] = 'presenter'
        winner, _, reason = elect(roster, speech('Teacher One', 0, 1200), 0, 1200)
        self.assertEqual((winner, reason), ('teacher-one', ''))
        winner, _, _ = elect(roster, speech('Learner Example', 0, 1200), 0, 1200)
        self.assertIsNone(winner)

    def test_missing_staff_identity_is_screen_only_even_with_presenter_roles(self):
        roster = people()
        for row in roster:
            row.pop('trusted_staff')
        self.assertEqual(elect(roster, speech('Teacher One', 0, 1200), 0, 1200)[2], 'teaching_identity_unverified')

    def test_verified_cover_coach_can_teach_while_joined_as_attendee(self):
        roster = people()
        roster[1]['role'] = 'attendee'
        winner, _, reason = elect(roster, speech('Teacher Two', 0, 1200), 0, 1200)
        self.assertEqual((winner, reason), ('teacher-two', ''))

    def test_duplicate_display_names_do_not_seed_camera_identity(self):
        roster = people()
        roster[2]['name'] = 'Teacher One'
        winner, _, _ = elect(roster, speech('Teacher One', 0, 1200), 0, 1200)
        self.assertIsNone(winner)

    def test_verified_teacher_rejoins_share_speech_without_double_counting(self):
        roster = people()
        roster[0].update(email='teacher@example.invalid', intervals=[(0, 600)])
        roster.append({**roster[0], 'id': 'teacher-rejoined', 'intervals': [(550, 1200)]})
        winner, scores, reason = elect(roster, speech('Teacher One', 0, 1200), 0, 1200)
        self.assertEqual((winner, reason), ('teacher-one', ''))
        matched = [row for row in scores if row['name'] == 'Teacher One']
        self.assertEqual(len(matched), 1)
        self.assertEqual(matched[0]['attendance_seconds'], 1200)
        self.assertEqual(matched[0]['speech_seconds'], 1190)

    def test_rejoin_matching_requires_the_same_verified_mailbox_and_name(self):
        for change in ({'email': 'other@example.invalid'}, {'trusted_staff': False},
                       {'email': ''}, {'service_account': True}):
            roster = people()
            roster[0]['email'] = 'teacher@example.invalid'
            roster.append({**roster[0], 'id': 'another-identity', **change})
            with self.subTest(change=change):
                self.assertIsNone(elect(roster, speech('Teacher One', 0, 1200), 0, 1200)[0])

    def test_verified_rejoin_does_not_hide_another_person_with_the_same_name(self):
        roster = people()
        roster[0]['email'] = 'teacher@example.invalid'
        roster.append({**roster[0], 'id': 'teacher-rejoined'})
        roster[2]['name'] = 'Teacher One'
        self.assertIsNone(elect(roster, speech('Teacher One', 0, 1200), 0, 1200)[0])

    def test_ambiguous_provider_ids_are_not_repaired_by_matching_mailboxes(self):
        roster = people()
        roster[0]['email'] = 'teacher@example.invalid'
        roster.append({**roster[0]})
        self.assertEqual(elect(roster, speech('Teacher One', 0, 1200), 0, 1200)[2],
                         'ambiguous_participant_identity')

    def test_no_speaker_attribution_means_screen_only(self):
        winner, _, reason = elect(people(), speech('', 0, 1200), 0, 1200)
        self.assertIsNone(winner)
        self.assertEqual(reason, 'speaker_attribution_unavailable')

    def test_service_account_is_not_elected(self):
        roster = people()
        roster[0]['service_account'] = True
        winner, _, _ = elect(roster, speech('Teacher One', 0, 1200), 0, 1200)
        self.assertIsNone(winner)

    def test_overlapping_duplicate_cues_do_not_inflate_speaking_time(self):
        cues = speech('Teacher One', 0, 1200)
        _, original, _ = elect(people(), cues, 0, 1200)
        _, duplicated, _ = elect(people(), cues + cues, 0, 1200)
        self.assertEqual(original[0]['speech_seconds'], duplicated[0]['speech_seconds'])

    def test_nonfinite_and_negative_ranges_are_bounded(self):
        self.assertEqual(ranges([(-10, 20), (10, 30), (float('nan'), 90), (80, 110)], 0, 100), [(0, 30), (80, 100)])

    def test_activation_applies_only_to_new_tutors(self):
        policy = {'enabled': True, 'activated_at': '2026-11-29T15:00:00Z'}
        current = SimpleNamespace(target_kind='live_session', created_at=datetime(2026, 11, 29, 16, tzinfo=timezone.utc))
        self.assertTrue(applies(current, policy))
        current.target_kind = 'coach_recording'
        self.assertFalse(applies(current, policy))
        current.target_kind = 'live_session'
        current.created_at = datetime(2026, 11, 28, tzinfo=timezone.utc)
        self.assertFalse(applies(current, policy))

    def test_missing_policy_is_legacy_but_malformed_enabled_policy_blocks(self):
        asset = SimpleNamespace(target_kind='live_session', created_at=datetime.now(timezone.utc))
        self.assertFalse(applies(asset, None))
        with self.assertRaises(ValueError):
            applies(asset, {'enabled': True})

    def test_pausing_an_activated_policy_does_not_reenable_raw_upload(self):
        asset = SimpleNamespace(target_kind='live_session', created_at=datetime(2026, 11, 30, tzinfo=timezone.utc))
        self.assertTrue(applies(asset, {'enabled': False, 'activated_at': '2026-11-29T15:00:00Z'}))

    def test_coach_originals_never_adopt_new_or_prepared_tutor_media(self):
        policy = {'enabled': True, 'activated_at': '2026-11-29T15:00:00Z'}
        tutor = SimpleNamespace(target_kind='live_session', created_at=datetime(2026, 11, 29, 16, tzinfo=timezone.utc), scope={})
        self.assertFalse(original_representation(tutor, policy))
        tutor.target_kind = 'coach_recording'
        self.assertTrue(original_representation(tutor, policy))

    def test_binding_covers_microsoft_source_and_bunny_destination(self):
        asset = SimpleNamespace(pk='import', target_kind='live_session', target_id='series', component_id='artifact',
            source_url='https://graph.microsoft.com/v1.0/example/content', source_at_start='same-source',
            library_id='123', collection_id='collection-one', scope={'occurrence_id': 'occurrence'})
        original = binding(asset)
        asset.collection_id = 'collection-two'
        self.assertNotEqual(binding(asset), original)

    def test_name_matching_is_exact_after_normalization_not_fuzzy(self):
        self.assertEqual(name_key(' Teacher  One '), name_key('teacher one'))
        self.assertNotEqual(name_key('Teacher One'), name_key('Teacher Two'))


if __name__ == '__main__':
    unittest.main()
