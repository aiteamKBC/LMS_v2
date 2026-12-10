import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { bodyFingerprint, installIdempotencyKeys, REUSE_MS } from '../idempotencyKey';

const QUIZ = '/learner_api/quizzes/7/submit/';
const json = (status: number, body: unknown = {}) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });

describe('Idempotency-Key on LMS writes', () => {
  let calls: { url: string; key: string | null }[];
  let answers: Response[];
  let clock: number;
  let uninstall: () => void;
  const original = globalThis.fetch;

  beforeEach(() => {
    calls = [];
    answers = [];
    clock = 1_000_000;
    globalThis.fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      calls.push({ url: String(input), key: new Headers(init?.headers).get('Idempotency-Key') });
      return answers.shift() ?? json(201);
    }) as typeof fetch;
    uninstall = installIdempotencyKeys(() => clock);
  });

  afterEach(() => {
    uninstall();
    globalThis.fetch = original;
    vi.useRealTimers();
  });

  const post = (body: RequestInit['body'] = '{"a":1}', url = QUIZ) => fetch(url, { method: 'POST', body });

  it('adds a key to API writes only', async () => {
    await post();
    await fetch(QUIZ);
    await fetch('https://elsewhere.example/learner_api/x/', { method: 'POST', body: 'x' });
    await fetch('/assets/x', { method: 'POST', body: 'x' });
    expect(calls.map(c => c.key !== null)).toEqual([true, false, false, false]);
    expect(calls[0].key).toMatch(/^[A-Za-z0-9_-]{8,128}$/);
  });

  it('reuses the key for a double click while the first is still open', async () => {
    let release!: () => void;
    globalThis.fetch = original;
    uninstall();
    const inner = vi.fn((_: RequestInfo | URL, init?: RequestInit) => {
      calls.push({ url: '', key: new Headers(init?.headers).get('Idempotency-Key') });
      return calls.length === 1 ? new Promise<Response>(r => { release = () => r(json(201)); }) : Promise.resolve(json(201));
    });
    globalThis.fetch = inner as unknown as typeof fetch;
    uninstall = installIdempotencyKeys(() => clock);
    const first = post();
    const second = post();
    await Promise.resolve();
    release();
    await Promise.all([first, second]);
    expect(calls[0].key).toBe(calls[1].key);
  });

  it('gives a new key after a clear answer, or for a different body', async () => {
    await post('{"a":1}');
    await post('{"a":1}');
    await post('{"a":2}');
    expect(new Set(calls.map(c => c.key)).size).toBe(3);
  });

  it('keeps the key after a server error, for a minute', async () => {
    answers = [json(502), json(201), json(201)];
    await post();
    await post();
    expect(calls[1].key).toBe(calls[0].key);
    answers = [json(503)];
    await post('{"b":1}');
    clock += REUSE_MS + 1;
    await post('{"b":1}');
    expect(calls[3].key).not.toBe(calls[2].key);
  });

  it('waits and asks again with the same key while the server is still saving', async () => {
    vi.useFakeTimers();
    answers = [json(409, { code: 'duplicate_in_progress' }), json(201, { ok: true })];
    const pending = post();
    await vi.advanceTimersByTimeAsync(2_000);
    const response = await pending;
    expect(response.status).toBe(201);
    expect(calls).toHaveLength(2);
    expect(calls[1].key).toBe(calls[0].key);
  });

  it('does not wait on other conflicts', async () => {
    answers = [json(409, { code: 'conflict' })];
    expect((await post()).status).toBe(409);
    expect(calls).toHaveLength(1);
  });

  it('leaves a caller-chosen key alone', async () => {
    await fetch(QUIZ, { method: 'POST', body: 'x', headers: { 'Idempotency-Key': 'my-own-key-123' } });
    expect(calls[0].key).toBe('my-own-key-123');
  });

  it('fingerprints form uploads by file name, size and date', () => {
    const form = (size: number) => {
      const data = new FormData();
      data.append('note', 'hi');
      data.append('file', new File(['x'.repeat(size)], 'a.pdf', { lastModified: 5 }));
      return data;
    };
    expect(bodyFingerprint(form(3))).toBe(bodyFingerprint(form(3)));
    expect(bodyFingerprint(form(3))).not.toBe(bodyFingerprint(form(4)));
  });
});
