import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { learningFetch } from '@/lib/personalLearning';
import { resolveRecordingUrl } from './sessionResults';

vi.mock('@/lib/personalLearning', () => ({ learningFetch: vi.fn(), personalLearningUrl: (path: string) => path }));

const url = 'https://iframe.mediadelivery.net/embed/123/recording';
const ready = () => new Response(JSON.stringify({ url }), { status: 200 });
const stalled = (_input: string, init?: RequestInit) => new Promise<Response>((_resolve, reject) => {
  init?.signal?.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')), { once: true });
});

describe('saved recording preview recovery', () => {
  beforeEach(() => { vi.useFakeTimers(); vi.mocked(learningFetch).mockReset(); });
  afterEach(() => vi.useRealTimers());

  it('makes a single authenticated request when playback is healthy', async () => {
    vi.mocked(learningFetch).mockResolvedValue(ready());
    expect(await resolveRecordingUrl('series', 'recording')).toBe(url);
    expect(learningFetch).toHaveBeenCalledTimes(1);
    expect(learningFetch).toHaveBeenCalledWith(expect.stringContaining('resolve=1'),
      expect.objectContaining({ credentials: 'include', cache: 'no-store', signal: expect.any(AbortSignal) }));
    expect(vi.getTimerCount()).toBe(0);
  });

  it('recovers from one stalled playback request without reloading transcript or media', async () => {
    vi.mocked(learningFetch).mockImplementationOnce(stalled).mockResolvedValueOnce(ready());
    const pending = resolveRecordingUrl('series', 'recording');
    await vi.advanceTimersByTimeAsync(10_000);
    expect(await pending).toBe(url);
    expect(learningFetch).toHaveBeenCalledTimes(2);
    expect(vi.getTimerCount()).toBe(0);
  });

  it('bounds repeated stalls instead of leaving playback pending forever', async () => {
    vi.mocked(learningFetch).mockImplementation(stalled);
    const result = resolveRecordingUrl('series', 'recording').catch(error => error);
    await vi.advanceTimersByTimeAsync(20_000);
    expect((await result).message).toContain('timed out');
    expect(learningFetch).toHaveBeenCalledTimes(2);
    expect(vi.getTimerCount()).toBe(0);
  });

  it('does not retry an expired session', async () => {
    vi.mocked(learningFetch).mockResolvedValue(new Response('{}', { status: 401 }));
    await expect(resolveRecordingUrl('series', 'recording')).rejects.toThrow('session has expired');
    expect(learningFetch).toHaveBeenCalledTimes(1);
  });

  it('cancels a caller that closes playback without starting a replacement request', async () => {
    vi.mocked(learningFetch).mockImplementation(stalled);
    const controller = new AbortController();
    const result = resolveRecordingUrl('series', 'recording', false, controller.signal).catch(error => error);
    controller.abort();
    expect((await result).name).toBe('AbortError');
    await vi.advanceTimersByTimeAsync(30_000);
    expect(learningFetch).toHaveBeenCalledTimes(1);
    expect(vi.getTimerCount()).toBe(0);
  });

  it('retains the original-file download lifetime and does not retry it', async () => {
    let finish!: (response: Response) => void;
    vi.mocked(learningFetch).mockImplementation(() => new Promise(resolve => { finish = resolve; }));
    const pending = resolveRecordingUrl('series', 'recording', true);
    await vi.advanceTimersByTimeAsync(30_000);
    expect(learningFetch).toHaveBeenCalledTimes(1);
    expect(vi.getTimerCount()).toBe(0);
    finish(ready());
    expect(await pending).toBe(url);
  });
});
