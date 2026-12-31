"""Exercise actual Windows sharing, including safe failure on an active writer."""
import tempfile
import unittest
from pathlib import Path

from ksb45_source_window import SourceWindow


class SourceWindowTests(unittest.TestCase):
    def test_readers_continue_writes_and_replacement_wait_until_release(self):
        with tempfile.TemporaryDirectory() as folder:
            source=Path(folder)/'source.py'
            source.write_text('original')
            with SourceWindow([source]):
                self.assertEqual(source.read_text(),'original')
                with self.assertRaises(OSError):
                    source.write_text('changed')
                with self.assertRaises(OSError):
                    source.unlink()
            source.write_text('changed')
            self.assertEqual(source.read_text(),'changed')

    def test_active_writer_is_not_interrupted(self):
        with tempfile.TemporaryDirectory() as folder:
            source=Path(folder)/'source.py'
            with source.open('w') as writer:
                writer.write('before')
                writer.flush()
                with self.assertRaises(OSError):
                    with SourceWindow([source]):
                        self.fail('An active writer must prevent the window')
                writer.write('after')
            self.assertEqual(source.read_text(),'beforeafter')


if __name__=='__main__':
    unittest.main(verbosity=2)
