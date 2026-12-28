import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { useAuth } from '@/hooks/useAuth';
import { readLearnerJson } from '@/api/learnerRead';
import QualityHub from './page';
import { rubrics } from './previewData';

vi.mock('@/hooks/useAuth', () => ({ useAuth: vi.fn() }));
vi.mock('@/api/learnerRead', () => ({ readLearnerJson: vi.fn() }));
const session = {
  id: 'synthetic-pr', kind: 'PR', learner: 'Synthetic Learner', coach: 'Coach A', programme: 'Example programme',
  date: '2026-10-05', endedLms: true, nativeLms: true, active: true, matched: true, state: 'Completed',
  version: rubrics.PR.version, old: null, answers: rubrics.PR.criteria.map((criterion, index) => ({
    id: criterion.id, score: index ? 5 : 1, rag: index ? 'green' : 'red', status: 'Test',
    explanation: 'Synthetic evidence', limitations: [], evidence: [],
  })),
};
const sources = {
  sessions: { sessions: [session, { ...session, id: 'older', date: '2026-09-30' },
    { ...session, id: 'future', endedLms: false }, { ...session, id: 'unassessed', answers: [] }], start: '2026-10-01', unmatched: [] },
  history: { history: [{ id: 'human-1', kind: 'PR', status: 'completed', date: '2026-09-02', coach: 'Coach A', metrics: [] },
    { id: 'human-2', kind: 'PR', status: 'draft', date: '2026-09-03', coach: 'Coach A', metrics: [] }] },
  calls: { calls: [{ id: 'call', employee: 'Synthetic Agent', line: 'Line 01', date: '2026-10-06', duration: '3:00',
    answered: true, rating: 'Bad', recordings: [{ rating: 'Bad' }, { rating: 'Good' }, { rating: 'Not rated' }] }] },
  teaching: { teaching: [] },
  feedback: { responses: [
    { id: 'negative', sentiment: 'Negative', tForm: false, date: '2026-10-06' },
    { id: 'positive', sentiment: 'Positive', tForm: false, date: '2026-10-06' },
    { id: 'excluded', sentiment: 'Negative', tForm: true, date: '2026-10-06' },
  ] },
  actions: { tickets: [{ id: 'ticket', title: 'Synthetic follow-up', status: 'Open' }], plans: [], findings: [], signed: [] },
};
function read(url: unknown) {
  const key = String(url).split('/').filter(Boolean).at(-1) as keyof typeof sources;
  if (!sources[key]) return Promise.reject(new Error('Unexpected API request'));
  return Promise.resolve(sources[key]);
}
function LocationProbe() { return <output aria-label="Current route">{useLocation().search}</output>; }
function open(query = 'mode=manager') {
  render(<MemoryRouter initialEntries={['/workspace/quality-hub?' + query]}><QualityHub /><LocationProbe /></MemoryRouter>);
}
beforeEach(() => {
  vi.mocked(useAuth).mockReturnValue({ isInitialized: true, isAdmin: true, logout: vi.fn(),
    auth: { isAuthenticated: true, account: { role: 'admin', access: 'super-admin', displayName: 'Synthetic Admin' } },
  } as unknown as ReturnType<typeof useAuth>);
  vi.mocked(readLearnerJson).mockReset().mockImplementation(read as typeof readLearnerJson);
});

