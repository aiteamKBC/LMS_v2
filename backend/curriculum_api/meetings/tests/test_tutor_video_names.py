"""Synthetic camera-name OCR cache and fallback contracts; no downloaded models."""
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock

import cv2
import numpy as np

from ...tutor_video_names import NameReader


class CameraNameReaderTests(TestCase):
    def frame(self, text='Teacher'):
        frame = np.zeros((40, 240, 3), np.uint8)
        cv2.putText(frame, text, (4, 28), cv2.FONT_HERSHEY_SIMPLEX, .6, (255, 255, 255), 1)
        return frame

    def reader(self, **kwargs):
        engine = Mock()
        engine.recognize_txt.side_effect = lambda patches: SimpleNamespace(
            txts=['Known Teacher']*len(patches), scores=[.99]*len(patches))
        return NameReader(cv2, np, engine=engine, **kwargs)

    def test_exact_pixels_reuse_recognition_without_running_the_text_detector(self):
        reader = self.reader()
        for _ in range(3):
            self.assertEqual(reader.read(self.frame(), [(0, 0, 240, 40)]), {0: 'knownteacher'})
        reader.engine.recognize_txt.assert_called_once()
        reader.engine.assert_not_called()
        self.assertEqual(reader.passes, 1)

    def test_grayscale_retry_preserves_dim_letter_strokes_and_has_a_separate_exact_cache(self):
        frame = self.frame()
        frame[20, 14] = 100  # A dim crossbar inside the already located name.
        reader = self.reader()
        def recognize(patches):
            return SimpleNamespace(txts=['Known Teacher' if np.any(patch == 155) else 'Known Teacber'
                                        for patch in patches], scores=[.99]*len(patches))
        reader.engine.recognize_txt.side_effect = recognize
        rects = [(0, 0, 240, 40)]
        self.assertEqual(reader.read(frame, rects), {0: 'knownteacber'})
        self.assertEqual(reader.read_grayscale(frame, rects), {0: 'knownteacher'})
        self.assertEqual(reader.read_grayscale(frame, rects), {0: 'knownteacher'})
        self.assertEqual(reader.engine.recognize_txt.call_count, 2)
        changed = frame.copy(); changed[20, 14] = 110
        self.assertEqual(reader.read(changed, rects), {0: 'knownteacber'})
        reader.read_grayscale(changed, rects)
        self.assertEqual(reader.engine.recognize_txt.call_count, 3)

    def test_grayscale_retry_keeps_confidence_completeness_and_cache_limits(self):
        reader = self.reader(cache_size=2)
        for text in ('Teacher', 'Student1', 'Student2'):
            reader.read_grayscale(self.frame(text), [(0, 0, 240, 40)])
        self.assertEqual(len(reader.grayscale_lines), 2)
        reader = self.reader()
        reader.engine.recognize_txt.side_effect = None
        reader.engine.recognize_txt.return_value = SimpleNamespace(txts=['Known Teacher'], scores=[.79])
        self.assertEqual(reader.read_grayscale(self.frame(), [(0, 0, 240, 40)]), {})
        reader.engine.recognize_txt.return_value = SimpleNamespace(txts=[], scores=[])
        with self.assertRaises(RuntimeError):
            reader.read_grayscale(self.frame('Other'), [(0, 0, 240, 40)])

    def test_changed_name_pixels_force_recognition_and_cache_is_bounded(self):
        reader = self.reader(cache_size=2)
        for text in ('Teacher', 'Student1', 'Student2', 'Teacher'):
            reader.read(self.frame(text), [(0, 0, 240, 40)])
        self.assertEqual(reader.engine.recognize_txt.call_count, 4)
        self.assertEqual(len(reader.lines), 2)

    def test_duplicate_lines_batch_once_and_blank_or_low_confidence_names_are_absent(self):
        reader = self.reader()
        reader.engine.recognize_txt.side_effect = None
        reader.engine.recognize_txt.return_value = SimpleNamespace(txts=['Teacher'], scores=[.79])
        self.assertEqual(reader.read(self.frame(), [(0, 0, 240, 40)]*2), {})
        self.assertEqual(len(reader.engine.recognize_txt.call_args.args[0]), 1)
        self.assertEqual(reader.read(np.zeros((40, 240, 3), np.uint8), [(0, 0, 240, 40)]), {})
        self.assertEqual(reader.engine.recognize_txt.call_count, 1)

    def test_incomplete_batch_is_an_error_instead_of_partial_identity(self):
        for result in (SimpleNamespace(txts=[], scores=[]),
                       SimpleNamespace(txts=['Teacher'], scores=[])):
            reader = self.reader()
            reader.engine.recognize_txt.side_effect = None
            reader.engine.recognize_txt.return_value = result
            with self.assertRaises(RuntimeError):
                reader.read(self.frame(), [(0, 0, 240, 40)])
            self.assertEqual(reader.lines, {})

    def test_detector_retry_maps_only_boxes_inside_one_row_and_caches_exact_input(self):
        reader = self.reader()
        reader.engine.return_value = SimpleNamespace(boxes=np.array([
            [[1, 2], [50, 2], [50, 40], [1, 40]],
            [[1, 60], [50, 60], [50, 110], [1, 110]],
            [[1, 92], [50, 92], [50, 130], [1, 130]]]),
            txts=['Teacher', 'Wrong row', 'Student'], scores=[.99, .99, .99])
        frame = np.concatenate((self.frame(), self.frame('Student')))
        rects = [(0, 0, 240, 40), (0, 40, 240, 40)]
        for _ in range(2):
            self.assertEqual(reader.detect(frame, rects), {0: 'teacher', 1: 'student'})
        reader.engine.assert_called_once()


class LecturerSamplePlanTests(TestCase):
    def test_sample_preserves_whole_recording_election_and_cover_boundaries(self):
        from ...tutor_video_policy import sample_lecturer_plan
        plan = {'primary_id': 'teacher', 'segments': [
            {'start': 0, 'end': 1800, 'speaker_id': 'teacher'},
            {'start': 1800, 'end': 3600, 'speaker_id': 'cover'}]}
        clipped = sample_lecturer_plan(plan, 1600, 600)
        self.assertEqual(clipped['primary_id'], 'teacher')
        self.assertEqual(clipped['segments'], [
            {'start': 0, 'end': 200, 'speaker_id': 'teacher'},
            {'start': 200, 'end': 600, 'speaker_id': 'cover'}])
        self.assertEqual(plan['segments'][0]['end'], 1800)
        with self.assertRaises(ValueError): sample_lecturer_plan(plan, 3500, 600)
