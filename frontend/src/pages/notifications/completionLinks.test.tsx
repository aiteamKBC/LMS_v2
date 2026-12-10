import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { AuthUser } from '@/api/auth';
import { clearAllCachedResources } from '@/api/cachedRequest';
import { coachFetch } from '@/lib/coachFetch';
import { readLocation } from '@/pages/coaching-recordings/location';
import CompletionNotifications from './CompletionNotifications';

vi.mock('@/lib/coachFetch', () => ({ coachFetch: vi.fn() }));

const account = { id: 1, role: 'staff', access: 'coach' } as AuthUser;
const endpoint = '/coach_api/coach/completion-notifications';
const meeting = '0123456789abcdef0123456789abcdef';
const item = {
  id: 'completion:1', reminderId: 1, text: 'MCM: Synthetic Learner — complete this session in Aptem.',
  createdAt: '2026-10-24T12:00:00Z', unread: true,
  link: `/coach/recordings?date=2026-10-23&view=day&zone=Europe%2FLondon&status=all&meeting=${meeting}&on=2026-10-23`,
};
const response = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });

function MeetingDestination() {
  const { search } = useLocation();
  const location = readLocation(new URLSearchParams(search));
  return <output aria-label="Opened meeting">{JSON.stringify(location)}</output>;
}

function openInbox() {
  render(<MemoryRouter initialEntries={['/notifications']}><Routes>
    <Route path="/notifications" element={<CompletionNotifications account={account} />} />
    <Route path="/coach/recordings" element={<MeetingDestination />} />
  </Routes></MemoryRouter>);
}

describe('completion inbox with the real notification client', () => {
  beforeEach(() => {
    clearAllCachedResources();
    vi.mocked(coachFetch).mockReset().mockResolvedValue(response({ items: [item] }));
  });
  afterEach(() => { cleanup(); vi.useRealTimers(); });

  it('loads a server-shaped reminder and opens the intended occurrence without changing its query', async () => {
    openInbox();
    await screen.findByText(item.text);
    const link = screen.getByRole('link', { name: 'Review meeting' });
    expect(link).toHaveAttribute('href', item.link);
    fireEvent.click(link);
    const destination = await screen.findByLabelText('Opened meeting');
    expect(JSON.parse(destination.textContent || '{}')).toMatchObject({
      meeting, date: '2026-10-23', occurrenceDate: '2026-10-23',
      period: 'day', zone: 'Europe/London', phase: 'all',
    });
    expect(coachFetch).toHaveBeenCalledTimes(1);
    expect(coachFetch).toHaveBeenCalledWith(endpoint, expect.any(Object));
  });

  it('preserves a reminder after a rejected write, then persists only explicit read and dismiss actions', async () => {
    let unread = true;
    let dismissed = false;
    let rejectWrite = true;
    const actions: unknown[] = [];
    vi.mocked(coachFetch).mockImplementation(async (url, init) => {
      expect(url).toBe(endpoint);
      if (init?.method === 'POST') {
        const payload = JSON.parse(String(init.body));
        actions.push(payload);
        if (rejectWrite) return response({ error: 'Reminder update unavailable.' }, 503);
        if (payload.action === 'read') unread = false;
        if (payload.action === 'dismiss') dismissed = true;
        return response({ updated: 1 });
      }
      return response({ items: dismissed ? [] : [{ ...item, unread }] });
    });
    openInbox();
    await screen.findByText(item.text);
    fireEvent.click(screen.getByRole('button', { name: 'Mark as read' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Reminder update unavailable.');
    expect(screen.getByText(item.text)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Mark as read' })).toBeEnabled();

    rejectWrite = false;
    fireEvent.click(screen.getByRole('button', { name: 'Mark as read' }));
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Mark as read' })).not.toBeInTheDocument());
    fireEvent.click(screen.getByRole('button', { name: 'Refresh reminders' }));
    await waitFor(() => expect(screen.getByRole('button', { name: 'Refresh reminders' })).toBeEnabled());
    expect(screen.queryByRole('button', { name: 'Mark as read' })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Dismiss reminder' }));
    await waitFor(() => expect(screen.queryByText(item.text)).not.toBeInTheDocument());
    expect(actions).toEqual([
      { ids: [1], action: 'read' }, { ids: [1], action: 'read' }, { ids: [1], action: 'dismiss' },
    ]);
  });

  it('does not refetch when time passes; the refresh button is an explicit read', async () => {
    vi.mocked(coachFetch).mockImplementation(async () => response({ items: [item] }));
    openInbox();
    await screen.findByText(item.text);
    vi.useFakeTimers();
    await act(async () => { await vi.advanceTimersByTimeAsync(15 * 60 * 1000); });
    expect(coachFetch).toHaveBeenCalledTimes(1);
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Refresh reminders' })); });
    expect(coachFetch).toHaveBeenCalledTimes(2);
  });
});
