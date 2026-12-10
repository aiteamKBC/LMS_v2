"""The reader must never fetch media or expand an unbounded object."""
import gzip
import io
import json
import unittest
from unittest.mock import Mock,patch

import video_worker_aws as reader


class ReaderTests(unittest.TestCase):
    def test_only_exact_health_object_is_read_and_stream_is_closed(self):
        body=io.BytesIO(gzip.compress(json.dumps({'synthetic':True}).encode()))
        client=Mock();client.get_object.return_value={'Body':body,'ContentEncoding':'gzip'}
        with patch.object(reader,'s3_client',return_value=client):
            self.assertEqual(reader.read_snapshot(),{'synthetic':True})
        client.get_object.assert_called_once_with(Bucket=reader.BUCKET,Key=reader.KEY)
        self.assertTrue(body.closed)

    def test_large_wire_or_compressed_expansion_is_rejected_without_exporting_content(self):
        for content,encoding in ((b'PRIVATE'*(reader.MAX_BYTES//7+1),''),
            (gzip.compress(b'PRIVATE'*(reader.MAX_JSON_BYTES//7+1)),'gzip')):
            body=io.BytesIO(content);client=Mock();client.get_object.return_value={'Body':body,'ContentEncoding':encoding}
            with patch.object(reader,'s3_client',return_value=client),self.assertRaises(ValueError) as caught:
                reader.read_snapshot()
            self.assertTrue(body.closed);self.assertNotIn('PRIVATE',str(caught.exception))


if __name__=='__main__':unittest.main()
