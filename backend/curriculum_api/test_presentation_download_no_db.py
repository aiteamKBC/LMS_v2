from io import BytesIO
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from tempfile import TemporaryDirectory
from pathlib import Path
from .presentation_download import download
from . import pptx_slides
from urllib3.exceptions import SSLError


class Client:
    def __init__(self, data, changed=False, short=False):
        self.data,self.changed,self.short=data,changed,short
        self.ranges=[]
    def get_blob_properties(self):return SimpleNamespace(size=len(self.data),etag='verified')
    def download_blob(self,offset,length):
        self.ranges.append((offset,length))
        return SimpleNamespace(properties=SimpleNamespace(etag='changed' if self.changed else 'verified'),
            readall=lambda:self.data[offset:offset+length-(1 if self.short else 0)])


class PresentationDownloadTests(TestCase):
    def test_exact_bytes_order_and_nonoverlapping_ranges(self):
        data=bytes(range(256))*11
        client=Client(data); out=BytesIO()
        with patch('curriculum_api.presentation_download.CHUNK_BYTES',256):download(client,out)
        self.assertEqual(out.getvalue(),data)
        self.assertEqual(sorted(client.ranges),[(n,256) for n in range(0,len(data),256)])
    def test_changed_object_and_short_range_fail_closed(self):
        for client in (Client(b'abc',changed=True),Client(b'abc',short=True)):
            with self.assertRaises(ValueError):download(client,BytesIO())
    def test_change_at_end_is_not_accepted(self):
        client=Client(b'abc')
        with patch.object(client,'get_blob_properties',side_effect=[SimpleNamespace(size=3,etag='verified'),SimpleNamespace(size=3,etag='changed')]),self.assertRaises(ValueError):
            download(client,BytesIO())

    def test_transport_failure_retries_only_the_failed_range_and_closes_it(self):
        client=Client(b'abc');out=BytesIO()
        from unittest.mock import Mock
        failed=Mock(properties=SimpleNamespace(etag='verified'))
        failed.readall.side_effect=SSLError('record layer failure')
        original=client.download_blob
        with patch.object(client,'download_blob',side_effect=[failed,original(0,3)]) as fetch:
            download(client,out)
        self.assertEqual(out.getvalue(),b'abc');self.assertEqual(fetch.call_count,2)
        failed.close.assert_called_once()

    def test_retry_is_bounded_and_never_accepts_identity_or_length_failure(self):
        client=Client(b'abc')
        with patch.object(client,'download_blob',side_effect=SSLError('unavailable')) as fetch,self.assertRaises(SSLError):
            download(client,BytesIO())
        self.assertEqual(fetch.call_count,2)
        for client in (Client(b'abc',changed=True),Client(b'abc',short=True)):
            with patch.object(client,'download_blob',wraps=client.download_blob) as fetch,self.assertRaises(ValueError):
                download(client,BytesIO())
            self.assertEqual(fetch.call_count,1)

    def test_render_cache_reuses_verified_version_and_invalidates_replacement(self):
        with TemporaryDirectory() as directory:
            root=Path(directory); source=root/'source.pptx';source.write_bytes(b'fixture')
            from curriculum_api.catalogue.infrastructure import presentation_cache
            with patch.object(presentation_cache,'render_root',return_value=root/'cache'), \
                 patch('curriculum_api.upload_storage.content_stamp',return_value='azure:7:v1') as stamp, \
                 patch.object(presentation_cache,'_deck_model',return_value={'slideCount':50,'slides':[]}) as build:
                first=pptx_slides.render_uploaded_deck('deck.pptx',source,stamp='azure:7:v1')
                self.assertEqual(pptx_slides.deck_model_for_stamp('deck.pptx','azure:7:v1'),first)
                pptx_slides.render_uploaded_deck('deck.pptx',source,stamp='azure:7:v1')
                build.assert_called_once()
                self.assertIsNone(pptx_slides.deck_model_for_stamp('deck.pptx','azure:7:v2'))
                self.assertIsNone(pptx_slides.deck_model_for_stamp('deck.pptx',None))
                stamp.return_value='azure:7:v2'
                with self.assertRaises(pptx_slides.UnsupportedDeck):
                    pptx_slides.render_uploaded_deck('deck.pptx',source,stamp='azure:7:v1')
                pptx_slides.render_uploaded_deck('deck.pptx',source,stamp='azure:7:v2')
                self.assertEqual(build.call_count,2)
