"""Gallery cell boundaries and name/face gates, using synthetic pixels only."""
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock

import cv2
import numpy as np

from ...tutor_video_gallery import GalleryTracker, gallery_profiles
from ...tutor_video_names import NameReader

TEACHER = (50, 100, 150)
STUDENT = (10, 120, 240)


class TutorVideoGalleryTests(TestCase):
    def fixture(self, profile_id, teacher_slot=0, width=960, height=540):
        parent = SimpleNamespace(cv=cv2, np=np, width=width, height=height, ocr=None,
            name_reader=None, detector=Mock(), recognizer=Mock(), references={},
            background=np.full((height, width, 3), (39, 24, 16), np.uint8), stats={'ocr_passes': 0})
        tracker = GalleryTracker(parent)
        profile = next(p for p in tracker.profiles if p['id'] == profile_id)
        frame = np.zeros((height, width, 3), np.uint8)
        frame[:, round(1674*width/1920):] = STUDENT
        rectangles, words = [], []
        for i, slot in enumerate(profile['slots']):
            x, y, w, h = slot['camera']
            frame[y:y+h, x:x+w] = TEACHER if i == teacher_slot else STUDENT
            x, y, w, h = slot['label']
            word = 'Teacher' if i == teacher_slot else 'Student'+str(i)
            cv2.putText(frame, word, (x+1, y+h-3), cv2.FONT_HERSHEY_SIMPLEX,
                        .36*width/960, (255, 255, 255), 1)
            rectangles.append(slot['label']); words.append(word.lower())
        reader = NameReader(cv2, np)
        patches = reader.patches(frame, rectangles)
        mapping = {reader.key(p): word for p, word in zip(patches, words)}
        engine = Mock(return_value=SimpleNamespace(boxes=None, txts=None, scores=None))
        engine.recognize_txt.side_effect = lambda patches: SimpleNamespace(
            txts=[mapping.get(reader.key(cv2.cvtColor(p, cv2.COLOR_BGR2GRAY)), '') for p in patches],
            scores=[.99]*len(patches))
        reader.engine = engine
        parent.name_reader = reader
        tracker.locate = Mock(return_value=0)
        return tracker, frame, profile

    def test_all_supported_grids_copy_only_the_verified_teacher_cell(self):
        from ...tutor_video_speaker import speaker_geometry, speaker_layout
        for profile in gallery_profiles(960, 540):
            with self.subTest(layout=profile['id']):
                tracker, frame, _ = self.fixture(profile['id'])
                self.assertFalse(speaker_layout(frame, speaker_geometry(960, 540)))
                output = tracker.compose_verified(frame, 'teacher-id', 'Teacher', 0)
                self.assertIsNotNone(output)
                self.assertFalse(np.any(np.all(output == STUDENT, axis=2)))
                self.assertTrue(np.any(np.all(output == TEACHER, axis=2)))
                tracker.locate.assert_called_once()

    def test_name_alone_cannot_copy_a_camera_and_missing_identity_does_not_probe(self):
        tracker, frame, _ = self.fixture('gallery_3_3')
        tracker.locate.return_value = None
        self.assertIsNone(tracker.compose_verified(frame, 'teacher-id', 'Teacher', 0))
        tracker.locate.reset_mock()
        self.assertIsNone(tracker.compose_verified(frame, None, '', 1))
        tracker.locate.assert_not_called()

    def test_unknown_name_or_duplicate_teacher_labels_are_ambiguous(self):
        tracker, frame, _ = self.fixture('gallery_3_3')
        self.assertIsNone(tracker.compose_verified(frame, 'unknown', 'Someone Else', 0))
        tracker.locate.assert_not_called()
        tracker.parent.name_reader.read = lambda f, rects: dict.fromkeys(range(len(rects)), 'teacher')
        tracker.selection_key = None
        self.assertIsNone(tracker.compose_verified(frame, 'teacher-id', 'Teacher', 1))

    def test_layout_switch_and_name_change_invalidate_selection_immediately(self):
        tracker, first, _ = self.fixture('gallery_2_3')
        self.assertIsNotNone(tracker.compose_verified(first, 'teacher-id', 'Teacher', 0))
        other, second, _ = self.fixture('gallery_3_3', teacher_slot=4)
        tracker.parent.name_reader = other.parent.name_reader
        output = tracker.compose_verified(second, 'teacher-id', 'Teacher', .0625)
        self.assertIsNotNone(output)
        self.assertFalse(np.any(np.all(output == STUDENT, axis=2)))
        tracker.parent.name_reader.read = lambda f, rects: {}
        changed = second.copy()
        changed[516:540] = 0
        self.assertIsNone(tracker.compose_verified(changed, 'teacher-id', 'Teacher', .125))

    def test_odd_dimensions_and_every_cell_stay_inside_the_recording(self):
        tracker, frame, profile = self.fixture('gallery_three_spanning_0', width=970, height=546)
        output = tracker.compose_verified(frame, 'teacher-id', 'Teacher', 0)
        self.assertEqual(output.shape, (546, 970, 3))
        self.assertFalse(np.any(np.all(output == STUDENT, axis=2)))
        for item in gallery_profiles(970, 546):
            for slot in item['slots']:
                for x, y, w, h in slot.values():
                    self.assertTrue(0 <= x < x+w <= 970)
                    self.assertTrue(0 <= y < y+h <= 546)

    def test_multiple_faces_are_rejected_and_models_references_are_shared(self):
        tracker, frame, _ = self.fixture('gallery_2_3')
        slot = tracker._select(frame, 'teacher')
        tracker.layout = {'cameras': [slot['camera']], 'labels': [slot['label']]}
        tracker.detector.detect.return_value = None, np.zeros((2, 15), np.float32)
        image, faces = tracker.faces(frame, 0)
        self.assertEqual(image.shape[1], 640)
        self.assertEqual(faces, [])
        self.assertIs(tracker.references, tracker.parent.references)
        self.assertIs(tracker.detector, tracker.parent.detector)
