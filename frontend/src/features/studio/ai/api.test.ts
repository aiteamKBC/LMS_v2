import { afterEach, expect, it, vi } from 'vitest';
import { askStudioAI, isAISource } from './api';

afterEach(() => vi.unstubAllGlobals());

it('accepts typed blocks from deterministic facts and rejects untrusted or malformed blocks', async () => {
  const block = { kind: 'progress', title: 'Progress', completed: 2, total: 4, percent: 50 };
  for (const event of [{ type: 'done', actions: [], blocks: [block] }, { type: 'done', actions: [], privateFacts: true, blocks: [{ ...block, percent: '50' }] }]) {
    fetchStream([JSON.stringify(event) + '\n']);
    await expect(askStudioAI('commercial', '42', selection, [], new AbortController().signal, vi.fn())).rejects.toThrow('invalid');
  }
  fetchStream([JSON.stringify({ type: 'done', actions: [], privateFacts: true, blocks: [block] }) + '\n']);
  const receive = vi.fn();
  await askStudioAI('commercial', '42', selection, [], new AbortController().signal, receive);
  expect(receive).toHaveBeenCalledWith(expect.objectContaining({ blocks: [block] }));
});
const selection = { moduleId: 'M1', weekId: 'slot:M1:2' };
function fetchStream(chunks: string[]) {
  const encoder = new TextEncoder();
  const mock = vi.fn().mockResolvedValueOnce(new Response(JSON.stringify({ csrfToken: 'synthetic-csrf' })))
    .mockResolvedValueOnce(new Response(new ReadableStream({ start(controller) {
      chunks.forEach(chunk => controller.enqueue(encoder.encode(chunk))); controller.close();
    } })));
  vi.stubGlobal('fetch', mock); return mock;
}
it('parses split streamed frames, includes CSRF, and sends only selection and bounded messages', async () => {
  const fetch = fetchStream(['{"type":"delta","text":"Hel', 'lo"}\n{"type":"done","actions":[]}\n']);
  const receive = vi.fn();
  await askStudioAI('commercial', '42', selection, [{ role: 'user', content: 'Hello' }], new AbortController().signal, receive);
  expect(receive.mock.calls).toEqual([[{ type: 'delta', text: 'Hello' }], [{ type: 'done', actions: [] }]]);
  expect(fetch.mock.calls[1][1].headers['X-CSRFToken']).toBe('synthetic-csrf');
  expect(JSON.parse(fetch.mock.calls[1][1].body)).toEqual({ selection, messages: [{ role: 'user', content: 'Hello' }] });
});
it.each([
  ['{"type":"delta","text":"Partial"}\n', 'interrupted'],
  ['{"type":"done","actions":[{"kind":"activity","url":"https://evil.test"}]}\n', 'invalid'],
  ['{"type":"error","message":"Please retry"}\n', 'Please retry'],
])('rejects incomplete or unsafe streams', async (payload, error) => {
  fetchStream([payload]);
  await expect(askStudioAI('commercial', '42', selection, [], new AbortController().signal, vi.fn())).rejects.toThrow(error);
});

it('validates citation identities and rejects foreign or URL-shaped actions', async () => {
  const source = { id: 'S1', title: 'KBC Risk', pointId: 'P2', pointTitle: 'Risk controls', pointNumber: 2,
    reference: 'PDF page 3', moduleId: 'M1', weekId: 'slot:M1:2', physicalWeekId: 'W2', componentId: 'R1',
    action: { kind: 'activity', moduleId: 'M1', weekId: 'slot:M1:2', componentId: 'R1', label: 'Open Reading Room' } };
  expect(isAISource(source)).toBe(true);
  expect(isAISource({ ...source, action: { ...source.action, componentId: 'foreign' } })).toBe(false);
  expect(isAISource({ ...source, action: { ...source.action, url: 'https://evil.test' } })).toBe(false);
  fetchStream([JSON.stringify({ type: 'done', actions: [], sources: [source] }) + '\n']);
  const receive = vi.fn();
  await askStudioAI('commercial', '42', selection, [], new AbortController().signal, receive);
  expect(receive).toHaveBeenCalledWith({ type: 'done', actions: [], sources: [source] });
});

it.each(['https://evil.invalid', 'issue-certificate', '../admin'])('rejects unverified factual destination %s', async destination => {
  fetchStream([JSON.stringify({ type: 'done', actions: [], privateFacts: true, destinations: [destination] }) + '\n']);
  await expect(askStudioAI('commercial', '42', null, [{ role: 'user', content: 'My hours' }], new AbortController().signal, vi.fn())).rejects.toThrow('invalid response');
});
