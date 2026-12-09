"""Encode synthetic Teams-style streams; no provider or database access."""
from pathlib import Path
import subprocess
import tempfile
import unittest

import cv2
import imageio_ffmpeg

from ...tutor_video_pipeline import encoder_command
from ...tutor_video_vision import PrivacyReview


class TutorVideoEncodingTests(unittest.TestCase):
    def encode(self, *, audio_seconds, duration=3, offset=0, fps=16):
        ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
        with tempfile.TemporaryDirectory() as folder:
            source, output = (Path(folder) / name for name in ('source.mp4', 'output.mp4'))
            subprocess.run([ffmpeg, '-v', 'error', '-f', 'lavfi', '-i',
                f'color=c=black:s=320x180:r={fps}:d=5', '-f', 'lavfi', '-i',
                f'sine=frequency=440:duration={audio_seconds}', '-c:v', 'libx264',
                '-c:a', 'aac', str(source)], check=True, capture_output=True, timeout=30)
            frames = round(duration * fps)
            process = subprocess.Popen(encoder_command(ffmpeg, source, output, 320, 180,
                fps, frames, offset=offset), stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            _, error = process.communicate(bytes(320 * 180 * 3 * frames), timeout=30)
            self.assertEqual(process.returncode, 0, 'Synthetic encoding must succeed')
            cap = cv2.VideoCapture(str(output))
            self.assertEqual(int(cap.get(cv2.CAP_PROP_FRAME_COUNT)), frames)
            self.assertAlmostEqual(cap.get(cv2.CAP_PROP_FPS), fps, places=3)
            self.assertEqual((int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)),
                              int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))), (320, 180))
            cap.release()
            # Audio cannot extend a short sample to the source lecture's length.
            check = subprocess.run([ffmpeg, '-nostdin', '-v', 'error', '-xerror', '-i',
                str(output), '-progress', 'pipe:1', '-f', 'null', '-'],
                check=True, capture_output=True, text=True, timeout=30)
            times = [int(line.partition('=')[2]) / 1e6 for line in check.stdout.splitlines()
                     if line.startswith('out_time_us=')]
            self.assertLessEqual(max(times), duration + .2)

    def test_shorter_audio_does_not_discard_valid_video_frames(self):
        self.encode(audio_seconds=1)

    def test_longer_audio_is_bounded_to_the_prepared_sample(self):
        self.encode(audio_seconds=5)

    def test_seeked_sample_keeps_all_its_frames(self):
        self.encode(audio_seconds=5, offset=1, duration=2)

    def test_fractional_source_fps_is_preserved(self):
        self.encode(audio_seconds=1, fps=16000/1001)

    def test_failure_diagnostics_accept_only_known_finite_measurements(self):
        error = PrivacyReview('example', diagnostics={'measured_frames': 47,
            'expected_frames': 48, 'source_fps': float('nan'), 'name': 'private',
            'measured_width': 'private', 'screen_frames': True})
        self.assertEqual(error.diagnostics, {'measured_frames': 47, 'expected_frames': 48})
        self.assertNotIn('private', str(error))
