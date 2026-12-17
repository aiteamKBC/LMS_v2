import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { fetchCoachCalendarEvents, type CoachCalendarEvent } from '../shared/calendarEvents';
import CoachProgressReviews from './page';
import { ToastProvider } from '@/hooks/useToast';

const identity = vi.hoisted(() => ({ email: 'coach@example.invalid', name: 'Synthetic Coach', isInitialized: true, isViewingAsCoach: false }));
vi.mock('@/hooks/useCoachIdentity', () => ({ useCoachIdentity: () => identity }));
vi.mock('@/components/feature/WorkspaceShell', () => ({ WorkspaceShell: ({ children }: { children: React.ReactNode }) => <>{children}</> }));
vi.mock('../shared/calendarEvents', async original => ({ ...await original<typeof import('../shared/calendarEvents')>(), fetchCoachCalendarEvents: vi.fn() }));
vi.mock('@/features/coach/shared/coachSessionCache', () => ({ coachSessionKey: () => 'synthetic', readCoachSessionCache: () => null, writeCoachSessionCache: vi.fn() }));

const statuses = ['scheduled', 'in-progress', 'awaiting-signature', 'completed'] as const;
const events: CoachCalendarEvent[] = statuses.map((status, index) => ({
  id: `imported-review:${index}`, eventKey: `imported-review:${index}`, formEventKey: `imported-review:${index}`,
  aptemReviewId: String(index), reviewSource: 'aptem', importedReviewType: 'Progress Review (+ Skills Radar)',
  title: `Synthetic ${status} review`, learner: `Synthetic ${status} learner`, learnerId: String(index + 1),
  type: 'coaching', source: 'progress-review', status, hasReviewForm: true, targetDate: '2026-12-08',
}));

beforeEach(() => {
  vi.clearAllMocks();
  identity.isViewingAsCoach = false;
  vi.mocked(fetchCoachCalendarEvents).mockResolvedValue({ events });
});
afterEach(cleanup);

function Location() {
  return <output aria-label="Current route">{useLocation().pathname}</output>;
}

function open() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}><ToastProvider><MemoryRouter initialEntries={['/coach/progress-reviews?months=all']}>
    <CoachProgressReviews /><Location />
  </MemoryRouter></ToastProvider></QueryClientProvider>);
}

it('opens the review from View form with no separate summary action', async () => {
  open();
  for (const status of statuses) {
    const learner = await screen.findByText(`Synthetic ${status} learner`);
    expect(within(learner.closest('tr')!).queryByRole('button', { name: 'Meeting Summary' })).not.toBeInTheDocument();
  }
  const row = within(screen.getByText('Synthetic awaiting-signature learner').closest('tr')!);
  fireEvent.click(row.getByRole('button', { name: 'View form' }));
  expect(screen.getByLabelText('Current route')).toHaveTextContent('/coach/review-instances/imported-review%3A2');
  expect(screen.queryByRole('dialog', { name: 'Meeting Summary' })).not.toBeInTheDocument();
});

it('shows remaining signers and identifies fully signed reviews pending reconciliation', async () => {
  vi.mocked(fetchCoachCalendarEvents).mockResolvedValue({ events: [
    { ...events[2], progressReviewSignoff: { pendingRoles: [] } },
    { ...events[1], status: 'awaiting-signature', progressReviewSignoff: { pendingRoles: ['participant', 'employer'] } },
  ] });
  open();
  const signed = within((await screen.findByText('Synthetic awaiting-signature learner')).closest('tr')!);
  expect(signed.getByText('Awaiting completion')).toBeVisible();
  expect(signed.getByText('All required signatures saved')).toBeVisible();
  const unsigned = within(screen.getByText('Synthetic in-progress learner').closest('tr')!);
  expect(unsigned.getByText('Awaiting Signature')).toBeVisible();
  expect(unsigned.getByText('Learner and Employer')).toBeVisible();
  expect(fetchCoachCalendarEvents).toHaveBeenCalledWith(expect.any(AbortSignal), expect.objectContaining({ includeProgressReviewSignoff: true }));
});

it('keeps the review form accessible from the admin view-as list', async () => {
  identity.isViewingAsCoach = true;
  open();
  const row = within((await screen.findByText('Synthetic awaiting-signature learner')).closest('tr')!);
  expect(row.getByRole('button', { name: 'View form' })).toBeEnabled();
  expect(row.queryByRole('button', { name: 'Meeting Summary' })).not.toBeInTheDocument();
});
