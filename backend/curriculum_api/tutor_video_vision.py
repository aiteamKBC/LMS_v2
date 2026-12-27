"""Approved Teams layout, automatic name seeding and guarded camera tracking.

Unknown layouts never expose their source pixels. Approved views cover shared
content/right cameras and a separately verified full-speaker camera layout.
"""
import os
from pathlib import Path

from .tutor_video_policy import name_key

CAMERAS = [(1594, 124, 326, 184), (1594, 468, 162, 92), (1756, 468, 164, 92),
           (1594, 632, 162, 92), (1756, 632, 164, 92),
           (1594, 798, 162, 92), (1756, 798, 164, 92)]
LABELS = [(1594, 398, 326, 38), (1594, 562, 162, 38), (1756, 562, 164, 38),
          (1594, 726, 162, 38), (1756, 726, 164, 38),
          (1594, 892, 162, 38), (1756, 892, 164, 38)]


class PrivacyReview(Exception):
    def __init__(self, code, *, diagnostics=None, encoder_completed=False):
        import math
        self.review_code = code
        self.encoder_completed = encoder_completed is True
        allowed = {'expected_width', 'expected_height', 'expected_frames', 'source_fps',
                   'measured_width', 'measured_height', 'measured_frames', 'measured_fps',
                   'verified_frames', 'screen_frames', 'speaker_frames', 'gallery_frames'}
        self.diagnostics = {key: value for key, value in (diagnostics or {}).items()
                            if key in allowed and type(value) in (int, float) and math.isfinite(value)}
        super().__init__('Tutor video requires privacy review.')


def geometry(width, height):
    if not (960 <= width <= 1920 and 540 <= height <= 1080) or abs(width / height - 16 / 9) > 0.01:
        raise PrivacyReview('unsupported_recording_dimensions')
    sx, sy = width / 1920, height / 1080

    def rect(values):
        return tuple(round(value * (sx if index % 2 == 0 else sy)) for index, value in enumerate(values))

    return {'screen': rect((0, 90, 1592, 896)), 'cameras': [rect(r) for r in CAMERAS],
            'labels': [rect(r) for r in LABELS]}


def crop(frame, rect):
    x, y, w, h = rect
    return frame[y:y+h, x:x+w]


def centered_camera(cv, background, camera, *, fraction=.6):
    """Fit a verified view without changing its aspect ratio."""
    height, width = background.shape[:2]
    factor = min(width * fraction / camera.shape[1], height * fraction / camera.shape[0])
    w = max(1, min(width, round(camera.shape[1] * factor)))
    h = max(1, min(height, round(camera.shape[0] * factor)))
    canvas = background.copy()
    x, y = (width - w) // 2, (height - h) // 2
    canvas[y:y+h, x:x+w] = cv.resize(camera, (w, h), interpolation=cv.INTER_CUBIC)
    return canvas


def shared_content_faces_allowed():
    """An explicit content policy; never changes participant-strip cropping."""
    return os.environ.get('TUTOR_VIDEO_ALLOW_SHARED_CONTENT_FACES', '').strip().lower() == 'true'


def validate_shared_content_receipt(receipt, *, allow_faces=False):
    """A stricter retry must not reuse bytes prepared under a looser policy."""
    policy = receipt.get('shared_content_face_policy', 'review')
    if policy not in ('review', 'allow') or (policy == 'allow' and not allow_faces):
        raise PrivacyReview('prepared_shared_content_policy_changed')


