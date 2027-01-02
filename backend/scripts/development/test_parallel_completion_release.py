"""Synthetic release checks. No SSH, systemctl, Django or application DB."""
import base64
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import parallel_completion_release as release

class ReleaseTests(unittest.TestCase):
    def setUp(self):
        folder=TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root=Path(folder.name)
        self.state=self.root/'state.json'
        self.bundle={'files':[]}
        for relative in sorted(release.FILES):
            target=self.root/relative;target.parent.mkdir(parents=True,exist_ok=True)
            old=b'VALUE = 1\n';new=b'VALUE = 2\n';target.write_bytes(old)
            self.bundle['files'].append(dict(path=relative,before_sha256=release.digest(old),
                after_sha256=release.digest(new),content_b64=base64.b64encode(new).decode()))

    def contents(self):
        return [(self.root/p).read_bytes() for p in sorted(release.FILES)]

    def test_release_and_rollback_restore_exact_bytes(self):
        before=self.contents()
        release.apply(self.root,self.bundle,self.state)
        self.assertEqual(self.contents(),[b'VALUE = 2\n']*len(release.FILES))
        release.rollback(self.root,self.state)
        self.assertEqual(self.contents(),before)

    def test_changed_preimage_prevents_every_write(self):
        (self.root/self.bundle['files'][1]['path']).write_bytes(b'CONCURRENT = 3\n')
        before=self.contents()
        with self.assertRaisesRegex(RuntimeError,'preimage'):
            release.apply(self.root,self.bundle,self.state)
        self.assertEqual(self.contents(),before)

    def test_concurrent_change_blocks_rollback_without_overwriting_other_files(self):
        release.apply(self.root,self.bundle,self.state)
        (self.root/self.bundle['files'][1]['path']).write_bytes(b'CONCURRENT = 3\n')
        before=self.contents()
        with self.assertRaisesRegex(RuntimeError,'Concurrent'):
            release.rollback(self.root,self.state)
        self.assertEqual(self.contents(),before)

    def test_partial_failure_restores_all_preimages(self):
        original=release.atomic_bytes
        count=0
        def fail_once(*args):
            nonlocal count
            count+=1
            if count==2:raise OSError('synthetic atomic replacement failure')
            return original(*args)
        before=self.contents()
        with patch.object(release,'atomic_bytes',side_effect=fail_once):
            with self.assertRaises(OSError):release.apply(self.root,self.bundle,self.state)
        self.assertEqual(self.contents(),before)

    def test_corrupt_payload_is_rejected_before_writes(self):
        self.bundle['files'][0]['content_b64']=base64.b64encode(b'UNREVIEWED = 4\n').decode()
        before=self.contents()
        with self.assertRaises(RuntimeError):release.apply(self.root,self.bundle,self.state)
        self.assertEqual(self.contents(),before)

    def test_extra_or_outside_file_is_rejected(self):
        self.bundle['files'][0]['path']='../unrelated.py'
        before=self.contents()
        with self.assertRaises(RuntimeError):release.apply(self.root,self.bundle,self.state)
        self.assertEqual(self.contents(),before)

if __name__=='__main__':unittest.main()
