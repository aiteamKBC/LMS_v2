"""Full-speaker pixel boundaries and guarded identity, without real people/models."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock
import cv2
import numpy as np
from . import test_tutor_video_vision as vision_tests
from ...tutor_video_speaker import SpeakerTracker, speaker_geometry, speaker_layout, satisfies_visual_receipt
from ...tutor_video_vision import CameraTracker, crop


class TutorVideoSpeakerTests(unittest.TestCase):
    def test_contrast_revision_preserves_six_rollout_edges_and_requires_a_new_render(self):
        from .tutor_video_speaker import VISUAL_REVISION, supports_visual_request
        self.assertEqual(VISUAL_REVISION, 'shared-and-verified-speaker-7')
        for revision in range(1, 6):
            self.assertTrue(supports_visual_request(f'shared-and-verified-speaker-{revision}',
                                                 'shared-and-verified-speaker-6'))
        self.assertTrue(supports_visual_request('shared-and-verified-speaker-6', VISUAL_REVISION))
        self.assertFalse(satisfies_visual_receipt(VISUAL_REVISION,
            {'visual_revision':'shared-and-verified-speaker-6'}))

    def test_confirmed_bootstrap_revision_requires_acknowledgement_and_never_reuses_an_older_render(self):
        from ...tutor_video_speaker import VISUAL_REVISION
        old = 'shared-and-verified-speaker-4'
        self.assertFalse(satisfies_visual_receipt(VISUAL_REVISION, {'visual_revision': old}))
        self.assertFalse(satisfies_visual_receipt(old, {'visual_revision': VISUAL_REVISION}))
        self.assertTrue(satisfies_visual_receipt(old, {
            'visual_revision': VISUAL_REVISION, 'requested_visual_revision': old}))

    def test_forward_receipt_requires_explicit_acknowledgement_and_cannot_satisfy_a_newer_request(self):
        older, newer = 'shared-and-verified-speaker-3', 'shared-and-verified-speaker-4'
        self.assertTrue(satisfies_visual_receipt(older, {'visual_revision':older}))
        self.assertTrue(satisfies_visual_receipt(older, {'visual_revision':newer, 'requested_visual_revision':older}))
        for requested, receipt in (
            (older, {'visual_revision':newer}),
            (older, {'visual_revision':newer, 'requested_visual_revision':'shared-and-verified-speaker-2'}),
            (newer, {'visual_revision':older, 'requested_visual_revision':newer}),
            (older, {'visual_revision':'unknown', 'requested_visual_revision':older}),
            ('unknown', {'visual_revision':'unknown'}),
        ):
            with self.subTest(requested=requested, receipt=receipt):
                self.assertFalse(satisfies_visual_receipt(requested, receipt))

    def frame(self):
        frame = np.zeros((540, 960, 3), np.uint8)
        layout = speaker_geometry(960, 540)
        x, y, w, h = layout['cameras'][0]
        frame[y:y+h, x:x+w] = (50, 100, 150)
        frame[:, x+w:] = (10, 120, 240)  # Every side participant must be excluded.
        x, y, w, h = layout['gap']; frame[y:y+h, x:x+w] = 0
        frame[526:533, 6:100] = 230  # Main participant's label, outside the crop.
        return frame

    def tracker(self):
        tracker = SpeakerTracker.__new__(SpeakerTracker)
        tracker.cv, tracker.np = cv2, np
        tracker.width, tracker.height = 960, 540
        tracker.background = np.full((540, 960, 3), (39, 24, 16), np.uint8)
        tracker.layout = speaker_geometry(960, 540)
        tracker.locate = Mock(return_value=0)
        return tracker

    def test_verified_full_speaker_excludes_side_participants_and_all_labels(self):
        frame, tracker = self.frame(), self.tracker()
        self.assertTrue(speaker_layout(frame, tracker.layout))
        output = tracker.compose_verified(frame, 'teacher', 'Known Teacher', 10)
        self.assertEqual(output.shape, frame.shape)
        camera = np.all(output == (50, 100, 150), axis=2)
        points = cv2.findNonZero(camera.astype(np.uint8))
        x, y, w, h = cv2.boundingRect(points)
        self.assertLessEqual(w, 960 * .6)
        self.assertLessEqual(h, 540 * .6)
        self.assertAlmostEqual(x + w / 2, 480, delta=1)
        self.assertAlmostEqual(y + h / 2, 270, delta=1)
        self.assertFalse(np.any(np.all(output == (10, 120, 240), axis=2)))
        self.assertTrue(np.all(output[0, 0] == (39, 24, 16)))
        tracker.locate.assert_called_once_with(frame, 'teacher', 'Known Teacher', 10)

    def test_large_speaker_is_hidden_without_known_teacher_or_name_face_agreement(self):
        tracker, frame = self.tracker(), self.frame()
        self.assertIsNone(tracker.compose_verified(frame, None, '', 0))
        tracker.locate.assert_not_called()
        tracker.locate.return_value = None
        self.assertIsNone(tracker.compose_verified(frame, 'teacher', 'Known Teacher', 1))

    def test_vertical_participant_column_keeps_the_same_main_camera_boundary(self):
        frame, tracker = self.frame(), self.tracker()
        x, y, w, h = tracker.layout['gap']
        frame[y:y+h, x:x+w] = (10, 120, 240)
        self.assertFalse(speaker_layout(frame, tracker.layout))
        x, y, w, h = tracker.layout['vertical_gap']
        frame[y:y+h, x:x+w] = 0
        self.assertTrue(speaker_layout(frame, tracker.layout))
        output = tracker.compose_verified(frame, 'teacher', 'Known Teacher', 1)
        self.assertFalse(np.any(np.all(output == (10, 120, 240), axis=2)))
        self.assertTrue(np.any(np.all(output == (50, 100, 150), axis=2)))

    def test_vertical_separator_does_not_authorize_a_gallery_with_other_names(self):
        frame, tracker = self.frame(), self.tracker()
        x, y, w, h = tracker.layout['gap']
        frame[y:y+h, x:x+w] = (10, 120, 240)
        x, y, w, h = tracker.layout['vertical_gap']
        frame[y:y+h, x:x+w] = 0
        x, y, _, _ = tracker.layout['name_remainder']
        frame[y:y+5, x:x+20] = 230
        self.assertFalse(speaker_layout(frame, tracker.layout))
        self.assertIsNone(tracker.compose_verified(frame, 'teacher', 'Known Teacher', 1))
        tracker.locate.assert_not_called()

    def four_tile_frame(self):
        frame = self.frame()
        layout = speaker_geometry(960, 540)
        left = layout['cameras'][0][2]
        frame[:, left:] = 0
        for top in (46, 278, 510, 742):
            frame[round(top/2):round((top+140)/2), left:] = (10, 120, 240)
        return frame

    def test_four_tile_column_preserves_the_main_crop_and_removes_every_participant_pixel(self):
        frame, tracker = self.four_tile_frame(), self.tracker()
        self.assertTrue(speaker_layout(frame, tracker.layout))
        for key in ('gap', 'vertical_gap'):
            self.assertTrue(np.any(crop(frame, tracker.layout[key]) != 0))
        output = tracker.compose_verified(frame, 'teacher', 'Known Teacher', 1)
        self.assertFalse(np.any(np.all(output == (10, 120, 240), axis=2)))
        self.assertTrue(np.any(np.all(output == (50, 100, 150), axis=2)))

    def test_four_tile_separator_cannot_authorize_other_names_or_inner_letterboxing(self):
        tracker = self.tracker()
        for variant in ('extra_name', 'inner_letterbox'):
            frame = self.four_tile_frame()
            if variant == 'extra_name':
                x, y, _, _ = tracker.layout['name_remainder']
                frame[y:y+5, x:x+20] = 230
            else:
                x, y, w, _ = tracker.layout['cameras'][0]
                frame[y:y+12, x:x+w] = 0
            with self.subTest(variant=variant):
                self.assertFalse(speaker_layout(frame, tracker.layout))
                self.assertIsNone(tracker.compose_verified(frame, 'teacher', 'Known Teacher', 1))
        tracker.locate.assert_not_called()

    def test_gallery_and_missing_sidebar_do_not_trigger_camera_identification(self):
        tracker = self.tracker()
        for frame in (np.zeros((540, 960, 3), np.uint8),
                      np.full((540, 960, 3), (10, 120, 240), np.uint8)):
            self.assertFalse(speaker_layout(frame, tracker.layout))
            self.assertIsNone(tracker.compose_verified(frame, 'teacher', 'Known Teacher', 0))
        tracker.locate.assert_not_called()

    def test_multiple_main_faces_are_ineligible_and_detection_is_bounded(self):
        tracker = self.tracker()
        tracker.detector = Mock()
        tracker.detector.detect.return_value = None, np.zeros((2, 15), np.float32)
        image, faces = tracker.faces(self.frame(), 0)
        self.assertEqual(image.shape[1], 640)
        self.assertEqual(faces, [])

    def test_profile_reuses_models_and_teacher_references_but_resets_slot_state(self):
        parent = SimpleNamespace(width=960, height=540, detector=object(), recognizer=object(),
            references={'teacher': [(0, object())]}, ocr=None, active='teacher', last_slot=6,
            last_signature=object(), names={6: 'teacher'}, next_names=100, next_reacquire=100)
        tracker = SpeakerTracker(parent)
        self.assertIs(tracker.references, parent.references)
        self.assertIs(tracker.detector, parent.detector)
        self.assertIsNone(tracker.last_slot)
        self.assertEqual(tracker.names, {})

    def test_parent_counts_verified_speaker_without_calling_it_an_unknown_slate(self):
        parent = vision_tests.TutorVideoVisionTests().tracker()
        parent.speaker_view = Mock()
        parent.speaker_view.compose_verified.return_value = np.full((540, 960, 3), (50, 100, 150), np.uint8)
        output = parent.compose(self.frame(), 'teacher', 'Known Teacher', 0, camera_enabled=True)
        self.assertTrue(np.all(output == (50, 100, 150)))
        self.assertEqual(parent.stats['speaker_frames'], 1)
        self.assertEqual(parent.stats['camera_frames'], 1)
        self.assertEqual(parent.stats['unshared_frames'], 0)

    def test_unmatched_speaker_keeps_audio_slate_without_source_pixels(self):
        parent = vision_tests.TutorVideoVisionTests().tracker()
        parent.speaker_view = Mock()
        parent.speaker_view.compose_verified.return_value = None
        parent.gallery_view = Mock()
        parent.gallery_view.compose_verified.return_value = None
        output = parent.compose(self.frame(), 'teacher', 'Known Teacher', 0, camera_enabled=True)
        self.assertFalse(np.any(np.all(output == (10, 120, 240), axis=2)))
        self.assertFalse(np.any(np.all(output == (50, 100, 150), axis=2)))
        self.assertEqual(parent.stats['unshared_frames'], 1)

    def test_approved_odd_size_does_not_overflow_the_camera_name_canvas(self):
        tracker = self.tracker()
        tracker.width, tracker.height = 970, 546
        tracker.layout = speaker_geometry(970, 546)
        tracker.ocr = Mock(return_value=SimpleNamespace(boxes=None, txts=None))
        tracker.stats = {'ocr_passes': 0}
        self.assertEqual(CameraTracker.read_names(tracker, np.zeros((546, 970, 3), np.uint8)), {})
        self.assertEqual(tracker.stats['ocr_passes'], 0)  # Blank name bands need no OCR.
        tracker.ocr.assert_not_called()