def _shared_layout_at(frame, rect, *, presenter_view=False):
    import cv2
    x, y, w, h = rect
    if frame.shape[0] < y + h or frame.shape[1] < x + w + 2:
        return False
    top = frame[:max(1, y-2), :w]
    footer_x = round(330*frame.shape[1]/1920) if presenter_view else 0
    bottom = frame[min(frame.shape[0]-1, y+h+2):, footer_x:w]
    # Teams has a light separator, not a black gutter. The verified layout's
    # black gap below the large camera is a stronger boundary check.
    gap = frame[round(frame.shape[0]*0.30):round(frame.shape[0]*0.36), x+w:]
    panel = crop(frame, rect)
    def dark_fraction(region, upper):
        if not region.size:
            return 0.0
        mask = cv2.inRange(region, (0, 0, 0), (upper, upper, upper))
        return cv2.countNonZero(mask) / (region.shape[0] * region.shape[1])

    if presenter_view:
        # The observed 16:10 desktop starts at y=40, above the full-speaker
        # letterbox. Require visible desktop pixels there, and reject extra
        # main-footer names rather than accepting a gallery as shared content.
        band = frame[y+2:y+max(4, round(24*frame.shape[0]/1080)), :w]
        extra_names = cv2.countNonZero(cv2.inRange(bottom, (161, 161, 161), (255, 255, 255)))
        if (dark_fraction(band, 12) > .90
                or extra_names > max(3, round(frame.shape[0]*frame.shape[1]*8/(1920*1080)))):
            return False
    # The exact full-pixel thresholds run in OpenCV's native implementation;
    # allocating NumPy max/reduction arrays per 1080p frame dominated CPU cost.
    return (dark_fraction(top, 39) >= 0.97 and dark_fraction(bottom, 39) >= 0.95
            and dark_fraction(gap, 44) >= 0.95
            and dark_fraction(panel, 12 if presenter_view else 35) <= 0.50)


def shared_rect(frame, layout):
    """Recognise observed Teams share positions, keeping the same strip cut.

    Some recordings place the 896px share 20px lower. Both variants require
    the original black top/bottom bounds and right-camera gap; an unknown
    gallery is never accepted by merely expanding the content rectangle.
    """
    if layout.get('approved_wide_share') is True:
        rect = wide_shared_rect(frame)
        if rect is not None:
            return rect
    return _standard_shared_rect(frame, layout)


def _standard_shared_rect(frame, layout):
    x, y, w, h = layout['screen']
    for rect in ((x, y, w, h), (x, y + round(20 * frame.shape[0] / 1080), w, h)):
        if _shared_layout_at(frame, rect):
            return rect
    tall = (x, round(40*frame.shape[0]/1080), w, round(1000*frame.shape[0]/1080))
    if _shared_layout_at(frame, tall, presenter_view=True):
        return tall
    return None


def shared_layout(frame, layout):
    return shared_rect(frame, layout) is not None


def reviewed_dark_slide(frame):
    """Recognise a specific dark deck inside the standard 1080p share pane.

    A Teams gallery, title slate and blank screen can all be predominantly
    dark. Require the observed navy slide border on all four sides, light
    heading, footer and body text, and the separate participant rail gap.
    This detector is only used on an independently reviewed source hash.
    """
    import cv2
    if frame.shape != (1080, 1920, 3):
        return False

    def fraction(mask):
        return cv2.countNonZero(mask) / mask.size

    pane = frame[90:986, :1592]
    navy = cv2.inRange(pane, (22, 11, 2), (34, 23, 14))
    if (fraction(navy[:, :32]) < .91 or fraction(navy[:, -32:]) < .90
            or fraction(navy[:24]) < .90 or fraction(navy[-24:]) < .90
            or fraction(navy) < .40):
        return False
    for area, floor in ((frame[:88, :1592], .97), (frame[988:, :1592], .95),
                        (frame[324:389, 1592:], .95)):
        if fraction(cv2.inRange(area, (0, 0, 0), (44, 44, 44))) < floor:
            return False
    ink = cv2.inRange(pane, (112, 112, 112), (255, 255, 255))
    return (fraction(ink[28:176]) >= .012 and fraction(ink[800:]) >= .003
            and fraction(ink[176:800]) >= .004
            and sum(cv2.countNonZero(ink[y:y+22]) > 50 for y in range(22, 880, 22)) >= 8)


def wide_geometry(width, height):
    def rect(values):
        return tuple(round(v * (width / 1920 if i % 2 == 0 else height / 1080))
                     for i, v in enumerate(values))
    return {'screen': rect((0, 68, 1674, 946)),
            # The camera name overlays the bottom of each 155px cell. Keep
            # that entire band outside every selectable camera crop.
            'cameras': [rect((1676, 8 + 155*i, 242, 108)) for i in range(7)],
            'labels': [rect((1676, 124 + 155*i, 242, 26)) for i in range(7)]}


