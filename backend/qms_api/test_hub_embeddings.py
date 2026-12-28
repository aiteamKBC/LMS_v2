"""Offline tests for MCM retrieval. Model installation has its own CPU smoke check."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from . import hub_embeddings
from .hub_library import Library, teaching_context
from .hub_retrieval import rank


class NeuralRetrievalTests(TestCase):
    def setUp(self):
        self.task = [dict(kind='submission', text='Reduce staff turnover')]
        self.passages = [dict(kind='reading', text=text, component=str(i), source=str(i), codes=set())
                         for i, text in enumerate(['Food storage', 'Employee retention strategies'])]

    def test_neural_match_is_not_a_skill_link_and_never_embeds_unrelated_context(self):
        scorer = Mock(return_value=[0, .61])
        materials = self.task + [dict(kind='modelSolution', text='Reference answer')]
        first, second = rank(self.passages, materials, [], 'Private speech about food', semantic=scorer)
        scorer.assert_called_once_with(['Reduce staff turnover'], [p['text'] for p in self.passages])
        self.assertEqual(first['source'], '1')
        self.assertEqual(first['via'], ['neural'])
        self.assertEqual(first['sharedKsb'], [])
        self.assertEqual(second['via'], [])

    def test_only_scoped_lesson_text_is_encoded(self):
        scope = dict(programme='p', module='m', week='w')
        row = dict(scope, component='c', type='reading', config={'readingContent': 'Staff retention'})
        rows = [row] + [dict(row, component=k, config={'readingContent': 'Unrelated'}, **{k: 'x'})
                        for k in scope]
        with patch('qms_api.hub_library.lms', return_value=rows), patch(
                'qms_api.hub_library.HubMaterial.objects.in_bulk', return_value={}), patch(
                'qms_api.hub_library.similarities', return_value=[.65]) as scorer:
            passages, _ = teaching_context(Library(), scope, 'cutoff', self.task)
        scorer.assert_called_once_with(['Reduce staff turnover'], ['Staff retention'])
        self.assertEqual(passages[0]['via'], ['lexical', 'neural'])

    def test_no_neural_query_from_speech_or_ksb_code_alone(self):
        scorer = Mock()
        rank(self.passages, [dict(kind='mappedKsb', text='K1')], [], 'Food storage', semantic=scorer)
        scorer.assert_not_called()

    def test_no_model_keeps_existing_channels(self):
        query = [dict(kind='brief', text='Food')]
        expected = rank(self.passages, query, [], '')
        with TemporaryDirectory() as folder, patch.object(hub_embeddings, 'DIRECTORY', Path(folder) / 'absent'):
            hub_embeddings.encoder.cache_clear()
            self.addCleanup(hub_embeddings.encoder.cache_clear)
            with self.assertLogs(hub_embeddings.__name__, level='WARNING'):
                actual = rank(self.passages, query, [], '', semantic=hub_embeddings.similarities)
        self.assertEqual(actual, expected)
        self.assertEqual(actual[0]['via'], ['lexical'])

    def test_unverified_weights_fail_closed(self):
        with self.assertRaisesRegex(ValueError, 'checksum'):
            hub_embeddings.verify('model.onnx', b'Invalid')
