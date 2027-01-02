"""Fast unit tests. No service credentials, network requests, database or process calls."""
from unittest import TestCase
from unittest.mock import patch

from qms_api.quality_stream.client import StreamError
from qms_api.quality_stream.studio_media import plan, reviewed, suggestion

CUES=[dict(start=0,end=2500,text='Excellent work.'),
      dict(start=2600,end=4600,text='Test.'),
      dict(start=4700,end=8000,text='I did not receive feedback.')]
ITEM=dict(first=0,last=1,kind='explicit_praise',approved=True,sentence_complete=True)


class StudioTests(TestCase):
    def test_suggestions(self):
        self.assertEqual(suggestion('Excellent work.'),'positive')
        self.assertEqual(suggestion('I did not receive feedback.'),'negative')
        self.assertEqual(suggestion('الشرح مش واضح.'),'negative')
        for text in ('Excellent work?', 'If the session was not helpful.', 'Good afternoon.',
                     'I did not receive feedback but the session was useful.'):
            self.assertIsNone(suggestion(text))

    def test_valid_passage(self):
        first=reviewed([ITEM],CUES,9000)[0]
        self.assertEqual((first.start,first.end,first.polarity),(0,4600,'positive'))

    def test_reject_ambiguous_or_unsafe_passages(self):
        for change in [dict(approved=False),dict(sentence_complete=False),dict(first=-1),
                       dict(last=3),dict(first=True),dict(polarity='negative'),dict(kind='other')]:
            with self.subTest(change=change),self.assertRaises(StreamError):
                reviewed([{**ITEM,**change}],CUES,9000)
        for items in [[],[ITEM,ITEM],[dict(ITEM,last=2)]]:
            with self.assertRaises(StreamError):
                reviewed(items,CUES,8000)

    def test_cut_clock(self):
        for end in (300,46000):
            with self.assertRaises(StreamError):
                reviewed([dict(ITEM,last=0)],[dict(start=0,end=end,text='Test.')],50000)

    @patch('qms_api.quality_stream.studio_media.content',return_value=('a'*64,9000))
    def test_full_needs_approval(self,_content):
        stamp='2025-02-14T12:00:00+00:00'
        for kind,route in [('pr','coaching'),('mcm','coaching'),('live','live'),('general','general')]:
            start=None if kind=='general' else stamp
            with self.assertRaises(StreamError):
                plan('a.mp4',kind,start,False)
            self.assertEqual(plan('a.mp4',kind,start,True).full_route,route)

    @patch('qms_api.quality_stream.studio_media.content',return_value=('a'*64,9000))
    @patch('qms_api.quality_stream.studio_media.transcript',return_value=('b'*64,CUES))
    def test_auto_classifies_reviewed_ranges_only(self,_tx,_content):
        args=('a.mp4','pr','2025-02-14T12:00:00Z',False,'a.vtt')
        p=plan(*args,['auto:0-0','auto:2-2'])
        self.assertFalse(p.full)
        self.assertEqual([cut.polarity for cut in p.cuts],['positive','negative'])
        with self.assertRaises(StreamError):
            plan(*args,['auto:1-1'])
