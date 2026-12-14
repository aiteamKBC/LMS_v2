import { beforeEach, describe, expect, it, vi } from 'vitest';
import { StrictMode } from 'react';
import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

import { CoachDirectoryPicker } from '../CoachDirectoryPicker';

const DIRECTORY = {
  coaches: [
    {
      id: 1, name: 'Amina Okoro', email: 'amina@kbc.test', caseloadCount: 24, activeLearnerCount: 19,
      performance: {
        available: true, attendanceRate: 76, progressReviewRate: 88, pendingMarking: 4, completedReviews: 11,
        otjh: { onTrack: 12, needAttention: 5, atRisk: 2 },
        progressReviews: { required: 8, completed: 7, overdue: 1 },
        monthlyCoaching: { required: 18, completed: 16, overdue: 2 },
      },
    },
    {
      id: 2, name: 'Test Coach', email: 'test.coach@kbc.test', caseloadCount: 2, activeLearnerCount: 2,
      performance: null,
    },
  ],
  caseloadCountsAvailable: true,
};

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

describe('CoachDirectoryPicker', () => {
  beforeEach(() => {
    localStorage.clear();
    vi.restoreAllMocks();
  });

  it('sends one network request during StrictMode mounting and one for explicit refresh', async () => {
    const fetch = vi.fn().mockImplementation(() => Promise.resolve(jsonResponse(DIRECTORY)));
    vi.stubGlobal('fetch', fetch);
    render(<StrictMode><CoachDirectoryPicker onSelect={vi.fn()} /></StrictMode>);
    await screen.findByRole('button', { name: 'Open Amina Okoro workspace' });
    expect(fetch).toHaveBeenCalledTimes(1);
    await userEvent.click(screen.getByRole('button', { name: 'Refresh performance' }));
    await screen.findByRole('button', { name: 'Open Amina Okoro workspace' });
    expect(fetch).toHaveBeenCalledTimes(2);
  });

  it('does not send a request after an immediate unmount', async () => {
    const fetch = vi.fn().mockResolvedValue(jsonResponse(DIRECTORY));
    vi.stubGlobal('fetch', fetch);
    const { unmount } = render(<CoachDirectoryPicker onSelect={vi.fn()} />);
    unmount();
    await act(async () => {});
    expect(fetch).not.toHaveBeenCalled();
  });

  it('still aborts an active request when the page closes', async () => {
    const fetch = vi.fn().mockReturnValue(new Promise(() => {}));
    vi.stubGlobal('fetch', fetch);
    const { unmount } = render(<CoachDirectoryPicker onSelect={vi.fn()} />);
    await waitFor(() => expect(fetch).toHaveBeenCalledTimes(1));
    const signal = fetch.mock.calls[0][1].signal as AbortSignal;
    expect(signal.aborted).toBe(false);
    unmount();
    expect(signal.aborted).toBe(true);
  });

  it('lists each coach with performance metrics and opens the one that is clicked', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(DIRECTORY)));
    const onSelect = vi.fn();
    render(<CoachDirectoryPicker onSelect={onSelect} />);

    const aminaCard = await screen.findByRole('button', { name: 'Open Amina Okoro workspace' });
    expect(within(aminaCard).getAllByText('19').length).toBeGreaterThan(0);
    expect(within(aminaCard).getByText('76%')).toBeTruthy();
    expect(within(aminaCard).getByText('88%')).toBeTruthy();
    expect(within(aminaCard).queryByText('REVIEWS DONE')).toBeNull();

    await userEvent.click(screen.getByRole('button', { name: 'Open Test Coach workspace' }));

    expect(onSelect).toHaveBeenCalledWith(
      expect.objectContaining({ email: 'test.coach@kbc.test', caseloadCount: 2 }),
    );
  });

  it('filters the cards by name or email', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(DIRECTORY)));
    render(<CoachDirectoryPicker onSelect={vi.fn()} />);
    await screen.findByRole('button', { name: 'Open Amina Okoro workspace' });

    await userEvent.type(screen.getByPlaceholderText('Search associate or coach'), 'test.coach');

    expect(screen.queryByRole('button', { name: 'Open Amina Okoro workspace' })).toBeNull();
    expect(screen.getByRole('button', { name: 'Open Test Coach workspace' })).toBeTruthy();
  });

  it('keeps classified OTJH learners visible and labels missing data separately', async () => {
    const directory = structuredClone(DIRECTORY);
    directory.coaches[0].performance = {
      ...directory.coaches[0].performance!, otjhAvailable: false,
      otjh: { onTrack: 12, needAttention: 5, atRisk: 1, unavailable: 1 },
    } as typeof directory.coaches[0]['performance'];
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(directory)));
    render(<CoachDirectoryPicker onSelect={vi.fn()} />);
    const card = await screen.findByRole('button', { name: 'Open Amina Okoro workspace' });
    expect(within(card).getByText('OTJH · 1 unavailable')).toBeTruthy();
    expect(within(card).getByLabelText('12 on track, 5 need attention, 1 at risk, 1 unavailable')).toBeTruthy();
    expect(screen.queryByText('OTJH data is unavailable.')).toBeNull();
  });

  it('shows no PR rate when the coach has no progress reviews in the last 12 weeks', async () => {
    const coach = {
      ...DIRECTORY.coaches[0],
      name: 'Asmaa Hamazeen',
      email: 'asmaa@kbc.test',
      performance: {
        ...DIRECTORY.coaches[0].performance,
        progressReviewRate: null,
        progressReviews: { required: 0, completed: 0, overdue: 0 },
      },
    };
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({
      coaches: [coach],
      caseloadCountsAvailable: true,
    })));
    render(<CoachDirectoryPicker onSelect={vi.fn()} />);

    const card = await screen.findByRole('button', { name: 'Open Asmaa Hamazeen workspace' });
    const metric = within(card).getByText('PR RATE').parentElement;
    expect(metric?.textContent).toBe('PR RATE--');
    expect(within(card).queryByText('0%')).toBeNull();
  });

  it("surfaces the server's message rather than an empty grid", async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(
      jsonResponse({ message: 'Unable to load the coach directory.' }, 503),
    ));
    render(<CoachDirectoryPicker onSelect={vi.fn()} />);

    await waitFor(() => expect(screen.getByText('Unable to load the coach directory.')).toBeTruthy());
  });

  it('shows no caseload numbers when the caseload database is unreachable', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(
      jsonResponse({ ...DIRECTORY, caseloadCountsAvailable: false }),
    ));
    render(<CoachDirectoryPicker onSelect={vi.fn()} />);
    await screen.findByRole('button', { name: 'Open Amina Okoro workspace' });

    expect(screen.queryByText('24')).toBeNull();
    expect(screen.getByText(/Caseload numbers are unavailable/)).toBeTruthy();
  });

  it('does not present an unreadable response as an empty coach roster', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('unreadable', { status: 200 })));
    render(<CoachDirectoryPicker onSelect={vi.fn()} />);
    expect(await screen.findByText('Unable to read coach data. Refresh to try again.')).toBeInTheDocument();
    expect(screen.queryByText('No coach accounts yet')).toBeNull();
  });

  it('keeps review charts and marking figures when saved attendance and OTJH are unavailable', async () => {
    const coach = { ...DIRECTORY.coaches[0], performance: {
      ...DIRECTORY.coaches[0].performance, attendanceRate: null, otjhAvailable: false,
    } };
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({
      ...DIRECTORY, coaches: [coach], performanceAvailable: true,
    })));
    render(<CoachDirectoryPicker onSelect={vi.fn()} />);
    const card = await screen.findByRole('button', { name: 'Open Amina Okoro workspace' });
    expect(within(card).getByText('88%')).toBeInTheDocument();
    expect(within(card).getByText('OTJH RISK').parentElement).toHaveTextContent('OTJH RISK--');
    expect(within(card).getByText('PENDING').parentElement).toHaveTextContent('PENDING4');
    expect(screen.getByText('Completed reviews')).toBeInTheDocument();
    expect(screen.getByText('Attendance data is unavailable.')).toBeInTheDocument();
    expect(screen.getByText('OTJH data is unavailable.')).toBeInTheDocument();
  });

  it('retries a metric failure only after an explicit refresh', async () => {
    let rosterReads = 0;
    const fetch = vi.fn().mockImplementation((input: string) => {
      const params = new URL(String(input), 'http://localhost').searchParams;
      if (params.get('includePerformance') === '0') {
        rosterReads += 1;
        return Promise.resolve(jsonResponse(rosterReads > 1 ? DIRECTORY : {
          ...DIRECTORY, performanceAvailable: false, coaches: [{ ...DIRECTORY.coaches[0], performance: null }],
        }));
      }
      return Promise.resolve(jsonResponse({ message: 'Unavailable' }, 503));
    });
    vi.stubGlobal('fetch', fetch);
    const onSelect = vi.fn();
    const { rerender } = render(<CoachDirectoryPicker onSelect={onSelect} />);
    expect(await screen.findByRole('alert')).toHaveTextContent('Performance figures could not be loaded');
    await screen.findByRole('button', { name: 'Refresh performance' });
    rerender(<CoachDirectoryPicker onSelect={onSelect} />);
    expect(fetch).toHaveBeenCalledTimes(4);
    await userEvent.click(screen.getByRole('button', { name: 'Refresh performance' }));
    expect(await screen.findByText('76%')).toBeInTheDocument();
    expect(screen.queryByRole('alert')).toBeNull();
    expect(fetch).toHaveBeenCalledTimes(5);
  });

  it('renders reviews, hours and attendance independently without duplicate StrictMode requests', async () => {
    const pending = new Map<string, (response: Response) => void>();
    const fetch = vi.fn().mockImplementation((input: string) => {
      const params = new URL(String(input), 'http://localhost').searchParams;
      if (params.get('includePerformance') === '0') return Promise.resolve(jsonResponse({
        ...DIRECTORY, performanceAvailable: false, coaches: DIRECTORY.coaches.map(coach => ({ ...coach, performance: null })),
      }));
      return new Promise<Response>(resolve => pending.set(params.get('performanceSection')!, resolve));
    });
    vi.stubGlobal('fetch', fetch);
    const onSelect = vi.fn();
    const onDirectoryLoaded = vi.fn();
    render(<StrictMode><CoachDirectoryPicker onSelect={onSelect} onDirectoryLoaded={onDirectoryLoaded} /></StrictMode>);
    const card = await screen.findByRole('button', { name: 'Open Amina Okoro workspace' });
    await waitFor(() => expect(fetch).toHaveBeenCalledTimes(4));
    expect(new URL(String(fetch.mock.calls[1][0]), 'http://localhost').searchParams.getAll('coach'))
      .toEqual(['amina@kbc.test', 'test.coach@kbc.test']);
    expect(onDirectoryLoaded).toHaveBeenCalledTimes(1);
    expect(screen.getByText('Loading performance for these coaches…')).toBeInTheDocument();
    await userEvent.click(card);
    expect(onSelect).toHaveBeenCalledWith(expect.objectContaining({ email: 'amina@kbc.test' }));
    const resolve = async (section: string) => act(async () => {
      pending.get(section)!(jsonResponse({ ...DIRECTORY, coaches: [DIRECTORY.coaches[0]] }));
    });
    await resolve('otjh'); // Deliberately resolve out of order.
    expect(within(card).getByText('OTJH RISK').parentElement).toHaveTextContent('OTJH RISK2');
    expect(within(card).getByText('PENDING').parentElement).toHaveTextContent('PENDING--');
    await resolve('reviews');
    expect(within(card).getByText('88%')).toBeInTheDocument();
    expect(within(card).getByText('PENDING').parentElement).toHaveTextContent('PENDING4');
    expect(within(card).getByText('ATTENDANCE').parentElement).toHaveTextContent('ATTENDANCE--');
    expect(screen.getByText('Completed reviews')).toBeInTheDocument();
    expect(screen.getByText('Loading attendance…')).toBeInTheDocument();
    await resolve('attendance');
    expect(within(card).getByText('76%')).toBeInTheDocument();
    expect(within(card).getByText('88%')).toBeInTheDocument();
    expect(within(card).getByText('OTJH RISK').parentElement).toHaveTextContent('OTJH RISK2');
    expect(onDirectoryLoaded).toHaveBeenCalledTimes(1);
    expect(screen.getByRole('alert')).toBeInTheDocument(); // Missing second coach remains explicit.
  });

  it('loads at most ten coaches per section and reuses loaded pages until explicit refresh', async () => {
    const coaches = Array.from({ length: 11 }, (_, index) => ({
      ...DIRECTORY.coaches[0], id: index + 1, name: `Synthetic ${index + 1}`,
      email: `coach${index + 1}@example.test`,
    }));
    const fetch = vi.fn().mockImplementation((input: string) => {
      const params = new URL(String(input), 'http://localhost').searchParams;
      const selected = params.getAll('coach');
      return Promise.resolve(jsonResponse(selected.length
        ? { coaches: coaches.filter(coach => selected.includes(coach.email)), performanceAvailable: true }
        : { coaches: coaches.map(coach => ({ ...coach, performance: null })), performanceAvailable: false }));
    });
    vi.stubGlobal('fetch', fetch);
    render(<CoachDirectoryPicker onSelect={vi.fn()} />);
    await screen.findByRole('button', { name: 'Refresh performance' });
    expect(fetch).toHaveBeenCalledTimes(4);
    for (const call of fetch.mock.calls.slice(1)) {
      expect(new URL(String(call[0]), 'http://localhost').searchParams.getAll('coach')).toHaveLength(10);
    }
    await userEvent.click(screen.getByRole('button', { name: '2' }));
    await screen.findByRole('button', { name: 'Open Synthetic 11 workspace' });
    await waitFor(() => expect(fetch).toHaveBeenCalledTimes(7));
    await screen.findByRole('button', { name: 'Refresh performance' });
    expect(new URL(String(fetch.mock.calls[4][0]), 'http://localhost').searchParams.getAll('coach')).toEqual(['coach11@example.test']);
    await userEvent.click(screen.getByRole('button', { name: '1' }));
    await screen.findByRole('button', { name: 'Open Synthetic 1 workspace' });
    expect(fetch).toHaveBeenCalledTimes(7);
    await userEvent.click(screen.getByRole('button', { name: 'Refresh performance' }));
    await waitFor(() => expect(fetch).toHaveBeenCalledTimes(11));
  });

  it('aborts every pending section when the page closes', async () => {
    const fetch = vi.fn()
      .mockResolvedValueOnce(jsonResponse({ ...DIRECTORY, performanceAvailable: false,
        coaches: DIRECTORY.coaches.map(coach => ({ ...coach, performance: null })) }))
      .mockImplementation(() => new Promise(() => {}));
    vi.stubGlobal('fetch', fetch);
    const { unmount } = render(<CoachDirectoryPicker onSelect={vi.fn()} />);
    await waitFor(() => expect(fetch).toHaveBeenCalledTimes(4));
    const signals = fetch.mock.calls.slice(1).map(call => call[1].signal as AbortSignal);
    expect(signals.every(signal => !signal.aborted)).toBe(true);
    unmount();
    expect(signals.every(signal => signal.aborted)).toBe(true);
  });

  it('ends a stalled section after a minute without losing loaded data or retrying automatically', async () => {
    vi.useFakeTimers();
    try {
      const fetch = vi.fn().mockImplementation((input: string, init: RequestInit) => {
        const params = new URL(String(input), 'http://localhost').searchParams;
        if (params.get('performanceSection') === 'attendance') return new Promise((_, reject) => {
          init.signal?.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')), { once: true });
        });
        const roster = params.get('includePerformance') === '0';
        return Promise.resolve(jsonResponse({ ...DIRECTORY, performanceAvailable: !roster,
          coaches: [{ ...DIRECTORY.coaches[0], performance: roster ? null : DIRECTORY.coaches[0].performance }] }));
      });
      vi.stubGlobal('fetch', fetch);
      render(<CoachDirectoryPicker onSelect={vi.fn()} />);
      await act(async () => {});
      const card = screen.getByRole('button', { name: 'Open Amina Okoro workspace' });
      expect(within(card).getByText('88%')).toBeInTheDocument();
      expect(screen.getByText('Loading attendance…')).toBeInTheDocument();
      await act(async () => { await vi.advanceTimersByTimeAsync(60_000); });
      expect(screen.getByRole('alert')).toHaveTextContent('Attendance');
      expect(screen.getByRole('button', { name: 'Refresh performance' })).toBeEnabled();
      expect(within(card).getByText('88%')).toBeInTheDocument();
      expect(within(card).getByText('PENDING').parentElement).toHaveTextContent('PENDING4');
      await act(async () => { await vi.advanceTimersByTimeAsync(60_000); });
      expect(fetch).toHaveBeenCalledTimes(4);
    } finally {
      vi.useRealTimers();
    }
  });
});
