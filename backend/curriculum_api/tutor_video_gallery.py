"""Verified lecturer cells in Teams galleries, including pre-share discussion.

Layouts identify cell boundaries, never the lecturer. A unique camera-name match
and the existing reference-face checks authorize the selected cell only.
"""
import hashlib
from itertools import product

from .tutor_video_policy import name_key
from .tutor_video_vision import CameraTracker, crop


def gallery_profiles(width, height):
    def rect(values):
        return tuple(round(value*(width/1920 if i % 2 == 0 else height/1080))
                     for i, value in enumerate(values))

    def slot(cell):
        x, y, w, h = cell
        camera_h = round(w*9/16)
        if camera_h > h-24:
            return None
        camera_y = round(y+(h-camera_h)/2)
        camera_bottom = min(camera_y+camera_h, y+h-24)
        label_w = min(360, w-16)
        return {'camera': rect((x+2, camera_y+2, w-4, camera_bottom-camera_y-4)),
                'label': rect((x+8, y+h-24, label_w, 24)),
                'prefix': rect((x, y+h-24, 8, 24)),
                'suffix': rect((x+8+label_w, y+h-24, w-8-label_w, 24))}

    result = []
    configurations = [(n,) for n in (2, 3, 4)]
    configurations += list(product((2, 3, 4), repeat=2))
    configurations.append((3, 3, 3))
    for columns in configurations:
        cells = []
        for row, count in enumerate(columns):
            top, bottom = round(row*1080/len(columns)), round((row+1)*1080/len(columns))
            for col in range(count):
                left, right = round(col*1674/count), round((col+1)*1674/count)
                cells.append((left, top, right-left, bottom-top))
        slots = [slot(cell) for cell in cells]
        if all(slots):
            result.append({'id': 'gallery_'+'_'.join(map(str, columns)), 'slots': slots})
    for side in (0, 1):
        cells = [(side*837, 0, 837, 1080), ((1-side)*837, 0, 837, 540),
                 ((1-side)*837, 540, 837, 540)]
        result.append({'id': 'gallery_three_spanning_'+str(side), 'slots': [slot(cell) for cell in cells]})
    return result


class GalleryTracker(CameraTracker):
    def __init__(self, parent):
        self.__dict__ = parent.__dict__.copy()
        self.parent = parent
        self.profiles = gallery_profiles(parent.width, parent.height)
        self.probes = list({tuple((key, value) for key, value in slot.items()): slot
                           for profile in self.profiles for slot in profile['slots']}.values())
        self.probe_indexes = {self.slot_key(slot): i for i, slot in enumerate(self.probes)}
        self.active = self.last_slot = self.last_signature = None
        self.last_verified = -100
        self.next_names = self.next_reacquire = 0
        self.names = {}
        self.selection_key = None
        self.selected = None
        self.layout = {'cameras': [], 'labels': []}

    @staticmethod
    def slot_key(slot):
        return tuple((key, tuple(value)) for key, value in slot.items())

    def read_names(self, frame):
        self.ocr, self.name_reader = self.parent.ocr, self.parent.name_reader
        names = super().read_names(frame)
        self.parent.ocr, self.parent.name_reader = self.ocr, self.name_reader
        return names

    def faces(self, frame, slot):
        patch = crop(frame, self.layout['cameras'][slot])
        scaled = self.cv.resize(patch, (640, max(1, round(patch.shape[0]*640/patch.shape[1]))))
        self.detector.setInputSize((scaled.shape[1], scaled.shape[0]))
        _, detected = self.detector.detect(scaled)
        faces = [] if detected is None else list(detected)
        return scaled, faces if len(faces) == 1 else []

    def _probe(self, frame, slot):
        cv = self.cv
        for key, required in (('prefix', .90), ('suffix', .98)):
            patch = crop(frame, slot[key])
            if not patch.size:
                return None
            dark = cv.inRange(patch, (0, 0, 0), (44, 44, 44))
            if cv.countNonZero(dark)/(patch.shape[0]*patch.shape[1]) < required:
                return None
        patch = cv.cvtColor(crop(frame, slot['label']), cv.COLOR_BGR2GRAY)
        _, mask = cv.threshold(patch, 160, 255, cv.THRESH_BINARY)
        fraction = cv.countNonZero(mask)/(mask.shape[0]*mask.shape[1])
        if not .002 <= fraction <= .35:
            return None
        ink = cv.findNonZero(mask)
        if ink is None or cv.boundingRect(ink)[0] > max(4, round(20*self.width/1920)):
            return None
        return hashlib.blake2b(mask.tobytes(), digest_size=16).digest()

    def _select(self, frame, target):
        from .tutor_video_names import NameReader
        signatures = tuple(self._probe(frame, slot) for slot in self.probes)
        key = (target, signatures)
        if key == self.selection_key:
            return self.selected
        self.selection_key, self.selected = key, None
        valid = {i for i, value in enumerate(signatures) if value is not None}
        if not valid:
            return None
        if self.parent.name_reader is None:
            self.parent.name_reader = NameReader(self.cv, self.np, engine=self.parent.ocr)
        reader = self.parent.name_reader
        indexes = sorted(valid)
        rectangles = [self.probes[i]['label'] for i in indexes]
        before = reader.passes
        fast = reader.read(frame, rectangles)
        names = {indexes[i]: text for i, text in fast.items()}
        if target not in names.values():
            slow = reader.detect(frame, rectangles)
            names.update({indexes[i]: text for i, text in slow.items()})
        self.parent.ocr = reader.engine
        self.stats['ocr_passes'] += reader.passes-before
        candidates = {}
        for profile in self.profiles:
            slots = profile['slots']
            ids = [self.probe_indexes[self.slot_key(slot)] for slot in slots]
            if any(i not in valid or len(names.get(i, '')) < 4 for i in ids):
                continue
            words = [names[i] for i in ids]
            if len(set(words)) != len(words) or words.count(target) != 1:
                continue
            # Additional readable name plates outside this profile's bands
            # disqualify a wider crop that could cross another participant cell.
            unexpected = False
            for i, text in names.items():
                if not text or i in ids:
                    continue
                x, y, _, _ = self.probes[i]['label']
                if not any(a <= x < a+w and b == y for a, b, w, h in (slot['label'] for slot in slots)):
                    unexpected = True
                    break
            if unexpected:
                continue
            slot = slots[words.index(target)]
            candidates[tuple(slot['camera'])] = slot
        if len(candidates) == 1:
            self.selected = next(iter(candidates.values()))
        return self.selected

    def compose_verified(self, frame, speaker_id, speaker_name, second):
        if not speaker_id or not name_key(speaker_name):
            return None
        slot = self._select(frame, name_key(speaker_name))
        if slot is None:
            self.last_slot = self.last_signature = None
            return None
        layout = {'cameras': [slot['camera']], 'labels': [slot['label']]}
        if layout != self.layout:
            self.layout = layout
            self.active = self.last_slot = self.last_signature = None
        if self.locate(frame, speaker_id, speaker_name, second) is None:
            return None
        camera = crop(frame, slot['camera'])
        factor = min(self.width/camera.shape[1], self.height/camera.shape[0])
        w, h = min(self.width, round(camera.shape[1]*factor)), min(self.height, round(camera.shape[0]*factor))
        canvas = self.background.copy()
        x, y = (self.width-w)//2, (self.height-h)//2
        canvas[y:y+h, x:x+w] = self.cv.resize(camera, (w, h), interpolation=self.cv.INTER_CUBIC)
        return canvas
