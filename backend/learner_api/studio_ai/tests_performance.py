"""Synthetic local measurements, explicitly not live-provider latency/billing."""
import json
from pathlib import Path
import statistics
import time
from unittest.mock import MagicMock, patch
from django.test import SimpleTestCase, override_settings
from knowledge_base.tokens import count_tokens, exact
from .tests import toolset
from .tests_content import row, stream, chunk, tool_call
from . import sources
from .agent import stream_answer, encoded
from .tools import compact_context


@override_settings(STUDIO_AI_CONTENT_PROVIDER_ENABLED=True)
class PerformanceMeasurements(SimpleTestCase):
    def test_synthetic_request_counts_and_local_measurements(self):
        measurements = []
        for scenario in ('metadata', 'retrieval', 'definition'):
            runs = []
            for _ in range(10):
                requests = []
                client = MagicMock(); client.with_options.return_value = client
                def create(**kwargs):
                    requests.append(json.loads(encoded(kwargs)))
                    if scenario == 'retrieval' and len(requests) == 1:
                        return stream([chunk(calls=[tool_call('search_week_content', {'query': 'risk', 'point_id': '', 'component_id': ''})], finish='tool_calls')])
                    return stream([chunk('Residual risk remains after controls [S1].' if scenario != 'metadata' else 'You are viewing Week 2.'), chunk(finish='stop')])
                client.chat.completions.create.side_effect = create
                with patch.object(sources, 'read_rows', return_value=[row()]):
                    started = time.perf_counter()
                    events = list(stream_answer(client, 'mock-provider', toolset(), [{'role': 'user', 'content': 'Compare inherent and residual risk' if scenario == 'retrieval' else 'What is residual risk?' if scenario == 'definition' else 'Which week?'}]))
                    total = (time.perf_counter() - started) * 1000
                metrics = events[-1]['metrics']
                self.assertEqual(len(requests), 2 if scenario == 'retrieval' else 1)
                runs.append(dict(totalLocalMs=total, firstTextLocalMs=metrics['firstTokenMs'],
                    retrievalLocalMs=metrics['retrievalMs'], requests=len(requests),
                    serializedInputTokens=sum(count_tokens(encoded(r)) for r in requests),
                    outputTextTokens=count_tokens(''.join(e.get('text', '') for e in events))))
            measurements.append({'scenario': scenario, 'runs': len(runs),
                'median': {key: round(statistics.median(r[key] for r in runs), 3) for key in runs[0]}})
        tools = toolset()
        result = dict(provider='mocked, zero external calls', database='dummy, connections denied',
            tokenMethod='local cl100k_base serialization count; not API billing' if exact() else 'local character estimate; not API billing',
            caveat='Local CPU timings exclude real provider, remote storage and database latency. Serialized token counts omit provider framing.',
            measurements=measurements,
            fullMetadataBytes=len(encoded({k:v for k,v in tools.context.items() if not k.startswith('_')}).encode()),
            compactMetadataBytes=len(encoded(compact_context(tools.context)).encode()))
        output = Path(__file__).resolve().parents[3] / 'docs/frontend-features/studio-ai/ai03-evidence'
        output.mkdir(parents=True, exist_ok=True)
        (output / 'synthetic-performance.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
