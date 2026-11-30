"""Pixel boundary tests, independent of downloaded models and real faces."""
import unittest
from unittest.mock import Mock

import cv2
import numpy as np

from .tutor_video_vision import CameraTracker, PrivacyReview, crop, geometry, shared_layout


class TutorVideoVisionTests(unittest.TestCase):
    def frame(self):
        frame = np.zeros((540, 960, 3), dtype=np.uint8)
        x, y, w, h = geometry(960, 540)['screen']
        frame[y:y+h, x:x+w] = 220
        # A distinctive learner image in the right strip must never be copied.
        x, y, w, h = geometry(960, 540)['cameras'][3]
        frame[y:y+h, x:x+w] = (10, 120, 240)
        return frame

    def tracker(self):
        tracker = CameraTracker.__new__(CameraTracker)
        tracker.cv, tracker.np = cv2, np
        tracker.width, tracker.height = 960, 540
        tracker.background = np.full((540, 960, 3), (39, 24, 16), dtype=np.uint8)
        tracker.layout = geometry(960, 540)
        tracker.stats = dict.fromkeys(('camera_frames', 'camera_hidden_frames', 'screen_frames', 'unshared_frames'), 0)
        tracker.last_slot = tracker.last_signature = None
        tracker.locate = Mock(return_value=None)
        return tracker

    def test_unknown_gallery_becomes_an_audio_slate_without_source_pixels(self):
        frame = np.full((540, 960, 3), (10, 120, 240), np.uint8)
        tracker = self.tracker()
        output = tracker.compose(frame, None, '', 0, camera_enabled=False)
        self.assertFalse(np.any(np.all(output == (10, 120, 240), axis=2)))
        self.assertEqual(tracker.stats['unshared_frames'], 1)
        tracker.locate.assert_not_called()

    def test_screen_only_excludes_every_right_strip_pixel(self):
        tracker, frame = self.tracker(), self.frame()
        self.assertTrue(shared_layout(frame, tracker.layout))
        output = tracker.compose(frame, None, '', 0, camera_enabled=False)
        self.assertTrue(np.all(output == 220))
        tracker.locate.assert_not_called()

    def test_missing_camera_match_retains_screen_and_neutral_panel(self):
        tracker, frame = self.tracker(), self.frame()
        output = tracker.compose(frame, 'tutor', 'Example Tutor', 0, camera_enabled=True)
        self.assertTrue(np.array_equal(crop(output, tracker.layout['screen']), crop(frame, tracker.layout['screen'])))
        self.assertFalse(np.any(np.all(output == (10, 120, 240), axis=2)))
        self.assertEqual(tracker.stats['camera_hidden_frames'], 1)

    def test_only_the_verified_camera_is_copied_and_labels_are_excluded(self):
        tracker, frame = self.tracker(), self.frame()
        tracker.locate.return_value = 0
        x, y, w, h = tracker.layout['cameras'][0]
        frame[y:y+h, x:x+w] = (50, 100, 150)
        for rect in tracker.layout['labels']:
            x, y, w, h = rect
            frame[y:y+h, x:x+w] = (200, 50, 100)
        output = tracker.compose(frame, 'tutor', 'Example Tutor', 0, camera_enabled=True)
        self.assertTrue(np.any(np.all(output == (50, 100, 150), axis=2)))
        self.assertFalse(np.any(np.all(output == (200, 50, 100), axis=2)))
        self.assertFalse(np.any(np.all(output == (10, 120, 240), axis=2)))

    def test_unapproved_size_requires_review(self):
        with self.assertRaises(PrivacyReview):
            geometry(1280, 1024)

    def test_next_frame_cannot_retain_a_previous_camera_or_change_returned_pixels(self):
        tracker,frame=self.tracker(),self.frame()
        tracker.locate.return_value=0
        x,y,w,h=tracker.layout['cameras'][0]
        frame[y:y+h,x:x+w]=(50,100,150)
        first=tracker.compose(frame,'tutor','Example Tutor',0,camera_enabled=True)
        retained=first.copy()
        tracker.locate.return_value=None
        second=tracker.compose(frame,'tutor','Example Tutor',1,camera_enabled=True)
        self.assertTrue(np.all(second[y:y+h,x:x+w] == (39,24,16)))
        self.assertTrue(np.array_equal(first,retained))
        self.assertFalse(np.shares_memory(first,second))
        self.assertFalse(np.any(np.all(second == (10,120,240),axis=2)))

    def test_audio_slate_text_does_not_survive_into_a_later_valid_frame(self):
        tracker=self.tracker()
        gallery=np.full((540,960,3),(10,120,240),np.uint8)
        tracker.compose(gallery,None,'',0,camera_enabled=False)
        valid=tracker.compose(self.frame(),'tutor','Example Tutor',1,camera_enabled=True)
        screen=np.zeros((540,960),dtype=bool)
        x,y,w,h=tracker.layout['screen'];screen[y:y+h,x:x+w]=True
        self.assertTrue(np.all(valid[~screen] == (39,24,16)))
