"""Unit tests for source identity, routing, signing and the no-copy policy."""
import base64
from hashlib import sha256
import os
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch,Mock
from uuid import UUID
from qms_api.quality_stream.client import StreamError
from qms_api.quality_stream import reuse as r

GUID=UUID('7b520320-39f4-4921-b92f-31dacb19b2c7')
SHA=sha256(b'synthetic video').hexdigest()
SRC=r.Library('Coaches',22)
ENV={r.PREFIX+'SOURCES':'LiveSessions=11,Coaches=22,Other=33',
     r.PREFIX+'SRC_22_READ_KEY':'only-a-fixture',
     r.PREFIX+'SRC_22_EMBED_TOKEN_KEY':'synthetic-embed-fixture',
     r.PREFIX+'SRC_22_PRIVATE_CONFIRMED':'true'}


def item(pk=22,value=SHA):
    return dict(videoLibraryId=pk,guid=str(GUID),originalHash=value,hasOriginal=False,status=4,title='Fixture')


@patch.dict(os.environ,ENV)
class ReuseTests(TestCase):
    def test_routing(self):
        self.assertEqual(r.libraries('coaching')[0],SRC)
        self.assertEqual(r.libraries('live')[0].number,11)
        for value in ('Hub=857938','Other=33,Test=33','Other=33,other=22'):
            with patch.dict(os.environ,{r.PREFIX+'SOURCES':value}),self.assertRaises(StreamError):
                r.libraries('live')

    def test_library_not_allowlisted(self):
        with self.assertRaises(StreamError):
            r.source_for(888)
        with self.assertRaises(StreamError):
            r.source_for(22,'LiveSessions')

    def test_source_key_is_not_an_upload_key(self):
        with patch.dict(os.environ,{r.PREFIX+'SRC_22_EMBED_TOKEN_KEY':SRC.read_key()}),self.assertRaises(StreamError):
            SRC.signing_key()
        with patch.dict(os.environ,{r.PREFIX+'SRC_22_PRIVATE_CONFIRMED':'false'}),self.assertRaises(StreamError):
            SRC.signing_key()

    def test_encoded_only_and_no_download(self):
        with patch.object(r.Library,'read',return_value=item()) as fetch:
            self.assertFalse(r.verified_source(SRC,GUID,SHA)['hasOriginal'])
            fetch.assert_called_once_with(GUID)

    def test_missing_digest_no_title_matching(self):
        for value in ('',None,'Fixture','b'*64):
            with patch.object(r.Library,'read',return_value=item(value=value)),self.assertRaises(StreamError):
                r.verified_source(SRC,GUID,SHA)
        self.assertEqual(r.checksum(SHA.upper()),SHA)
        self.assertEqual(r.checksum(base64.b64encode(bytes.fromhex(SHA)).decode()),SHA)

    def test_repeated_and_incomplete_pages_block_upload(self):
        for data in (dict(currentPage=1,totalItems=2,items=[]),
                     dict(currentPage=1,totalItems=2,items=[item(),item()]),
                     dict(currentPage=1,totalItems=1,items=[item(pk=11)])):
            with self.assertRaises(StreamError):
                r.matches(22,lambda params:data,SHA)

    @patch('qms_api.quality_stream.reuse.require_map')
    @patch('qms_api.quality_stream.reuse.find_source',return_value=None)
    def test_sessions_never_take_upload_path(self,lookup,ready):
        for route in ('live','coaching'):
            service=Mock()
            service._existing.return_value=None
            service._route.return_value=route
            service.db.execute.return_value.fetchall.return_value=[]
            grant=SimpleNamespace(actor=str(GUID),asset=SimpleNamespace(kind='recording',source_id=GUID),
                                  digest=SHA)
            with self.assertRaisesRegex(StreamError,'no_match_session_not_uploaded'):
                r.publish(service,grant)
            service.submit.assert_not_called()
            self.assertEqual(service.client.mock_calls,[])

    def test_ambiguous_source_requires_manual_guid(self):
        with patch.object(r,'matches',return_value=([item(),item()],0)),self.assertRaisesRegex(
                StreamError,'ambiguous_source'):
            r.find_source('coaching',SHA)

    def test_kbc_default_libraries_and_preference(self):
        with patch.dict(os.environ,{},clear=True):
            self.assertEqual(r.libraries('live'),[r.Library('Curriculum',798153),r.Library('Coaches',822010)])
            self.assertEqual(r.libraries('coaching')[0],r.Library('Coaches',822010))
            with patch.dict(os.environ,{r.PREFIX+'SOURCES':'off'}),self.assertRaises(StreamError):
                r.libraries('live')
        with patch.dict(os.environ,{r.PREFIX+'SOURCES':'LiveSessions=11,Coaches=822010,Curriculum=798153'}):
            self.assertEqual(r.libraries('live')[0].number,798153)

    def test_title_order_never_uses_upload_order(self):
        for title,n in [('Session 10',10),('Live_Session_02.mp4',2),('الجلسة ٣',3),
                        ('Session #07',7),('Module 1 • Session No. 4',4),('Week 16',None),
                        ('Session 2 / 3',None),('Session 1 and Session 5',None),('3. Intro',None),
                        ('Session 2026',None),('Session 1.2',None),('Session 2B',None),('Recession 2',None)]:
            self.assertEqual(r.session_number(title),n,title)
        self.assertEqual(r.label('Test\033\nTitle',25),'Test Title')
        self.assertIsNone(r.label('https://secret.example',64))

    def test_external_names_must_match_library_and_collection(self):
        with patch.object(r.Library,'collections',return_value=dict(videoLibraryId=22,guid=str(GUID),name='Risk')):
            self.assertEqual(r.describe(SRC,dict(collectionId=str(GUID),title='Session 02')),
                             (GUID,'Risk','Session 02'))
        for pk,uid in [(11,GUID),(22,UUID(int=1))]:
            with patch.object(r.Library,'collections',return_value=dict(
                    videoLibraryId=pk,guid=str(uid),name='Wrong')),self.assertRaises(StreamError):
                r.subject(SRC,GUID)
        self.assertEqual(r.describe(SRC,{}),(None,None,None))

    def test_scoped_collection_filter(self):
        other=UUID(int=2)
        data=dict(currentPage=1,totalItems=3,items=[
            dict(item(),collectionId=str(GUID),title='Session 10'),
            dict(item(),collectionId=str(GUID),guid=str(other),title='Session 2'),
            dict(item(),collectionId=str(GUID),guid=str(UUID(int=3)),title='Unsorted')])
        with patch.object(r,'transport',return_value=data) as request:
            self.assertEqual([n for n,*_ in r.browse_sessions(SRC,GUID)],[2,10,None])
            self.assertEqual(request.call_args.args,('GET','https://video.bunnycdn.com/library/22/videos'))
            self.assertEqual(request.call_args.kwargs['params']['collection'],str(GUID))
            with self.assertRaises(StreamError):
                r.browse_sessions(SRC,other)
