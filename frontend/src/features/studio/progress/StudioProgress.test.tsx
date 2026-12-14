import { act, cleanup, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter } from 'react-router-dom';
import { clearAllCachedResources } from '@/api/cachedRequest';
import { invalidateLearnerReads } from '@/api/learnerRead';
import { fetchLearnerMetrics, type LearnerMetrics } from '@/api/learnerMetrics';
import { StudioActivityFacts, StudioHoursProgress, StudioKsbProgress, StudioProgressSummary } from './StudioProgress';

const identity = { kind: 'commercial', id: '125' } as const;
const metrics: LearnerMetrics = {
  migrated: true, programme: { completed: 3, total: 4, percent: 75, status: 'ready' },
  ksb: { completed: 1, total: 3, percent: 33.3333, status: 'ready', codes: [
    { code: 'K1', completed: 1, total: 1, percent: 100 }, { code: 'S2', completed: 0, total: 1, percent: 0 }, { code: 'B3', completed: 0, total: 1, percent: 0 },
  ] }, otjh: { actual: 12.25, planned: 100, historical: 10, new: 999, completed_actual: 12.25 },
};
const response = (data: unknown, status = 200) => new Response(JSON.stringify(data), { status });
beforeEach(() => clearAllCachedResources());
afterEach(() => { cleanup(); clearAllCachedResources(); vi.unstubAllGlobals(); });

describe('Studio canonical progress presentation', () => {
  it('shares Tab View metrics and deduplicates summary/KSB requests without summing hours or inferring evidence', async () => {
    const fetch = vi.fn().mockResolvedValue(response(metrics)); vi.stubGlobal('fetch', fetch);
    const tab = await fetchLearnerMetrics('commercial', '125');
    render(<MemoryRouter><StudioProgressSummary identity={identity} /><StudioKsbProgress identity={identity} /></MemoryRouter>);
    expect(await screen.findByText(`${tab.otjh.actual} h`)).toBeVisible();
    expect(screen.getByText('75%')).toBeVisible();
    expect(screen.getByText('3 of 4 complete · 1 remaining')).toBeVisible();
    expect(within(screen.getByRole('region', { name: 'Skills' })).getByText('0 of 1 points achieved')).toBeVisible();
    expect(within(screen.getByRole('region', { name: 'Behaviours' })).getByText('1 points outstanding')).toBeVisible();
    expect(fetch).toHaveBeenCalledTimes(1);
    expect(screen.queryByText('1,009 h')).not.toBeInTheDocument();
  });

  it('refreshes both consumers through the shared completion invalidation and reuses the new state in Tab View', async () => {
    let current = metrics;
    const fetch = vi.fn().mockImplementation(() => Promise.resolve(response(current))); vi.stubGlobal('fetch', fetch);
    render(<MemoryRouter><StudioProgressSummary identity={identity} /><StudioKsbProgress identity={identity} /></MemoryRouter>);
    await screen.findByText('75%');
    current = { ...metrics, programme: { ...metrics.programme, completed: 4, percent: 100 }, otjh: { ...metrics.otjh, actual: 12.5 } };
    act(() => invalidateLearnerReads());
    await screen.findByText('12.5 h');
    expect(await fetchLearnerMetrics('commercial', '125')).toEqual(current);
    expect(fetch).toHaveBeenCalledTimes(2);
    // Completion did not imply acceptance of further KSB evidence.
    expect(within(screen.getByRole('region', { name: 'Skills' })).getByText('0 of 1 points achieved')).toBeVisible();
  });

  it('hides the old learner immediately while the next learner is unresolved', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValueOnce(response(metrics)).mockReturnValue(new Promise(() => {})));
    const view = render(<MemoryRouter><StudioProgressSummary identity={identity} /></MemoryRouter>);
    await screen.findByText('12.25 h');
    view.rerender(<MemoryRouter><StudioProgressSummary identity={{ kind: 'apprenticeship', id: '126' }} /></MemoryRouter>);
    expect(screen.queryByText('12.25 h')).not.toBeInTheDocument();
    expect(screen.getByRole('status')).toBeVisible();
  });

  it('preserves null hours and request failures instead of substituting zero or stale success', async () => {
    const fetch = vi.fn().mockResolvedValueOnce(response({ ...metrics, otjh: { ...metrics.otjh, actual: null, planned: null } })).mockResolvedValue(response({}, 403));
    vi.stubGlobal('fetch', fetch);
    render(<MemoryRouter><StudioProgressSummary identity={identity} /></MemoryRouter>);
    expect(await screen.findByText('Programme planned: Not set')).toBeVisible();
    expect(screen.getByText('Unavailable')).toBeVisible();
    act(() => invalidateLearnerReads());
    await waitFor(() => expect(screen.getByRole('alert')).toBeVisible());
    expect(screen.queryByText('75%')).not.toBeInTheDocument();
  });

  it('renders monthly target, submitted and accepted hours as separate authoritative values', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(response({ metrics: { ksb: metrics.ksb, otjh: { actual: 12.25, targetToDate: 15 } }, attendance: null, reviews: metrics.ksb, modules: [], programme: [], hours: { months: [{ key: '2026-11', target: 5, submitted: 4, completed: 2.25 }, { key: '2026-12', target: null, submitted: 0, completed: 0 }], planned: 999, end: '2026-12' } })));
    render(<StudioHoursProgress identity={identity} />);
    expect(await screen.findByText('Target to date: 15 h')).toBeVisible();
    const row = screen.getByRole('row', { name: '2026-11 5 h 4 h 2.25 h' });
    expect(row).toBeVisible(); expect(screen.queryByText('999 h')).not.toBeInTheDocument();
    expect(screen.getByRole('row', { name: '2026-12 Unavailable 0 h 0 h' })).toBeVisible();
  });

  it('keeps mapped KSBs and recorded activity time distinct from achievement and accepted OTJH', () => {
    render(<MemoryRouter><StudioActivityFacts activity={{ id: 'A1', title: 'Reading', type: 'reading', isQuiz: false, status: 'completed', expectedHours: 1, actualHours: 0.25, durationMinutes: null, quizDuration: null, quizTimeUnit: null, ksbCodes: ['K1'] }} /></MemoryRouter>);
    expect(screen.getByText('Completed')).toBeVisible();
    expect(screen.getByText(/Curriculum KSB mappings: K1/)).toBeVisible();
    expect(screen.queryByText(/accepted hours/i)).not.toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'View Learning Record' })).toHaveAttribute('href', '/studio/learning-record');
  });
});
