import { act, cleanup, renderHook, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { clearReadingWorkspaceDrafts, useReadingWorkspace } from '../useReadingWorkspace';
import { DEFAULT_READING_PREFERENCES } from '@/pages/learner/video-watch/readingAccessibility';
const version = '0'.repeat(64);
const snapshot = (ownerId = 7, revision = 0) => ({ ownerId, revision, documentVersion: version, csrfToken: 'synthetic-csrf', preferences: null, notes: [], previousVersions: [] });
const options = { accountId: 7, componentId: 'C1', source: 'Synthetic source', preview: false };
const note = { id: 'n1', quote: 'Synthetic source', note: 'Synthetic note', colour: 'yellow' as const };
beforeEach(() => { clearReadingWorkspaceDrafts(); vi.stubGlobal('crypto', { subtle: { digest: async () => new Uint8Array(32).buffer } }); });
afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });

describe('account-private reading workspace', () => {
  it('saves the source version and CSRF/revision without sending a learner or owner identity', async () => {
    const fetcher = vi.fn(async (_input, init?: RequestInit) => new Response(JSON.stringify(init?.method ? { ...snapshot(7, 1), notes: [note] } : snapshot())));
    vi.stubGlobal('fetch', fetcher);
    const { result } = renderHook(() => useReadingWorkspace(options));
    await waitFor(() => expect(result.current.ready).toBe(true));
    act(() => result.current.setNotes([note]));
    await act(async () => { expect(await result.current.save(DEFAULT_READING_PREFERENCES)).toBe(true); });
    const sent = fetcher.mock.calls.find(call => call[1]?.method === 'PUT')!;
    expect(sent[0]).toContain(`/reading/workspace/C1/?version=${version}`);
    expect(JSON.parse(String(sent[1]?.body))).toEqual({ expectedRevision: 0, preferences: DEFAULT_READING_PREFERENCES, notes: [note] });
    expect(sent[1]?.headers).toMatchObject({ 'X-CSRFToken': 'synthetic-csrf' });
    expect(result.current.dirty).toBe(false);
    expect(fetcher.mock.calls.every(call => String(call[0]).startsWith('/learner_api/reading/workspace/'))).toBe(true);
  });
  it('keeps edits on a revision conflict and restores them when returning to the same account/source', async () => {
    vi.stubGlobal('fetch', vi.fn(async (_input, init?: RequestInit) => new Response(JSON.stringify(init?.method ? { error: 'Notebook changed elsewhere.' } : snapshot()), { status: init?.method ? 409 : 200 })));
    let view = renderHook(() => useReadingWorkspace(options));
    await waitFor(() => expect(view.result.current.ready).toBe(true));
    act(() => view.result.current.setNotes([note]));
    await act(async () => { expect(await view.result.current.save(DEFAULT_READING_PREFERENCES)).toBe(false); });
    expect(view.result.current.notes).toEqual([note]); expect(view.result.current.error).toContain('changed elsewhere');
    view.unmount(); view = renderHook(() => useReadingWorkspace(options));
    await waitFor(() => expect(view.result.current.ready).toBe(true));
    expect(view.result.current.notes).toEqual([note]); expect(view.result.current.dirty).toBe(true);
  });
  it('does not show one account notes after switching accounts or make preview requests', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify(snapshot()))));
    const view = renderHook(props => useReadingWorkspace(props), { initialProps: options });
    await waitFor(() => expect(view.result.current.ready).toBe(true));
    act(() => view.result.current.setNotes([note]));
    view.rerender({ ...options, accountId: 8, preview: true });
    expect(view.result.current.notes).toEqual([]);
    const calls = vi.mocked(fetch).mock.calls.length;
    await act(async () => { expect(await view.result.current.save(DEFAULT_READING_PREFERENCES)).toBe(false); });
    expect(vi.mocked(fetch).mock.calls).toHaveLength(calls);
  });
});
