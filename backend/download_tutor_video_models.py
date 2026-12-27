"""Build-time, SHA256-verified OpenCV models; no runtime model downloads."""
import argparse
import hashlib
from pathlib import Path
from urllib.request import urlopen

MODELS = [
    ('face_detection_yunet', 'face_detection_yunet_2023mar.onnx', 232589,
     '8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4'),
    ('face_recognition_sface', 'face_recognition_sface_2021dec.onnx', 38696353,
     '0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79'),
]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--directory', default='/opt/tutor-video/models')
    args = parser.parse_args()
    root = Path(args.directory)
    root.mkdir(parents=True, exist_ok=True)
    for group, filename, size, expected in MODELS:
        target = root / filename
        if not target.exists() or hashlib.sha256(target.read_bytes()).hexdigest() != expected:
            url = 'https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models/' + group + '/' + filename
            with urlopen(url, timeout=120) as response:
                data = response.read(size + 1)
            if len(data) != size or hashlib.sha256(data).hexdigest() != expected:
                raise RuntimeError('Tutor video model checksum mismatch.')
            target.write_bytes(data)
        with urlopen('https://raw.githubusercontent.com/opencv/opencv_zoo/main/models/' + group + '/LICENSE', timeout=30) as response:
            (root / (group + '-LICENSE')).write_bytes(response.read(32768))
        print('Verified tutor video model:', filename, flush=True)


if __name__ == '__main__':
    main()
