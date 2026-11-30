import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { fetchSharedJsonGet } from '@/lib/sharedGetJson';
import { fetchDashboardSection } from './dashboardApi';

vi.mock('@/lib/sharedGetJson', () => ({ fetchSharedJsonGet: vi.fn() }));

const failure = (status: number) => Object.assign(new Error(`HTTP ${status}`), { status });

describe('dashboard retry policy', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.mocked(fetchSharedJsonGet).mockReset();
  });
  afterEach(() => vi.useRealTimers());

  it.each([400, 401, 403, 404, 409, 500, 503])('does not duplicate deterministic HTTP %s requests', async status => {
    vi.mocked(fetchSharedJsonGet).mockRejectedValue(failure(status));
    const pending = fetchDashboardSection('summary', new AbortController().signal);
    await expect(pending).rejects.toMatchObject({ status });
    expect(fetchSharedJsonGet).toHaveBeenCalledTimes(1);
  });

  it.each([408, 429, 502, 504])('retries one transient HTTP %s response', async status => {
    vi.mocked(fetchSharedJsonGet).mockRejectedValueOnce(failure(status)).mockResolvedValueOnce({ ok: true });
    const pending = fetchDashboardSection<{ ok: boolean }>('summary', new AbortController().signal);
    await vi.advanceTimersByTimeAsync(250);
    await expect(pending).resolves.toEqual({ ok: true });
    expect(fetchSharedJsonGet).toHaveBeenCalledTimes(2);
  });
});
