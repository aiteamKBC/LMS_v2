"""Bounded, exact-pixel cached OCR for already located camera name bands."""
from collections import OrderedDict
import hashlib

from .tutor_video_policy import name_key


class NameReader:
    def __init__(self, cv, np, *, engine=None, cache_size=256):
        self.cv, self.np = cv, np
        self.engine = engine
        self.cache_size = cache_size
        self.lines = OrderedDict()
        self.grayscale_lines = OrderedDict()
        self.detections = OrderedDict()
        self.passes = 0

    def _engine(self):
        if self.engine is None:
            from rapidocr import ModelType, RapidOCR
            self.engine = RapidOCR(params={'Global.use_cls': False, 'Global.log_level': 'warning',
                'Det.model_type': ModelType.TINY, 'Rec.model_type': ModelType.TINY,
                'EngineConfig.onnxruntime.intra_op_num_threads': 2,
                'EngineConfig.onnxruntime.inter_op_num_threads': 1})
        return self.engine

    def _remember(self, cache, key, value):
        cache[key] = value
        cache.move_to_end(key)
        while len(cache) > self.cache_size:
            cache.popitem(last=False)

    def patches(self, frame, rectangles, *, preserve_gray=False):
        cv = self.cv
        result = []
        for x, y, width, height in rectangles:
            raw = frame[y:y+height, x:x+width]
            if raw.size == 0:
                result.append(None)
                continue
            gray = cv.cvtColor(raw, cv.COLOR_BGR2GRAY)
            _, binary = cv.threshold(gray, 160, 255, cv.THRESH_BINARY_INV)
            points = cv.findNonZero(255-binary)
            if points is None:
                result.append(None)
                continue
            a, b, w, h = cv.boundingRect(points)
            pixels = 255-gray if preserve_gray else binary
            binary = cv.copyMakeBorder(pixels[b:b+h, a:a+w], 3, 3, 3, 3,
                                      cv.BORDER_CONSTANT, value=255)
            result.append(binary)
        return result

    @staticmethod
    def key(patch):
        # Exact OCR input pixels, never an approximate image or name match.
        return (patch.shape, hashlib.blake2b(patch.tobytes(), digest_size=16).digest())

    def read(self, frame, rectangles):
        return self._read(self.patches(frame, rectangles), self.lines)

    def read_grayscale(self, frame, rectangles):
        """Retry the same located text without erasing dim letter strokes."""
        return self._read(self.patches(frame, rectangles, preserve_gray=True), self.grayscale_lines)

    def _read(self, patches, cache):
        missing = OrderedDict()
        for patch in patches:
            if patch is not None:
                key = self.key(patch)
                if key not in cache:
                    missing.setdefault(key, patch)
        if missing:
            cv = self.cv
            # rapidocr==3.10.0 exposes batched recognition of known text lines.
            # There is no need to detect text locations inside fixed name bands.
            data = self._engine().recognize_txt([cv.cvtColor(patch, cv.COLOR_GRAY2BGR)
                                                for patch in missing.values()])
            if (data.txts is None or data.scores is None or len(data.txts) != len(missing)
                    or len(data.scores) != len(missing)):
                raise RuntimeError('Camera-name recognition returned incomplete results.')
            self.passes += 1
            for key, word, score in zip(missing, data.txts, data.scores):
                self._remember(cache, key, name_key(word) if float(score) >= 0.80 else '')
        return {slot: cache.get(self.key(patch), '') for slot, patch in enumerate(patches)
                if patch is not None and cache.get(self.key(patch), '')}

    def detect(self, frame, rectangles):
        """Retain the previous detector as a cached retry for a difficult name."""
        cv, np = self.cv, self.np
        patches = self.patches(frame, rectangles)
        keys = tuple(self.key(patch) if patch is not None else None for patch in patches)
        if keys in self.detections:
            self.detections.move_to_end(keys)
            return dict(self.detections[keys])
        rows, result = [], {}
        for slot, patch in enumerate(patches):
            if patch is not None:
                rows.append((slot, patch))
        # Keep detection batches small enough that long canvases do not shrink
        # already small camera-name text. No source frame or slide is scanned.
        for begin in range(0, len(rows), 6):
            batch = rows[begin:begin+6]
            resized = [cv.resize(patch, (max(1, round(patch.shape[1]*64/patch.shape[0])), 64))
                       for _, patch in batch]
            width = max(patch.shape[1] for patch in resized)
            canvas = np.full((len(batch)*90, max(64, width), 3), 255, dtype=np.uint8)
            for row, patch in enumerate(resized):
                canvas[row*90:row*90+64, :patch.shape[1]] = cv.cvtColor(patch, cv.COLOR_GRAY2BGR)
            data = self._engine()(canvas, use_det=True, use_cls=False, use_rec=True)
            self.passes += 1
            words = {}
            if data.boxes is not None and data.txts is not None and data.scores is not None:
                for box, word, score in zip(data.boxes, data.txts, data.scores):
                    top, bottom = float(np.min(box[:, 1])), float(np.max(box[:, 1]))
                    row = int(top)//90
                    if (word.strip() and float(score) >= 0.80 and row == int(bottom)//90
                            and 0 <= row < len(batch)):
                        words.setdefault(row, []).append((float(np.min(box[:, 0])), word.strip()))
            for row, parts in words.items():
                result[batch[row][0]] = name_key(' '.join(word for _, word in sorted(parts)))
        self._remember(self.detections, keys, dict(result))
        return result