def _wide_camera_columns(frame, screen, dark):
    """Locate complete 1080p picture columns before checking their name strips."""
    if frame.shape != (1080, 1920, 3):
        return
    rail = frame[:, 1676:1918]
    # The short columns end above a separate bottom strip. In full-height
    # columns the picture is letterboxed with a black gap before each name.
    # First picture row, pitch, count, name offset, safe crop height, label height.
    profiles = [(94, 326, 3, 202, 132, 26), (66, 270, 4, 174, 132, 26)]
    if dark(rail[939:972]) >= .95:
        profiles.extend(((46, 232, 4, 157, 132, 22), (24, 186, 5, 135, 124, 22)))
    for first, pitch, count, offset, height, label_height in profiles:
        rows = range(first, first + count * pitch, pitch)
        labels = [(1676, y + offset, 242, label_height) for y in rows]
        if all(dark(rail[y-15:y-3]) >= .95
               and dark(rail[y:y+120]) < .85
               and (pitch < 270 or dark(rail[y+142:y+165]) >= .95)
               for y in rows):
            yield {'screen': screen, 'labels': labels,
                   'cameras': [(1676, y + 4, 242, height) for y in rows]}


def _wide_layout(frame):
    """Called only for a reviewed, hash-bound share; never a global fallback."""
    import cv2
    height, width = frame.shape[:2]
    layout = wide_geometry(width, height)
    x, y, w, h = layout['screen']
    def dark(region):
        if not region.size:
            return 0.0
        return cv2.countNonZero(cv2.inRange(region, (0, 0, 0), (39, 39, 39))) / (region.shape[0]*region.shape[1])
    footer = frame[min(height-1, y+h+2):, :w]
    remainder = footer[:, round(330*width/1920):]
    names = cv2.countNonZero(cv2.inRange(remainder, (161, 161, 161), (255, 255, 255)))
    if (dark(frame[:max(1, y-2), :w]) < .97 or dark(footer) < .95
            or names > max(3, round(width*height*8/(1920*1080)))
            or dark(crop(frame, layout['screen'])) > .50):
        return None
    # Before other cameras join, one 326px cell may be the entire rail.
    # Empty space below it would also satisfy the seven-camera gap test.
    if (width, height) == (1920, 1080):
        rail = frame[:, 1676:1918]
        if (dark(rail[:92]) >= .99 and dark(rail[94:232]) < .85
                and dark(rail[236:296]) >= .99 and dark(rail[324:]) >= .999):
            label = (1676, 296, 242, 26)
            if cv2.countNonZero(cv2.inRange(crop(frame, label), (161, 161, 161), (255, 255, 255))) <= 15:
                return None
            return {'screen': layout['screen'], 'labels': [label], 'cameras': [(1676, 98, 242, 132)]}
    matches = list(_wide_camera_columns(frame, layout['screen'], dark))
    # A missing name can make a letterbox look like a seven-cell gap.
    # Reject the transition before it can fall back to a different camera crop.
    if any(cv2.countNonZero(cv2.inRange(crop(frame, label), (161, 161, 161), (255, 255, 255))) <= 15
           for candidate in matches for label in candidate['labels']):
        return None
    gaps = [frame[round((150+155*i)*height/1080):round((155+155*i)*height/1080), w:]
            for i in range(6)]
    if sum(dark(gap) >= .90 for gap in gaps) >= 3:
        matches.append(layout)
    return matches[0] if len(matches) == 1 else None


def wide_shared_rect(frame):
    layout = _wide_layout(frame)
    return layout['screen'] if layout else None


