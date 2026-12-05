import { StrictMode } from 'react';
import { act, cleanup, renderHook, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { clearAllCachedResources } from '@/api/cachedRequest';
import { useQualityNotifications } from './useQualityNotifications';

const row = { responseId: 12, respondent: 'Synthetic learner', classification: 'negative', score: 20,
  formType: 'post_lecture', contextTitle: 'Synthetic session', groupName: 'Synthetic group' };
const response = (rows: unknown[]) => ({ ok: true, json: async () => ({ analytics: { insights: { classification: { responses: rows } } } }) });

beforeEach(() => clearAllCachedResources());
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it('loads alerts once in StrictMode and fetches fresh data on explicit refresh', async () => {
  const fetch = vi.fn().mockResolvedValueOnce(response([row])).mockResolvedValue(response([]));
  vi.stubGlobal('fetch', fetch);
  const { result } = renderHook(() => useQualityNotifications(7), { wrapper: StrictMode });
  await waitFor(() => expect(result.current.loading).toBe(false));
  expect(result.current.notifications[0]).toMatchObject({ id: '12', tone: 'red', description: 'Synthetic session' });
  expect(fetch).toHaveBeenCalledTimes(1);
  expect(String(fetch.mock.calls[0][0])).toContain('classification=negative&classificationsOnly=1');
  act(() => result.current.refresh());
  await waitFor(() => expect(result.current.notifications).toEqual([]));
  expect(fetch).toHaveBeenCalledTimes(2);
});

it('reports missing classifications as unavailable rather than no alerts', async () => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true, json: async () => ({ analytics: { insights: {} } }) }));
  const { result } = renderHook(() => useQualityNotifications(7));
  await waitFor(() => expect(result.current.loading).toBe(false));
  expect(result.current.error).toBe('Feedback score classifications are unavailable.');
});

it('does not request alerts without an account', () => {
  const fetch = vi.fn();
  vi.stubGlobal('fetch', fetch);
  const { result } = renderHook(() => useQualityNotifications(null));
  expect(result.current.loading).toBe(false);
  expect(fetch).not.toHaveBeenCalled();
});

it('waits until the Quality Assurance overview is opened before requesting alerts', async () => {
  const fetch = vi.fn().mockResolvedValue(response([row]));
  vi.stubGlobal('fetch', fetch);
  const { result, rerender } = renderHook(({ enabled }) => useQualityNotifications(7, enabled), {
    initialProps: { enabled: false },
  });
  expect(result.current.loading).toBe(false);
  expect(result.current.error).toBe('');
  expect(fetch).not.toHaveBeenCalled();

  rerender({ enabled: true });
  await waitFor(() => expect(result.current.notifications).toHaveLength(1));
  expect(fetch).toHaveBeenCalledTimes(1);
});
