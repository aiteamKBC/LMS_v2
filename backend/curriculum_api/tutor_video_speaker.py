"""One approved full-speaker layout, with the same verified lecturer identity."""
import math
from copy import copy

from .tutor_video_policy import name_key
from .tutor_video_vision import (
    CameraTracker, WideShareTracker, _standard_shared_rect, _wide_layout, centered_camera, crop,
)

VISUAL_REVISION = 'shared-and-verified-speaker-9'
SUPPORTED_VISUAL_REVISIONS = frozenset({'shared-and-verified-speaker-1', 'shared-and-verified-speaker-2',
                                      'shared-and-verified-speaker-3', 'shared-and-verified-speaker-4',
                                      'shared-and-verified-speaker-5', 'shared-and-verified-speaker-6',
                                      'shared-and-verified-speaker-7', 'shared-and-verified-speaker-8',
                                      VISUAL_REVISION})
FORWARD_VISUAL_REVISIONS = frozenset({
    ('shared-and-verified-speaker-1', 'shared-and-verified-speaker-4'),
    ('shared-and-verified-speaker-2', 'shared-and-verified-speaker-4'),
    ('shared-and-verified-speaker-3', 'shared-and-verified-speaker-4'),
    ('shared-and-verified-speaker-1', 'shared-and-verified-speaker-5'),
    ('shared-and-verified-speaker-2', 'shared-and-verified-speaker-5'),
    ('shared-and-verified-speaker-3', 'shared-and-verified-speaker-5'),
    ('shared-and-verified-speaker-4', 'shared-and-verified-speaker-5'),
    ('shared-and-verified-speaker-1', 'shared-and-verified-speaker-6'),
    ('shared-and-verified-speaker-2', 'shared-and-verified-speaker-6'),
    ('shared-and-verified-speaker-3', 'shared-and-verified-speaker-6'),
    ('shared-and-verified-speaker-4', 'shared-and-verified-speaker-6'),
    ('shared-and-verified-speaker-5', 'shared-and-verified-speaker-6'),
    *((f'shared-and-verified-speaker-{n}', 'shared-and-verified-speaker-7') for n in range(1, 7)),
    *((f'shared-and-verified-speaker-{n}', 'shared-and-verified-speaker-8') for n in range(1, 8)),
    ('shared-and-verified-speaker-1', VISUAL_REVISION),
    ('shared-and-verified-speaker-2', VISUAL_REVISION),
    ('shared-and-verified-speaker-3', VISUAL_REVISION),
    ('shared-and-verified-speaker-4', VISUAL_REVISION),
    ('shared-and-verified-speaker-5', VISUAL_REVISION),
    ('shared-and-verified-speaker-6', VISUAL_REVISION),
    ('shared-and-verified-speaker-7', VISUAL_REVISION),
    ('shared-and-verified-speaker-8', VISUAL_REVISION),
})


def supports_visual_request(requested, produced):
    return (isinstance(requested, str) and isinstance(produced, str)
            and requested in SUPPORTED_VISUAL_REVISIONS and produced in SUPPORTED_VISUAL_REVISIONS
            and (requested == produced or (requested, produced) in FORWARD_VISUAL_REVISIONS))


def satisfies_visual_receipt(requested, receipt):
    produced = receipt.get('visual_revision')
    return (supports_visual_request(requested, produced)
            and (produced == requested or receipt.get('requested_visual_revision') == requested))


def _named_camera(tracker, frame, name):
    # The main presenter pane can contain a succession of portraits with
    # the same footer. Only an independently labelled camera can anchor it.
    wide = _wide_layout(frame) if tracker.layout.get('approved_wide_share') is True else None
    if wide:
        view = WideShareTracker(tracker, wide)
        if not view.presenter_matches(frame, name) or not view.content_without_faces(frame):
            return None
    elif _standard_shared_rect(frame, tracker.layout):
        view = tracker
    else:
        return None
    view.expected_name = name
    try:
        labels = view.read_names(frame)
    except (ValueError, RuntimeError):
        return None
    hits = [slot for slot, label in labels.items() if label == name_key(name)]
    if len(hits) != 1:
        return None
    patch, faces = view.faces(frame, hits[0])
    if len(faces) != 1:
        return None
    return view.recognizer.feature(view.recognizer.alignCrop(patch, faces[0])).copy()