describe('Manager overview and navigation', () => {
  it('opens Today, keeps its sources separate and uses the existing assessment scope', async () => {
    open();
    expect(screen.getByRole('heading', { name: 'Today', level: 1 })).toBeVisible();
    const pr = within(await screen.findByRole('article', { name: 'Progress reviews (PR)' }));
    expect(pr.getByText('of 1 completed reports include red criteria')).toBeInTheDocument();
    expect(pr.getByText('2 historical human reviews')).toBeInTheDocument();
    expect(pr.getByRole('link', { name: 'Open Progress reviews (PR)' })).toHaveAttribute('href',
      '/workspace/quality-hub?mode=manager&page=analytics&tab=ai&kind=PR&criteria=new&meetings=ended');
    expect(within(screen.getByRole('article', { name: 'Call quality' })).getByText('of 2 rated recordings are rated bad')).toBeVisible();
    expect(within(screen.getByRole('article', { name: 'Feedback' })).getByText('of 2 responses are classified negative')).toBeVisible();
    expect(readLearnerJson).toHaveBeenCalledTimes(6);
    expect(vi.mocked(readLearnerJson).mock.calls.every(([url]) => !String(url).includes('?id='))).toBe(true);
    vi.useFakeTimers();
    try {
      await act(async () => { vi.advanceTimersByTime(300_000); });
      expect(readLearnerJson).toHaveBeenCalledTimes(6);
    } finally { vi.useRealTimers(); }
  });

  it('retains available summaries when another source fails, without inventing zeroes or sample data', async () => {
    vi.mocked(readLearnerJson).mockImplementation((url => String(url).endsWith('/calls/') || String(url).endsWith('/actions/')
      ? Promise.reject(new Error('Unavailable')) : read(url)) as typeof readLearnerJson);
    open();
    expect(await screen.findByRole('alert')).toHaveTextContent('Some summaries could not be loaded');
    expect(within(screen.getByRole('article', { name: 'Call quality' })).getByRole('status')).toHaveTextContent('unavailable');
    expect(within(screen.getByRole('article', { name: 'Progress reviews (PR)' })).getByText('of 1 completed reports include red criteria')).toBeVisible();
    expect(screen.getByRole('link', { name: 'Tickets: Unavailable' })).toBeVisible();
    expect(screen.queryByText('Sample Learner 01')).not.toBeInTheDocument();
  });

  it('keeps navigation usable when collapsed, closes the small-screen menu and retains mode switching', async () => {
    open();
    await screen.findByRole('article', { name: 'Progress reviews (PR)' });
    const nav = within(screen.getByRole('navigation', { name: 'Quality Hub pages' }));
    expect(nav.getAllByRole('link')).toHaveLength(8);
    fireEvent.click(screen.getByRole('button', { name: 'Collapse sidebar' }));
    expect(screen.getByRole('button', { name: 'Expand sidebar' })).toHaveAttribute('aria-expanded', 'false');
    fireEvent.click(screen.getByRole('button', { name: 'Open navigation' }));
    fireEvent.click(nav.getByRole('link', { name: 'Tickets' }));
    expect(nav.getByRole('link', { name: 'Tickets' })).toHaveAttribute('aria-current', 'page');
    expect(screen.getByRole('button', { name: 'Open navigation' })).toHaveFocus();
    expect(await screen.findByText('Synthetic follow-up')).toBeVisible();
    fireEvent.click(within(screen.getByRole('navigation', { name: 'Quality workspace' })).getByRole('link', { name: 'Executive' }));
    expect(screen.queryByRole('complementary', { name: 'Quality Manager navigation' })).not.toBeInTheDocument();
  });

  it('preserves active filter values and avoids another API load when filters are hidden or edited', async () => {
    open('mode=manager&page=analytics&coach=Coach+A&from=2026-10-01');
    await screen.findByText('Completed AI reports');
    expect(screen.getByLabelText('Coach')).toHaveValue('Coach A');
    fireEvent.click(screen.getByRole('button', { name: 'Fewer filters (2)' }));
    expect(screen.getByLabelText('Coach')).not.toBeVisible();
    fireEvent.change(screen.getByLabelText('Session type'), { target: { value: 'PR' } });
    fireEvent.click(screen.getByRole('button', { name: 'More filters (2)' }));
    expect(screen.getByLabelText('Coach')).toBeVisible();
    expect(screen.getByLabelText('Coach')).toHaveValue('Coach A');
    expect(screen.getByLabelText('Session from (UK date)')).toHaveValue('2026-10-01');
    expect(screen.getByLabelText('Session type')).toHaveValue('PR');
    expect(readLearnerJson).toHaveBeenCalledTimes(2);
  });

  it('filters feedback charts and keeps response details available behind the disclosure', () => {
    render(<MemoryRouter initialEntries={['/workspace/quality-hub?mode=manager&page=feedback']}>
      <QualityHub preview /><LocationProbe />
    </MemoryRouter>);
    expect(screen.getByLabelText('Include (T) forms')).not.toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'More filters' }));
    fireEvent.click(screen.getByLabelText('Include (T) forms'));
    fireEvent.change(screen.getByLabelText('Classification'), { target: { value: 'Negative' } });
    fireEvent.click(screen.getByRole('button', { name: 'Fewer filters (2)' }));
    expect(screen.getByText('Show response details (5)')).toBeVisible();
    expect(screen.getByRole('button', { name: 'Negative 5' })).toHaveAttribute('aria-pressed', 'true');
    fireEvent.click(screen.getByRole('button', { name: 'Lecture feedback' }));
    expect(screen.getByLabelText('Feedback type')).toHaveValue('Lecture feedback');
    expect(screen.getByText('Show response details (3)')).toBeVisible();
    expect(screen.getByRole('img', { name: 'Lecture feedback: Positive 0, Neutral 0, Negative 3' })).toBeVisible();
    fireEvent.click(screen.getByText('Show response details (3)'));
    expect(screen.getByRole('heading', { name: 'Completed response details' })).toBeVisible();
    expect(screen.getByLabelText('Current route')).toHaveTextContent('includeT=1');
    expect(readLearnerJson).not.toHaveBeenCalled();
  });
});
