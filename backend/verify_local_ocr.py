"""Populate lazy OCR weights, then prove inference works without downloads.

Run once as root while building the image, then with --offline as the actual
unprivileged container user. A constructor alone no longer loads RapidOCR 3.10.
Uses synthetic text only; no Django, credentials or application data.
"""
import argparse
from contextlib import nullcontext
from unittest.mock import patch


def verify(*, offline=False):
    import cv2
    import numpy as np
    from rapidocr import ModelType, RapidOCR
    cv2.setNumThreads(2)
    image = np.full((140, 700, 3), 255, dtype=np.uint8)
    cv2.putText(image, 'Example Tutor', (20, 100), cv2.FONT_HERSHEY_SIMPLEX,
                2, (0, 0, 0), 3, cv2.LINE_AA)
    # Same tiny models as assignment scans and tutor camera-name matching.
    with (patch('socket.socket.connect', side_effect=RuntimeError('OCR build verification forbids network'))
          if offline else nullcontext()):
        engine = RapidOCR(params={'Global.use_cls': False, 'Global.log_level': 'warning',
            'Det.model_type': ModelType.TINY, 'Rec.model_type': ModelType.TINY,
            'EngineConfig.onnxruntime.intra_op_num_threads': 2,
            'EngineConfig.onnxruntime.inter_op_num_threads': 1})
        result = engine(image)  # Actual inference loads detection, recognition and dictionaries.
    recognized = ''.join(ch for text in result.txts or [] for ch in text.casefold() if ch.isalnum())
    if recognized != 'exampletutor':
        raise RuntimeError('The bundled local OCR could not read its synthetic build sample')
    print('Local OCR inference verified' + (' offline as the container user.' if offline else '; models cached.'))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--offline', action='store_true')
    verify(offline=parser.parse_args().offline)
