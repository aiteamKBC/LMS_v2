"""Pixel boundary tests, independent of downloaded models and real faces."""
import unittest
from unittest.mock import Mock, patch

import cv2
import numpy as np

from ...tutor_video_vision import (
    CameraTracker, PrivacyReview, crop, geometry, shared_layout,
    shared_content_faces_allowed, validate_shared_content_receipt,
)


class TutorVideoVisionTests(unittest.TestCase):
    def test_wide_presenter_retry_requires_an_exact_independent_read_of_the_same_name_band(self):
        from types import SimpleNamespace
        from curriculum_api.tutor_video_vision import WideShareTracker
        parent = self.tracker()
        parent.stats['ocr_passes'] = 0
        parent.name_reader = SimpleNamespace(passes=0, read=Mock(return_value={0: 'knownteacber'}),
            read_grayscale=Mock(return_value={0: 'knownteacher'}))
        tracker = WideShareTracker(parent)
        self.assertTrue(tracker.presenter_matches(self.frame(), 'Known Teacher'))
        parent.name_reader.read_grayscale.return_value = {0: 'otherteacher'}
        self.assertFalse(tracker.presenter_matches(self.frame(), 'Known Teacher'))
        parent.name_reader.read_grayscale.return_value = {}
        self.assertFalse(tracker.presenter_matches(self.frame(), 'Known Teacher'))
        self.assertFalse(tracker.presenter_matches(self.frame(), ''))

    def test_camera_name_retry_cannot_rename_another_participant_or_expand_the_bands(self):
        from types import SimpleNamespace
        tracker = self.tracker(); tracker.expected_name = 'Known Teacher'; tracker.ocr = None
        tracker.stats['ocr_passes'] = 0
        tracker.name_reader = SimpleNamespace(passes=0, read=Mock(return_value={0: 'knownteacber', 1: 'student'}),
            detect=Mock(return_value={0: 'knownteacber', 1: 'student'}),
            read_grayscale=Mock(return_value={0: 'knownteacher', 1: 'otherperson'}), engine=None)
        self.assertEqual(tracker.read_names(self.frame()), {0: 'knownteacher', 1: 'student'})
        self.assertEqual(tracker.name_reader.read_grayscale.call_args.args[1], tracker.layout['labels'])

    def test_one_transient_named_face_cannot_poison_the_later_teacher_reference(self):
        tracker = CameraTracker.__new__(CameraTracker)
        tracker.cv, tracker.np = cv2, np
        tracker.names = {0: 'knownteacher'}
        tracker.references = {}
        tracker.faces = Mock(return_value=(np.zeros((30, 30, 3), np.uint8),
                                          [np.array([0, 0, 20, 20])]))
        tracker.recognizer = Mock()
        tracker.recognizer.feature.return_value = np.ones((1, 8))
        self.assertFalse(tracker.seed(None, 'teacher', 'Known Teacher', 0))
        self.assertFalse(tracker.references.get('teacher'))
        # A short transition can contain a wrong detection. The real teacher
        # arrives much later, and must establish a fresh, consistent bootstrap.
        tracker.recognizer.feature.return_value = np.zeros((1, 8))
        tracker.recognizer.match.return_value = .1
        self.assertFalse(tracker.seed(None, 'teacher', 'Known Teacher', 2600))
        tracker.recognizer.match.return_value = .8
        self.assertTrue(tracker.seed(None, 'teacher', 'Known Teacher', 2605))
        self.assertEqual(len(tracker.references['teacher']), 1)
        self.assertTrue(np.array_equal(tracker.references['teacher'][0][1], np.zeros((1, 8))))

    def test_bootstrap_requires_separate_consistent_named_observations(self):
        tracker = CameraTracker.__new__(CameraTracker)
        tracker.cv, tracker.np = cv2, np
        tracker.names = {0: 'knownteacher'}
        tracker.references = {}
        tracker.faces = Mock(return_value=(np.zeros((30, 30, 3), np.uint8),
                                          [np.array([0, 0, 20, 20])]))
        tracker.recognizer = Mock()
        tracker.recognizer.feature.return_value = np.ones((1, 8))
        tracker.recognizer.match.return_value = .9
        self.assertFalse(tracker.seed(None, 'teacher', 'Known Teacher', 0))
        self.assertFalse(tracker.seed(None, 'teacher', 'Known Teacher', .0625))
        tracker.names = {0: 'anotherperson'}
        self.assertFalse(tracker.seed(None, 'teacher', 'Known Teacher', 5))
        tracker.names = {0: 'knownteacher'}
        self.assertFalse(tracker.seed(None, 'teacher', 'Known Teacher', 10))
        self.assertTrue(tracker.seed(None, 'teacher', 'Known Teacher', 15))

    def test_distinct_named_views_cover_head_movement_without_lowering_identity_checks(self):
        tracker = CameraTracker.__new__(CameraTracker)
        tracker.cv, tracker.np = cv2, np
        tracker.names = {0: 'knownteacher'}
        tracker.references = {}
        tracker.faces = Mock(return_value=(np.zeros((30, 30, 3), np.uint8),
                                          [np.array([0, 0, 20, 20])]))
        tracker.recognizer = Mock()
        tracker.recognizer.feature.return_value = np.ones((1, 8))
        self.assertFalse(tracker.seed(None, 'teacher', 'Known Teacher', 0))
        tracker.recognizer.match.return_value = .95
        self.assertTrue(tracker.seed(None, 'teacher', 'Known Teacher', 5))
        self.assertEqual(len(tracker.references['teacher']), 1)
        tracker.recognizer.match.return_value = .65
        for second in (10, 15, 20, 25):
            self.assertTrue(tracker.seed(None, 'teacher', 'Known Teacher', second))
        self.assertEqual(len(tracker.references['teacher']), 5)
        tracker.faces.reset_mock()
        self.assertTrue(tracker.seed(None, 'teacher', 'Known Teacher', 30))
        tracker.faces.assert_not_called()  # A full bank needs no extra inference.
        tracker.names = {0: 'someoneelse'}
        self.assertFalse(tracker.seed(None, 'teacher', 'Known Teacher', 35))

    def test_unchanged_name_cannot_promote_a_face_that_failed_identity_verification(self):
        tracker = CameraTracker.__new__(CameraTracker)
        tracker.cv, tracker.np = cv2, np
        tracker.names = {0: 'knownteacher'}
        reference = np.ones((1, 8))
        tracker.references = {'teacher': [(0, reference)]}
        tracker.faces = Mock(return_value=(np.zeros((30, 30, 3), np.uint8),
                                          [np.array([0, 0, 20, 20])]))
        tracker.recognizer = Mock()
        tracker.recognizer.feature.return_value = np.zeros((1, 8))
        tracker.recognizer.match.return_value = .4
        self.assertFalse(tracker.seed(None, 'teacher', 'Known Teacher', 10))
        self.assertEqual(len(tracker.references['teacher']), 1)
        self.assertIs(tracker.references['teacher'][0][1], reference)

    def test_named_reference_bootstrap_cannot_reopen_later_in_the_lecture(self):
        tracker = CameraTracker.__new__(CameraTracker)
        tracker.names = {0: 'knownteacher'}
        tracker.references = {'teacher': [(0, np.ones((1, 8)))]}
        tracker.faces = Mock()
        self.assertTrue(tracker.seed(None, 'teacher', 'Known Teacher', 61))
        tracker.faces.assert_not_called()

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

    def dark_deck(self):
        tracker = self.tracker()
        tracker.width, tracker.height = 1920, 1080
        tracker.layout = geometry(1920, 1080)
        tracker.background = np.full((1080, 1920, 3), (39, 24, 16), np.uint8)
        tracker.detector = Mock()
        tracker.detector.detect.return_value = (None, None)
        frame = np.zeros_like(tracker.background)
        pane = crop(frame, tracker.layout['screen'])
        pane[:] = (28, 17, 8)
        for y in range(48, 850, 55):
            cv2.putText(pane, 'Course material', (72, y), cv2.FONT_HERSHEY_SIMPLEX,
                        1.25, (235, 235, 235), 3)
        frame[125:298, 1594:] = (40, 129, 219)
        return tracker, frame

    def test_dark_slide_needs_explicit_review_and_never_copies_participant_rail(self):
        tracker, frame = self.dark_deck()
        self.assertFalse(shared_layout(frame, tracker.layout))
        tracker.compose(frame, None, '', 0, camera_enabled=False)
        self.assertEqual(tracker.stats['screen_frames'], 0)
        tracker.layout['approved_dark_slides'] = True
        out = tracker.compose(frame, 'speaker', 'Known Teacher', 1, camera_enabled=True)
        self.assertTrue(np.array_equal(out[90:986, :1592], frame[90:986, :1592]))
        self.assertTrue(np.array_equal(out[:, 1592:], tracker.background[:, 1592:]))
        self.assertEqual(tracker.stats['dark_slide_frames'], 1)
        tracker.locate.assert_called_once()

    def test_reviewed_dark_face_and_changed_frames_are_checked_even_for_audio_only(self):
        tracker, frame = self.dark_deck()
        tracker.layout['approved_dark_slides'] = True
        tracker.compose(frame, None, '', 0, camera_enabled=False)
        tracker.compose(frame, None, '', 1, camera_enabled=False)
        self.assertEqual(tracker.detector.detect.call_count, 1)
        frame[350:450, 400:500] = 198
        tracker.detector.detect.return_value = (None, [[1, 2, 3, 4]])
        tracker.compose(frame, None, '', 2, camera_enabled=False)
        self.assertEqual(tracker.detector.detect.call_count, 2)
        self.assertEqual(tracker.stats['screen_frames'], 2)
        self.assertEqual(tracker.stats['unshared_frames'], 1)

    def test_reviewed_dark_profile_rejects_unknown_geometry_and_empty_slates(self):
        from curriculum_api.tutor_video_vision import reviewed_dark_slide
        tracker, frame = self.dark_deck()
        self.assertTrue(reviewed_dark_slide(frame))
        self.assertFalse(reviewed_dark_slide(frame[::2, ::2]))
        for area in ((0, 86, 0, 1592), (988, 1080, 0, 1592), (326, 376, 1592, 1920),
                     (90, 986, 0, 40), (90, 986, 1550, 1592)):
            y, bottom, x, right = area
            changed = frame.copy()
            changed[y:bottom, x:right] = 240
            self.assertFalse(reviewed_dark_slide(changed), area)
        crop(frame, tracker.layout['screen'])[:] = (28, 17, 8)
        self.assertFalse(reviewed_dark_slide(frame))

    def test_screen_only_excludes_every_right_strip_pixel(self):
        tracker, frame = self.tracker(), self.frame()
        self.assertTrue(shared_layout(frame, tracker.layout))
        output = tracker.compose(frame, None, '', 0, camera_enabled=False)
        self.assertTrue(np.all(output == 220))
        tracker.locate.assert_not_called()

    def test_lowered_teams_share_keeps_its_bottom_and_excludes_participants(self):
        tracker = self.tracker()
        frame = np.zeros((540, 960, 3), dtype=np.uint8)
        x, y, w, h = tracker.layout['screen']
        y += 10
        frame[y:y+h, x:x+w] = 220
        for rect in tracker.layout['cameras']:
            cx, cy, cw, ch = rect
            frame[cy:cy+ch, cx:cx+cw] = (10,120,240)
        # Distinct bottom content would be lost by the previous crop.
        frame[y+h-4:y+h, :w] = (80,90,100)
        self.assertTrue(shared_layout(frame, tracker.layout))
        output = tracker.compose(frame, None, '', 0, camera_enabled=False)
        expected = cv2.resize(frame[y:y+h,:w],(960,540),interpolation=cv2.INTER_CUBIC)
        self.assertTrue(np.array_equal(output, expected))
        self.assertFalse(np.any(np.all(output == (10,120,240),axis=2)))

    def test_unrecognised_share_shift_still_hides_every_source_pixel(self):
        tracker = self.tracker()
        frame = np.full((540,960,3),(10,120,240),np.uint8)
        self.assertFalse(shared_layout(frame,tracker.layout))
        output = tracker.compose(frame,None,'',0,camera_enabled=False)
        self.assertFalse(np.any(np.all(output == (10,120,240),axis=2)))

    def tall_share(self):
        frame = np.zeros((540, 960, 3), np.uint8)
        frame[20:520, :796] = (27, 27, 27)  # Dark presenter desktop, not a black letterbox.
        frame[62:154, 797:] = (50, 100, 150)
        frame[234:280, 797:] = (10, 120, 240)
        frame[526:533, 6:100] = 230  # Permitted main label stays outside the crop.
        return frame

    def test_tall_dark_presenter_share_excludes_participants_and_preserves_aspect_ratio(self):
        tracker, frame = self.tracker(), self.tall_share()
        self.assertTrue(shared_layout(frame, tracker.layout))
        output = tracker.compose(frame, None, '', 0, camera_enabled=False)
        content = np.all(output == (27, 27, 27), axis=2)
        x, y, w, h = cv2.boundingRect(content.astype(np.uint8))
        self.assertEqual(h, 540)
        self.assertAlmostEqual(w/h, 796/500, delta=.003)
        self.assertAlmostEqual(x+w/2, 480, delta=1)
        self.assertFalse(np.any(np.all(output == (10, 120, 240), axis=2)))
        self.assertFalse(np.any(np.all(output == (50, 100, 150), axis=2)))
        tracker.locate.assert_not_called()

    def test_tall_share_keeps_only_the_face_verified_teacher_camera(self):
        tracker, frame = self.tracker(), self.tall_share()
        tracker.locate.return_value = 0
        output = tracker.compose(frame, 'teacher', 'Known Teacher', 0, camera_enabled=True)
        self.assertTrue(np.array_equal(output[20:520, :796], frame[20:520, :796]))
        self.assertTrue(np.any(np.all(output == (50, 100, 150), axis=2)))
        self.assertFalse(np.any(np.all(output == (10, 120, 240), axis=2)))
        self.assertFalse(np.any(np.all(output == (230, 230, 230), axis=2)))

    def test_tall_bounds_reject_full_speaker_letterboxing_extra_names_and_missing_camera_gap(self):
        for variant in ('letterbox', 'extra_name', 'missing_gap'):
            tracker, frame = self.tracker(), self.tall_share()
            if variant == 'letterbox':
                frame[20:34, :796] = 0
            elif variant == 'extra_name':
                frame[526:533, 180:220] = 230
            else:
                frame[162:194, 796:] = (10, 120, 240)
            with self.subTest(variant=variant):
                self.assertFalse(shared_layout(frame, tracker.layout))
                output = tracker.compose(frame, None, '', 0, camera_enabled=False)
                self.assertFalse(np.any(np.all(output == (10, 120, 240), axis=2)))
                self.assertFalse(np.any(np.all(output == (50, 100, 150), axis=2)))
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

    def wide_frame(self):
        from curriculum_api.tutor_video_vision import wide_geometry
        frame = np.zeros((540, 960, 3), np.uint8)
        layout = wide_geometry(960, 540)
        x, y, w, h = layout['screen']
        frame[y:y+h, x:x+w] = 220
        for x, y, w, h in layout['cameras']:
            frame[y:y+h, x:x+w] = (10, 120, 240)
        return frame, layout

    def test_wide_presentation_is_never_a_global_layout_fallback(self):
        tracker = self.tracker()
        frame, _ = self.wide_frame()
        self.assertFalse(shared_layout(frame, tracker.layout))
        output = tracker.compose(frame, None, '', 0, camera_enabled=False)
        self.assertFalse(np.any(np.all(output == 220, axis=2)))

    def short_column(self, count):
        frame = np.zeros((1080, 1920, 3), np.uint8)
        frame[68:1014, :1674] = 220
        first, pitch, name = (46, 232, 208) if count == 4 else (24, 186, 163)
        for index in range(count):
            y, label = first + index*pitch, name + index*pitch
            frame[y:y+138, 1676:] = (10, 120, 240) if index != count-1 else (50, 100, 150)
            frame[label:label+12, 1680:1820] = (195, 205, 215)
        return frame

    def test_short_columns_require_approval_complete_rail_and_unambiguous_bounds(self):
        for count in (4, 5):
            layout = geometry(1920, 1080)
            frame = self.short_column(count)
            self.assertFalse(shared_layout(frame, layout))
            layout['approved_wide_share'] = True
            self.assertTrue(shared_layout(frame, layout))
            for band, value in ((slice(203, 225) if count == 4 else slice(159, 181), 0),
                                (slice(263, 275) if count == 4 else slice(195, 207), 180),
                                (slice(939, 972), 180)):
                changed = frame.copy()
                changed[band, 1676:] = value
                self.assertFalse(shared_layout(changed, layout))
            frame[1030:1040, 400:500] = 250
            self.assertFalse(shared_layout(frame, layout))

    def test_changing_columns_forget_camera_slot_and_never_copy_names_or_neighbours(self):
        from curriculum_api.tutor_video_vision import WideShareTracker
        tracker = self.tracker()
        tracker.width, tracker.height = 1920, 1080
        tracker.layout = dict(geometry(1920, 1080), approved_wide_share=True)
        tracker.background = np.zeros((1080, 1920, 3), np.uint8)
        del tracker.locate  # Exercise the new view, not the standard view stub.
        with patch.object(WideShareTracker, 'presenter_matches', return_value=True), \
                patch.object(WideShareTracker, 'content_without_faces', return_value=True), \
                patch.object(WideShareTracker, 'locate', autospec=True) as locate:
            for count in (4, 5, 4):
                frame = self.short_column(count)
                locate.return_value = count-1
                output = tracker.compose(frame, 'teacher', 'Known Teacher', 0, camera_enabled=True)
                view = tracker.wide_view
                self.assertEqual(len(view.layout['cameras']), count)
                self.assertIsNone(view.last_slot)
                self.assertEqual(view.names, {})
                self.assertTrue(np.all(output[68:1014, :1674] == 220))
                self.assertTrue(np.all(crop(output, view.layout['cameras'][0]) == (50, 100, 150)))
                self.assertFalse(np.any(np.all(output[:, 1676:] == (10, 120, 240), axis=2)))
                self.assertFalse(np.any(np.all(output[:, 1676:] == (195, 205, 215), axis=2)))
                view.last_slot, view.names = count-1, {count-1: 'knownteacher'}

    def full_column(self, count):
        frame = np.zeros((1080, 1920, 3), np.uint8)
        frame[68:1014, :1674] = 220
        first, pitch, name = (94, 326, 302) if count == 3 else (66, 270, 246)
        for i in range(count):
            y, label = first + pitch*i, name + pitch*i
            frame[y:y+138, 1676:] = (50, 100, 150) if i == count-1 else (10, 120, 240)
            frame[label:label+12, 1680:1820] = (195, 205, 215)
        return frame

    def test_full_height_columns_need_all_gaps_and_labels_even_when_approved(self):
        for count, first, name in ((3, 94, 302), (4, 66, 246)):
            frame = self.full_column(count)
            layout = geometry(1920, 1080)
            self.assertFalse(shared_layout(frame, layout))
            layout['approved_wide_share'] = True
            self.assertTrue(shared_layout(frame, layout))
            for y, colour in ((first-15, 220), (first+142, 220), (name, 0)):
                damaged = frame.copy()
                damaged[y:y+12, 1676:] = colour
                self.assertFalse(shared_layout(damaged, layout))
            frame[1030:1040, 400:500] = 230
            self.assertFalse(shared_layout(frame, layout))

    def test_single_wide_rail_uses_its_own_label_and_never_seven_slots(self):
        from curriculum_api.tutor_video_vision import _wide_layout
        frame = self.full_column(3)
        frame[324:, 1676:] = 0
        self.assertFalse(shared_layout(frame, geometry(1920, 1080)))
        layout = _wide_layout(frame)
        self.assertEqual(layout['labels'], [(1676, 296, 242, 26)])
        self.assertEqual(layout['cameras'], [(1676, 98, 242, 132)])
        self.assertTrue(np.all(crop(frame, layout['cameras'][0]) == (10, 120, 240)))
        frame[296:322, 1676:] = 0
        self.assertIsNone(_wide_layout(frame))

    def test_four_cells_with_new_spacing_require_fresh_verification(self):
        from curriculum_api.tutor_video_vision import WideShareTracker
        tracker = self.tracker()
        tracker.width, tracker.height = 1920, 1080
        tracker.layout = dict(geometry(1920, 1080), approved_wide_share=True)
        tracker.background = np.zeros((1080, 1920, 3), np.uint8)
        del tracker.locate
        with patch.object(WideShareTracker, 'presenter_matches', return_value=True), \
                patch.object(WideShareTracker, 'content_without_faces', return_value=True), \
                patch.object(WideShareTracker, 'locate', autospec=True) as locate:
            single = self.full_column(3)
            single[324:, 1676:] = 0
            single[94:232, 1676:] = (50, 100, 150)
            for frame, count, start, label in ((single, 1, 98, 296),
                                               (self.short_column(4), 4, 50, 203),
                                               (self.full_column(4), 4, 70, 240),
                                               (self.full_column(3), 3, 98, 296)):
                locate.return_value = count - 1
                output = tracker.compose(frame, 'teacher', 'Known Teacher', 1, camera_enabled=True)
                view = tracker.wide_view
                self.assertIsNone(view.last_slot)
                self.assertEqual(view.names, {})
                self.assertEqual(view.layout['labels'][0][1], label)
                self.assertTrue(np.all(output[start:start+132, 1676:1918] == (50, 100, 150)))
                self.assertEqual(np.count_nonzero(output[:, 1674:]), 132*242*3)
                view.last_slot, view.names = 0, {0: 'knownteacher'}

    def test_source_approved_wide_share_copies_only_content_and_verified_teacher_cell(self):
        tracker = self.tracker()
        tracker.layout['approved_wide_share'] = True
        frame, layout = self.wide_frame()
        x, y, w, h = layout['cameras'][2]
        frame[y:y+h, x:x+w] = (50, 100, 150)
        x, y, w, h = layout['labels'][2]
        frame[y:y+8, x:x+w] = (200, 50, 100)
        from types import SimpleNamespace
        tracker.wide_view = SimpleNamespace(layout=layout, locate=Mock(return_value=2),
            presenter_matches=Mock(return_value=True), content_without_faces=Mock(return_value=True))
        self.assertTrue(shared_layout(frame, tracker.layout))
        output = tracker.compose(frame, 'teacher', 'Known Teacher', 0, camera_enabled=True)
        self.assertTrue(np.array_equal(crop(output, layout['screen']), crop(frame, layout['screen'])))
        self.assertTrue(np.any(np.all(output == (50, 100, 150), axis=2)))
        self.assertFalse(np.any(np.all(output == (10, 120, 240), axis=2)))
        self.assertFalse(np.any(np.all(output == (200, 50, 100), axis=2)))
        tracker.locate.assert_not_called()
        self.assertEqual(tracker.stats['camera_frames'], 1)

    def test_wide_approval_still_rejects_a_speaker_name_footer_or_changed_bounds(self):
        for changed in ('footer', 'top'):
            tracker = self.tracker()
            tracker.layout['approved_wide_share'] = True
            frame, _ = self.wide_frame()
            if changed == 'footer':
                frame[518:523, 180:220] = 230
            else:
                frame[0:25, :837] = 220
            self.assertFalse(shared_layout(frame, tracker.layout))
            output = tracker.compose(frame, None, '', 0, camera_enabled=False)
            self.assertFalse(np.any(np.all(output == (10, 120, 240), axis=2)))

    def test_wide_share_with_a_different_presenter_never_exposes_main_pixels(self):
        tracker = self.tracker()
        tracker.layout['approved_wide_share'] = True
        frame, layout = self.wide_frame()
        from types import SimpleNamespace
        tracker.wide_view = SimpleNamespace(layout=layout, locate=Mock(), presenter_matches=Mock(return_value=False))
        # Independent speaker/gallery paths remain guarded by their own tests.
        tracker.speaker_view = SimpleNamespace(compose_verified=Mock(return_value=None))
        tracker.gallery_view = SimpleNamespace(compose_verified=Mock(return_value=None))
        output = tracker.compose(frame, 'teacher', 'Known Teacher', 0, camera_enabled=True)
        self.assertFalse(np.any(np.all(output == 220, axis=2)))
        self.assertFalse(np.any(np.all(output == (10, 120, 240), axis=2)))
        tracker.wide_view.locate.assert_not_called()

    def test_wide_speaker_transition_with_a_stale_teacher_name_cannot_bypass_face_verification(self):
        tracker = self.tracker()
        tracker.layout['approved_wide_share'] = True
        frame, layout = self.wide_frame()
        from types import SimpleNamespace
        tracker.wide_view = SimpleNamespace(layout=layout, locate=Mock(),
            presenter_matches=Mock(return_value=True), content_without_faces=Mock(return_value=False))
        tracker.speaker_view = SimpleNamespace(compose_verified=Mock(return_value=None))
        tracker.gallery_view = SimpleNamespace(compose_verified=Mock(return_value=None))
        output = tracker.compose(frame, 'teacher', 'Known Teacher', 0, camera_enabled=True)
        self.assertFalse(np.any(np.all(output == 220, axis=2)))
        tracker.wide_view.locate.assert_not_called()

    def test_shared_slide_portrait_is_held_by_default(self):
        tracker = self.tracker()
        tracker.shared_contains_face = Mock(return_value=True)
        with self.assertRaises(PrivacyReview) as failure:
            tracker.review_shared_content(self.frame())
        self.assertEqual(failure.exception.review_code, 'face_inside_shared_content')

    def test_explicit_slide_portrait_policy_keeps_content_but_excludes_participant_pixels(self):
        tracker, frame = self.tracker(), self.frame()
        frame[200:240, 100:140] = (60, 70, 80)  # Synthetic slide illustration.
        tracker.shared_contains_face = Mock(return_value=True)
        self.assertFalse(tracker.review_shared_content(frame, allow_faces=True))
        tracker.shared_contains_face.assert_not_called()
        output = tracker.compose(frame, None, '', 0, camera_enabled=False)
        expected = cv2.resize(crop(frame, tracker.layout['screen']), (960, 540), interpolation=cv2.INTER_CUBIC)
        self.assertTrue(np.array_equal(output, expected))
        self.assertFalse(np.any(np.all(output == (10, 120, 240), axis=2)))
        tracker.locate.assert_not_called()

    def test_strict_slide_without_a_face_still_runs_its_requested_scan(self):
        tracker = self.tracker()
        tracker.shared_contains_face = Mock(return_value=False)
        self.assertFalse(tracker.review_shared_content(self.frame()))
        tracker.shared_contains_face.assert_called_once()

    def test_allowing_shared_content_keeps_the_independent_camera_identity_check(self):
        tracker, frame = self.tracker(), self.frame()
        tracker.shared_contains_face = Mock(side_effect=AssertionError('Unneeded slide scan'))
        self.assertFalse(tracker.review_shared_content(frame, allow_faces=True))
        output = tracker.compose(frame, 'tutor', 'Example Tutor', 0, camera_enabled=True)
        tracker.locate.assert_called_once_with(frame, 'tutor', 'Example Tutor', 0)
        self.assertEqual(tracker.stats['camera_hidden_frames'], 1)
        self.assertFalse(np.any(np.all(output == (10, 120, 240), axis=2)))

    def test_allowing_slide_portraits_does_not_admit_unknown_gallery_pixels(self):
        tracker = self.tracker()
        tracker.shared_contains_face = Mock(return_value=True)
        gallery = np.full((540, 960, 3), (10, 120, 240), np.uint8)
        self.assertFalse(tracker.review_shared_content(gallery, allow_faces=True))
        tracker.shared_contains_face.assert_not_called()
        output = tracker.compose(gallery, None, '', 0, camera_enabled=False)
        self.assertFalse(np.any(np.all(output == (10, 120, 240), axis=2)))
        self.assertEqual(tracker.stats['unshared_frames'], 1)

    def test_shared_content_policy_requires_an_explicit_true_setting(self):
        for value in ('', 'false', '1', 'yes'):
            with self.subTest(value=value), patch.dict('os.environ', {'TUTOR_VIDEO_ALLOW_SHARED_CONTENT_FACES': value}):
                self.assertFalse(shared_content_faces_allowed())
        with patch.dict('os.environ', {'TUTOR_VIDEO_ALLOW_SHARED_CONTENT_FACES': 'true'}):
            self.assertTrue(shared_content_faces_allowed())

    def test_stricter_retry_cannot_reuse_a_portrait_permitting_cached_output(self):
        receipt = {'shared_content_face_policy': 'allow'}
        with self.assertRaises(PrivacyReview) as failure:
            validate_shared_content_receipt(receipt)
        self.assertEqual(failure.exception.review_code, 'prepared_shared_content_policy_changed')
        validate_shared_content_receipt(receipt, allow_faces=True)

    def test_strict_and_legacy_prepared_outputs_remain_usable_for_either_policy(self):
        for receipt in ({}, {'shared_content_face_policy': 'review'}):
            for allowed in (False, True):
                with self.subTest(receipt=receipt, allowed=allowed):
                    validate_shared_content_receipt(receipt, allow_faces=allowed)

    def test_unknown_cached_content_policy_is_held(self):
        for allowed in (False, True):
            with self.subTest(allowed=allowed), self.assertRaises(PrivacyReview):
                validate_shared_content_receipt({'shared_content_face_policy': 'unknown'}, allow_faces=allowed)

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