def prime_camera_reference(tracker, source, fps, segments, names, heartbeat):
    """Prefer a corroborated side camera before the first main tile can seed."""
    if len(segments) != 1:
        return
    segment = segments[0]
    speaker, duration = segment['speaker_id'], segment['end']
    name = names.get(speaker, '')
    if (not speaker or not name_key(name) or segment['start'] != 0 or duration < 120
            or tracker.references.get(speaker)):
        return
    # Separate decoder and OCR state. No seek, slot or candidate from a
    # future observation can leak into the sequential frame renderer.
    cv = tracker.cv
    probe = copy(tracker)
    cap = cv.VideoCapture(str(source), cv.CAP_FFMPEG, [cv.CAP_PROP_N_THREADS, 2])
    try:
        if not cap.isOpened():
            return
        for index in range(1, 13):
            anchor = (duration - 31) * index / 13
            features = []
            for delta in (0, 5, 30):
                heartbeat()
                position = round((anchor + delta) * fps)
                if not cap.set(cv.CAP_PROP_POS_FRAMES, position):
                    return
                ok, frame = cap.read()
                if not ok or frame.shape[:2] != (tracker.height, tracker.width):
                    return
                timestamp = cap.get(cv.CAP_PROP_POS_MSEC) / 1000
                if not math.isfinite(timestamp) or abs(timestamp - position / fps) > .25:
                    return
                feature = _named_camera(probe, frame, name)
                if feature is None or not all(
                        tracker.recognizer.match(other, feature, cv.FaceRecognizerSF_FR_COSINE) >= .5
                        for other in features):
                    break
                features.append(feature)
            else:
                # Keep one confirmed pose. locate() must still independently
                # match name and face to acquire a slot in the actual render.
                tracker.references[speaker] = [(round((anchor + 5) * fps) / fps, features[1])]
                return
    finally:
        cap.release()


def speaker_geometry(width, height):
    def rect(values):
        return tuple(round(value * (width / 1920 if index % 2 == 0 else height / 1080))
                     for index, value in enumerate(values))
    return {'cameras': [rect((0, 68, 1674, 946))], 'labels': [rect((0, 1030, 330, 50))],
            'gap': rect((1674, 152, 244, 8)), 'sidebar': rect((1674, 8, 244, 140)),
            'vertical_gap': rect((1674, 180, 244, 16)),
            'four_tile_gap': rect((1674, 240, 244, 16)),
            'name_remainder': rect((330, 1030, 1344, 50))}


def speaker_layout(frame, layout):
    import cv2
    x, y, w, h = layout['cameras'][0]
    def dark(region):
        if not region.size:
            return 1.0
        mask = cv2.inRange(region, (0, 0, 0), (44, 44, 44))
        return cv2.countNonZero(mask) / (region.shape[0] * region.shape[1])
    footer = crop(frame, layout['name_remainder'])
    extra_names = cv2.countNonZero(cv2.inRange(footer, (161, 161, 161), (255, 255, 255)))
    # A gallery with only one face visible can otherwise resemble a single
    # speaker. Its other name plates or inner letterbox must disqualify it
    # before any name can seed a reference for the entire main rectangle.
    return (extra_names <= max(3, round(frame.shape[0]*frame.shape[1]*8/(1920*1080)))
            and dark(frame[y+2:y+max(8, round(20*frame.shape[0]/1080)), :w]) <= 0.90
            and dark(frame[:max(1, y-2), :w]) >= 0.97
            and dark(frame[min(frame.shape[0]-1, y+h+2):, :w]) >= 0.90
            and (dark(crop(frame, layout['gap'])) >= 0.95
                 or dark(crop(frame, layout['vertical_gap'])) >= 0.95
                 or dark(crop(frame, layout['four_tile_gap'])) >= 0.95)
            and dark(crop(frame, layout['sidebar'])) <= 0.90)


class SpeakerTracker(CameraTracker):
    def __init__(self, parent):
        # Reuse the loaded detector, recognizer, OCR and teacher reference bank.
        # Tracking state is separate: a right-side slot never becomes a main tile.
        self.__dict__ = parent.__dict__.copy()
        self.parent = parent
        self.layout = speaker_geometry(parent.width, parent.height)
        self.active = self.last_slot = self.last_signature = None
        self.last_verified = -100
        self.next_names = self.next_reacquire = 0
        self.names = {}

    def read_names(self, frame):
        self.ocr = self.parent.ocr
        self.name_reader = self.parent.name_reader
        names = super().read_names(frame)
        self.parent.ocr = self.ocr
        self.parent.name_reader = self.name_reader
        return names

    def faces(self, frame, slot):
        patch = crop(frame, self.layout['cameras'][slot])
        # A large speaker face does not need a multi-megapixel detector pass.
        scaled = self.cv.resize(patch, (640, round(patch.shape[0] * 640 / patch.shape[1])))
        self.detector.setInputSize((scaled.shape[1], scaled.shape[0]))
        _, detected = self.detector.detect(scaled)
        faces = [] if detected is None else list(detected)
        return scaled, faces if len(faces) == 1 else []

    def compose_verified(self, frame, speaker_id, speaker_name, second):
        if not speaker_id or not speaker_layout(frame, self.layout):
            self.last_slot = self.last_signature = None
            return None
        # A large/active/spotlight tile is not enough: the known teaching name
        # and reference face must agree using the existing guarded tracker.
        if self.locate(frame, speaker_id, speaker_name, second) is None:
            return None
        return centered_camera(self.cv, self.background, crop(frame, self.layout['cameras'][0]))
