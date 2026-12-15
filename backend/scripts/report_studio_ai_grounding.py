"""Summarize saved live evidence only; no network, SDK or database access."""
import json
from pathlib import Path
import re
import statistics

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / 'docs/frontend-features/studio-ai/grounding-acceptance'
live = json.loads((OUT / 'live-results.json').read_text(encoding='utf-8'))
materials = {m['id']: m for m in json.loads((OUT / 'proposed-excerpts.json').read_text(encoding='utf-8'))['materials']}
fixtures = json.loads((OUT / 'browser-fixtures.json').read_text(encoding='utf-8'))
browser = json.loads((OUT / 'browser/browser-results.json').read_text(encoding='utf-8'))
continuation = json.loads((OUT / 'browser-continuation/browser-results.json').read_text(encoding='utf-8'))
assert len(live['turns']) == 8 and len(live['requests']) <= 18
assert all(r['store'] is False and r['usage'] for r in live['requests'])
rows, cards, markers, unique = [], 0, 0, set()
responses = ['# Actual AI-03 responses', '', 'Verbatim model text below. Turns 1 and 7 completed by continuing recorded planning/tool results after a harness-only failure. Original failures remain in `live-results.json`. No new user turn was added.', '']
for turn in live['turns']:
    number = turn['number']
    events = turn.get('continuationEvents') or turn['events']
    done = next(e for e in events if e['type'] == 'done')
    answer = ''.join(e['text'] for e in events if e['type'] == 'delta')
    cited = re.findall(r'\[(S\d+)\]', answer)
    assert set(cited) == {s['id'] for s in done['sources']}
    markers += len(cited)
    for source in done['sources']:
        m = materials[source['componentId']]
        assert source['title'] == m['title'] and source['moduleId'] == m['module_catalogue_id']
        assert source['physicalWeekId'] == m['week_id']
        assert source['weekId'] == f"slot:{m['module_catalogue_id']}:{m['week_number']}"
        assert source['reference'] == ('Transcript' if m['field'] == 'transcript' else 'Reading')
        assert source['action']['componentId'] == m['id'] and source['action']['moduleId'] == source['moduleId'] and source['action']['weekId'] == source['weekId']
        if m['sectionId']:
            assert source['pointId'] == f"section:{m['sectionId']}" and source['pointTitle'] == m['sectionTitle']
        else:
            fixture = next(f for f in fixtures if f['plan']['modules'][0]['id'] == m['module_catalogue_id'])
            point = next(p for p in fixture['points']['weeks'][m['week_id']]['points'] if m['id'] in p['componentIds'])
            assert source['pointId'] == point['id'] and source['pointTitle'] == point['title']
        unique.add(m['id']); cards += 1
    requests = [r for r in live['requests'] if r['turn'] == number]
    row = dict(turn=number, requests=len(requests), inputTokens=sum(r['usage']['prompt_tokens'] for r in requests),
        outputTokens=sum(r['usage']['completion_tokens'] for r in requests),
        cachedInputTokens=sum(r['usage']['prompt_tokens_details']['cached_tokens'] for r in requests),
        firstTextSeconds=turn.get('firstTextSeconds'), endpointSeconds=turn['totalSeconds'],
        browserSeconds=browser['turns'][number-1]['browserCompletionSeconds'],
        retrievalMs=done['metrics']['retrievalMs'], citationCards=len(done['sources']))
    if 'continuationEvents' in turn:
        row.update(continuationFirstTextSeconds=turn['continuationFirstTextSeconds'],
            continuationEndpointSeconds=turn['continuationTotalSeconds'],
            continuationBrowserSeconds=continuation['turns'][number-1]['browserCompletionSeconds'])
    rows.append(row)
    responses.extend([f'## Turn {number}', '', turn['prompt'], '', '```text', answer, '```', ''])
    for source in done['sources']:
        responses.append(f"- [{source['id']}] {source['title']} — {source['pointTitle']} — {source['reference']} — `{source['componentId']}`")
    responses.append('')
(OUT / 'actual-responses.md').write_text('\n'.join(responses), encoding='utf-8')
summary = dict(model=live['configuredModel'], returnedModels=sorted({r['returnedModel'] for r in live['requests']}),
    userTurns=8, providerRequests=len(live['requests']), inputTokens=sum(r['inputTokens'] for r in rows),
    outputTokens=sum(r['outputTokens'] for r in rows), cachedInputTokens=sum(r['cachedInputTokens'] for r in rows),
    usageReports=len(live['requests']), sourceIdentity=dict(correct=cards,total=cards,markers=markers,uniqueResources=len(unique)),
    perTurn=rows, extraction=dict(samples=len(live['extraction']),
        medianMs=statistics.median(e['ms'] for e in live['extraction']), maximumMs=max(e['ms'] for e in live['extraction']),
        scope='Normalization of approved text only; no live database, PDF download or PDF extraction measurement'),
    baseline=dict(turns=2,requests=8,inputTokens=14165,outputTokens=362,browserSeconds=[10.194,5.069]),
    caveats=['Turns 1 and 7 initially failed in the harness; continuation timings exclude debugging downtime and are separate.',
        'Turn 5 adds an internal-assets explanation not explicit in the short excerpt; source identity is correct but claim support is partial.',
        'Turn 8 honestly declines an unavailable transcript but does not perform the requested exact lookup.',
        'Synthetic assignments and services; no production enrolment, storage, progress-write or invoice verification.'])
(OUT / 'measurements.json').write_text(json.dumps(summary,indent=2),encoding='utf-8')
print(json.dumps(summary,indent=2))