class CameraTracker:
    def __init__(self, width, height):
        import cv2
        import numpy as np
        self.cv, self.np = cv2, np
        self.ocr = None  # Screen-only work does not load OCR or infer a name.
        self.name_reader = None
        self.layout = geometry(width, height)
        self.width, self.height = width, height
        self.background = np.full((height, width, 3), (39, 24, 16), dtype=np.uint8)
        root = Path(os.environ.get('TUTOR_VIDEO_MODEL_DIR', '/opt/tutor-video/models'))
        detector = root / 'face_detection_yunet_2023mar.onnx'
        recognizer = root / 'face_recognition_sface_2021dec.onnx'
        if not detector.is_file() or not recognizer.is_file():
            raise PrivacyReview('vision_models_unavailable')
        self.detector = cv2.FaceDetectorYN.create(str(detector), '', (320, 320), 0.80, 0.3, 100)
        self.recognizer = cv2.FaceRecognizerSF.create(str(recognizer), '')
        self.references = {}
        self.pending_references = {}
        self.active = None
        self.last_slot = None
        self.last_signature = None
        self.last_verified = -100
        self.next_names = 0
        self.next_reacquire = 0
        self.names = {}
        self.speaker_view = None
        self.gallery_view = None
        self.stats = {'camera_frames': 0, 'camera_hidden_frames': 0,
                      'screen_frames': 0, 'unshared_frames': 0, 'ocr_passes': 0}

    def read_names(self, frame):
        from .tutor_video_names import NameReader
        if getattr(self, 'name_reader', None) is None:
            self.name_reader = NameReader(self.cv, self.np, engine=self.ocr)
        before = self.name_reader.passes
        names = self.name_reader.read(frame, self.layout['labels'])
        expected = name_key(getattr(self, 'expected_name', ''))
        if expected and expected not in names.values():
            detected = self.name_reader.detect(frame, self.layout['labels'])
            names.update(detected)
            if expected not in names.values():
                retry = self.name_reader.read_grayscale(frame, self.layout['labels'])
                names.update({slot: name for slot, name in retry.items() if name == expected})
        self.ocr = self.name_reader.engine
        self.stats['ocr_passes'] += self.name_reader.passes-before
        return names

    def faces(self, frame, slot):
        cv = self.cv
        patch = crop(frame, self.layout['cameras'][slot])
        scaled = cv.resize(patch, (patch.shape[1] * 2, patch.shape[0] * 2))
        self.detector.setInputSize((scaled.shape[1], scaled.shape[0]))
        _, faces = self.detector.detect(scaled)
        return scaled, [] if faces is None else list(faces)

    def seed(self, frame, speaker_id, speaker_name, second):
        if not hasattr(self, 'pending_references'):
            self.pending_references = {}
        matches = [slot for slot, text in self.names.items() if text == name_key(speaker_name)]
        if len(matches) != 1 or not name_key(speaker_name):
            self.pending_references.pop(speaker_id, None)
            return False
        refs = self.references.setdefault(speaker_id, [])
        if refs and (len(refs) >= 5 or second - refs[0][0] > 60 or second - refs[-1][0] < 5):
            return True
        patch, faces = self.faces(frame, matches[0])
        faces.sort(key=lambda face: face[2] * face[3], reverse=True)
        if not faces or (len(faces) > 1 and faces[0][2]*faces[0][3] < 2*faces[1][2]*faces[1][3]):
            self.pending_references.pop(speaker_id, None)
            return False
        feature = self.recognizer.feature(self.recognizer.alignCrop(patch, faces[0])).copy()
        if not refs:
            # A single layout-transition frame can contain a stale name and a
            # different face. Confirm a temporally separate named observation
            # before creating the immutable teacher bank; expire only candidates.
            pending = self.pending_references.get(speaker_id)
            if pending is None or second-pending[0] > 10 or second < pending[0]:
                self.pending_references[speaker_id] = (second, feature)
                return False
            if second-pending[0] < 1:
                return False
            score = float(self.recognizer.match(pending[1], feature, self.cv.FaceRecognizerSF_FR_COSINE))
            if score < .5:
                self.pending_references[speaker_id] = (second, feature)
                return False
            self.pending_references.pop(speaker_id, None)
        # A new pose must already match a trusted face. An unchanged name plate
        # cannot authorize a face that failed identity verification.
        if refs:
            score = max(float(self.recognizer.match(ref, feature, self.cv.FaceRecognizerSF_FR_COSINE))
                        for _, ref in refs)
            if score < .5:
                return False
            if score >= .9:  # Avoid filling the bounded bank with near duplicates.
                return True
        refs.append((second, feature))
        return bool(refs)

    def similarity(self, frame, slot, speaker_id):
        patch, faces = self.faces(frame, slot)
        scores = []
        for face in faces:
            feature = self.recognizer.feature(self.recognizer.alignCrop(patch, face))
            scores.append(max(float(self.recognizer.match(ref, feature, self.cv.FaceRecognizerSF_FR_COSINE))
                              for _, ref in self.references[speaker_id]))
        return max(scores, default=-1)

    def signature(self, frame, slot):
        image = self.cv.resize(crop(frame, self.layout['cameras'][slot]), (96, 54))
        return self.cv.cvtColor(image, self.cv.COLOR_BGR2GRAY)

    def locate(self, frame, speaker_id, speaker_name, second):
        self.expected_name = speaker_name
        if speaker_id != self.active:
            self.active, self.last_slot, self.last_signature = speaker_id, None, None
            self.next_names = 0
            self.next_reacquire = 0
        if not speaker_id:
            return None
        if second >= self.next_names:
            try:
                self.names = self.read_names(frame)
            except (RuntimeError, ValueError):
                self.names = {}
            self.next_names = second + 5
            self.seed(frame, speaker_id, speaker_name, second)
        if not self.references.get(speaker_id):
            return None
        if self.last_slot is not None:
            signature = self.signature(frame, self.last_slot)
            if self.last_signature is not None and second - self.last_verified < 0.5:
                difference = float(self.np.mean(self.cv.absdiff(signature, self.last_signature)))
                correlation = float(self.cv.matchTemplate(signature, self.last_signature, self.cv.TM_CCOEFF_NORMED)[0, 0])
                if difference < 12 and correlation >= 0.94:
                    return self.last_slot
            score = self.similarity(frame, self.last_slot, speaker_id)
            if score >= 0.50:
                self.last_signature, self.last_verified = signature, second
                return self.last_slot
        # A new slot must agree with both its current name and the reference face.
        if second < self.next_reacquire:
            return None
        self.next_reacquire = second + 1
        try:
            self.names = self.read_names(frame)
        except (RuntimeError, ValueError):
            self.names = {}
        candidates = [(self.similarity(frame, slot, speaker_id), slot)
                      for slot, name in self.names.items() if name == name_key(speaker_name)]
        if len(candidates) == 1 and candidates[0][0] >= 0.50:
            _, self.last_slot = candidates[0]
            self.last_signature = self.signature(frame, self.last_slot)
            self.last_verified = second
            return self.last_slot
        self.last_slot, self.last_signature = None, None
        return None

    def shared_contains_face(self, frame):
        patch = crop(frame, shared_rect(frame, self.layout) or self.layout['screen'])
        self.detector.setInputSize((patch.shape[1], patch.shape[0]))
        _, faces = self.detector.detect(patch)
        return faces is not None and len(faces) > 0

    def review_shared_content(self, frame, *, allow_faces=False):
        """Keep slide illustrations/portraits under an explicit owner policy.

        This checks only an already validated shared-content rectangle. Camera
        selection and removal of participant pixels stay in compose(), and an
        unknown gallery still becomes a neutral audio slate.
        """
        if not shared_layout(frame, self.layout) or allow_faces:
            return False
        # In allow mode the content-face result cannot change the decision.
        # Do not scan a full slide just to collect unused telemetry. Camera
        # identity verification still runs independently on its own rectangles.
        detected = self.shared_contains_face(frame)
        if detected:
            raise PrivacyReview('face_inside_shared_content')
        return detected

    def compose(self, frame, speaker_id, speaker_name, second, *, camera_enabled):
        cv, np = self.cv, self.np
        wide = _wide_layout(frame) if self.layout.get('approved_wide_share') is True else None
        screen = wide['screen'] if wide else _standard_shared_rect(frame, self.layout)
        camera_tracker = self
        if (screen is None and self.layout.get('approved_dark_slides') is True
                and reviewed_dark_slide(frame) and self.content_without_faces(frame)):
            screen = self.layout['screen']
            self.stats['dark_slide_frames'] = self.stats.get('dark_slide_frames', 0) + 1
        # A slot and its name cache only belong to one uninterrupted rail.
        if getattr(self, 'wide_view', None) is not None and self.wide_view.layout != wide:
            self.wide_view = None
        if wide:
            if getattr(self, 'wide_view', None) is None:
                self.wide_view = WideShareTracker(self, wide)
            camera_tracker = self.wide_view
            # This pane can also hold a full speaker. Its current name must
            # match the trusted teaching speaker before any main pixels pass.
            if (not camera_enabled or not speaker_id or not camera_tracker.presenter_matches(frame, speaker_name)
                    or not camera_tracker.content_without_faces(frame)):
                screen = None
        valid = screen is not None
        if valid:
            self.stats['screen_frames'] += 1
            if not camera_enabled:
                x, y, w, h = screen
                if abs(w/h - self.width/self.height) > .02:
                    return centered_camera(cv, self.background, frame[y:y+h, x:x+w], fraction=1)
                return cv.resize(frame[y:y+h, x:x+w], (self.width, self.height), interpolation=cv.INTER_CUBIC)
        # Copy a neutral template instead of broadcasting its colour over every
        # pixel again. Each output owns its pixels: a prior camera or slate must
        # never survive into the next frame, and returned frames stay immutable.
        canvas = self.background.copy()
        if not valid:
            if camera_enabled:
                from .tutor_video_speaker import SpeakerTracker
                if getattr(self, 'speaker_view', None) is None:
                    self.speaker_view = SpeakerTracker(self)
                rendered = self.speaker_view.compose_verified(frame, speaker_id, speaker_name, second)
                if rendered is not None:
                    self.stats['camera_frames'] += 1
                    self.stats['speaker_frames'] = self.stats.get('speaker_frames', 0) + 1
                    return rendered
                from .tutor_video_gallery import GalleryTracker
                if getattr(self, 'gallery_view', None) is None:
                    self.gallery_view = GalleryTracker(self)
                rendered = self.gallery_view.compose_verified(frame, speaker_id, speaker_name, second)
                if rendered is not None:
                    self.stats['camera_frames'] += 1
                    self.stats['gallery_frames'] = self.stats.get('gallery_frames', 0) + 1
                    return rendered
            self.stats['unshared_frames'] += 1
            self.last_slot, self.last_signature = None, None
            cv.putText(canvas, 'Session audio', (self.width // 3, self.height // 2),
                       cv.FONT_HERSHEY_SIMPLEX, self.width / 1200, (230, 230, 230), 2, cv.LINE_AA)
            return canvas
        x, y, w, h = screen
        canvas[y:y+h, x:x+w] = frame[y:y+h, x:x+w]
        slot = camera_tracker.locate(frame, speaker_id, speaker_name, second)
        if slot is not None:
            cam_x, cam_y, cam_w, cam_h = camera_tracker.layout['cameras'][0]
            camera = cv.resize(crop(frame, camera_tracker.layout['cameras'][slot]), (cam_w, cam_h), interpolation=cv.INTER_CUBIC)
            canvas[cam_y:cam_y+cam_h, cam_x:cam_x+cam_w] = camera
            self.stats['camera_frames'] += 1
        else:
            self.stats['camera_hidden_frames'] += 1
        return canvas


    def content_without_faces(self, frame):
        """A speaker transition must use face verification, never the share crop.

        This check stays strict even when portraits in ordinary shared slides
        are allowed. Cache exact detector-input pixels, not a timed decision.
        """
        import hashlib
        patch = crop(frame, self.layout['screen'])
        image = self.cv.resize(patch, (640, max(1, round(patch.shape[0]*640/patch.shape[1]))),
                               interpolation=self.cv.INTER_AREA)
        key = hashlib.blake2b(image.tobytes(), digest_size=16).digest()
        if getattr(self, 'content_face_key', None) == key:
            return self.content_face_free
        self.detector.setInputSize((image.shape[1], image.shape[0]))
        _, faces = self.detector.detect(image)
        self.content_face_key = key
        self.content_face_free = faces is None or len(faces) == 0
        return self.content_face_free


class WideShareTracker(CameraTracker):
    def __init__(self, parent, layout=None):
        self.__dict__ = parent.__dict__.copy()
        self.parent = parent
        self.layout = layout or wide_geometry(parent.width, parent.height)
        self.active = self.last_slot = self.last_signature = None
        self.last_verified = -100
        self.next_names = self.next_reacquire = 0
        self.names = {}

    def presenter_matches(self, frame, speaker_name):
        from .tutor_video_names import NameReader
        expected = name_key(speaker_name)
        if not expected:
            return False
        if self.parent.name_reader is None:
            self.parent.name_reader = NameReader(self.cv, self.np, engine=self.parent.ocr)
        reader = self.parent.name_reader
        label = tuple(round(v*(self.width/1920 if i%2==0 else self.height/1080))
                      for i,v in enumerate((0, 1030, 330, 50)))
        before = reader.passes
        try:
            names = reader.read(frame, [label])
            if names.get(0) != expected:
                names = reader.read_grayscale(frame, [label])
        except (RuntimeError, ValueError):
            return False
        self.stats['ocr_passes'] += reader.passes-before
        return names.get(0) == expected

    def read_names(self, frame):
        self.ocr, self.name_reader = self.parent.ocr, self.parent.name_reader
        names = super().read_names(frame)
        self.parent.ocr, self.parent.name_reader = self.ocr, self.name_reader
        return names
