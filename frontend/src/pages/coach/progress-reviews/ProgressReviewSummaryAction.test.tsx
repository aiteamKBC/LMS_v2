import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { fetchCoachCalendarEvents, type CoachCalendarEvent } from '../shared/calendarEvents';
import { fetchReviewInstanceForm, saveProgressReviewSummary } from '@/api/reviewInstances';
import CoachProgressReviews from './page';
import { ToastProvider } from '@/hooks/useToast';

const identity = vi.hoisted(() => ({ email: 'coach@example.invalid', name: 'Synthetic Coach', isInitialized: true, isViewingAsCoach: false }));
vi.mock('@/hooks/useCoachIdentity', () => ({ useCoachIdentity: () => identity }));
vi.mock('@/components/feature/WorkspaceShell', () => ({ WorkspaceShell: ({ children }: { children: React.ReactNode }) => <>{children}</> }));
vi.mock('../shared/calendarEvents', async original => ({ ...await original<typeof import('../shared/calendarEvents')>(), fetchCoachCalendarEvents: vi.fn() }));
vi.mock('@/api/reviewInstances', async original => ({ ...await original<typeof import('@/api/reviewInstances')>(), fetchReviewInstanceForm: vi.fn(), saveProgressReviewSummary: vi.fn() }));
vi.mock('@/features/coach/shared/coachSessionCache', () => ({ coachSessionKey: () => 'synthetic', readCoachSessionCache: () => null, writeCoachSessionCache: vi.fn() }));

const originalShowModal = Object.getOwnPropertyDescriptor(HTMLDialogElement.prototype, 'showModal');
const originalClose = Object.getOwnPropertyDescriptor(HTMLDialogElement.prototype, 'close');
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
  vi.mocked(fetchReviewInstanceForm).mockResolvedValue({
    migratedForm: true, sections: [], summaryBinding: { fieldKey: 'summary' }, signatures: {},
    instance: { id: 'imported-review:0', status: 'scheduled' },
    progressReviewCompletion: { enabled: true, stage: 'preparing', summaryFieldId: 'summary', signatureNotice: 'The summary is added later.' },
  } as Awaited<ReturnType<typeof fetchReviewInstanceForm>>);
  Object.defineProperty(HTMLDialogElement.prototype, 'showModal', { configurable: true, value: function (this: HTMLDialogElement) { this.open = true; } });
  Object.defineProperty(HTMLDialogElement.prototype, 'close', { configurable: true, value: function (this: HTMLDialogElement) { this.open = false; } });
});
afterEach(() => {
  cleanup();
  for (const [name, descriptor] of [['showModal', originalShowModal], ['close', originalClose]] as const) {
    if (descriptor) Object.defineProperty(HTMLDialogElement.prototype, name, descriptor); else Reflect.deleteProperty(HTMLDialogElement.prototype, name);
  }
});
function open() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}><ToastProvider><MemoryRouter initialEntries={['/coach/progress-reviews?months=all']}><CoachProgressReviews /></MemoryRouter></ToastProvider></QueryClientProvider>);
}

it('shows the summary action on scheduled, in-progress and submitted rows and opens the scheduled review popup', async () => {
  open();
  for (const status of statuses) {
    const learner = await screen.findByText(`Synthetic ${status} learner`);
    const row = within(learner.closest('tr')!);
    if (status === 'completed') expect(row.queryByRole('button', { name: 'Meeting Summary' })).not.toBeInTheDocument();
    else expect(row.getByRole('button', { name: 'Meeting Summary' })).toBeEnabled();
  }
  fireEvent.click(within(screen.getByText('Synthetic scheduled learner').closest('tr')!).getByRole('button', { name: 'Meeting Summary' }));
  const popup = await screen.findByRole('dialog', { name: 'Meeting Summary' });
  expect(await within(popup).findByRole('button', { name: 'Generate from Teams' })).toBeEnabled();
  expect(within(popup).getByText(/Save your summary draft, then submit the review form for signatures/)).toBeVisible();
  expect(within(popup).getByRole('button', { name: 'Save Meeting Summary' })).toBeDisabled();
  expect(within(popup).queryByRole('button', { name: 'Save & complete review' })).not.toBeInTheDocument();
  expect(fetchReviewInstanceForm).toHaveBeenCalledWith('imported-review:0', expect.any(AbortSignal));
});

it('shows the remaining signatures and distinguishes a review waiting only for the summary', async () => {
  vi.mocked(fetchCoachCalendarEvents).mockResolvedValue({ events: [
    { ...events[2], progressReviewSignoff: { pendingRoles: [], summaryPending: true } },
    { ...events[1], status: 'awaiting-signature', progressReviewSignoff: { pendingRoles: ['participant', 'employer'], summaryPending: true } },
  ] });
  open();
  const summaryOnly = within((await screen.findByText('Synthetic awaiting-signature learner')).closest('tr')!);
  expect(summaryOnly.getByText('Awaiting Meeting Summary')).toBeVisible();
  expect(summaryOnly.getByText('All required signatures saved')).toBeVisible();
  expect(summaryOnly.getByRole('button', { name: 'Meeting Summary' })).toBeEnabled();
  const unsigned = within(screen.getByText('Synthetic in-progress learner').closest('tr')!);
  expect(unsigned.getByText('Awaiting Signature')).toBeVisible();
  expect(unsigned.getByText('Learner and Employer · Meeting Summary also due')).toBeVisible();
  expect(fetchCoachCalendarEvents).toHaveBeenCalledWith(expect.any(AbortSignal), expect.objectContaining({ includeProgressReviewSignoff: true }));
  expect(fetchReviewInstanceForm).not.toHaveBeenCalled();
});

it('does not expose the coach summary action in admin view-as', async () => {
  identity.isViewingAsCoach = true;
  open();
  await screen.findByText('Synthetic scheduled learner');
  expect(screen.queryByRole('button', { name: 'Meeting Summary' })).not.toBeInTheDocument();
});

it('updates the outstanding roles in the row as soon as the summary is saved', async () => {
  const event: CoachCalendarEvent = { ...events[2], progressReviewSignoff: { pendingRoles: ['participant', 'employer'], summaryPending: true } };
  vi.mocked(fetchCoachCalendarEvents).mockResolvedValue({ events: [event] });
  const form = { migratedForm: true, sections: [], instance: { id: event.formEventKey, status: 'awaiting-signature' },
    signatures: { advisor: { required: true, signed: true }, participant: { required: true, signed: false }, employer: { required: true, signed: false } },
    progressReviewCompletion: { enabled: true, stage: 'awaiting-summary', summaryFieldId: 'summary', signatureNotice: 'Signatures are saved separately.' },
  } as Awaited<ReturnType<typeof fetchReviewInstanceForm>>;
  vi.mocked(fetchReviewInstanceForm).mockResolvedValue(form);
  vi.mocked(saveProgressReviewSummary).mockResolvedValue({ ...form,
    signatures: { ...form.signatures, participant: { required: true, signed: true } },
    progressReviewCompletion: { ...form.progressReviewCompletion!, stage: 'awaiting-signatures' },
  });
  open();
  const row = within((await screen.findByText('Synthetic awaiting-signature learner')).closest('tr')!);
  fireEvent.click(row.getByRole('button', { name: 'Meeting Summary' }));
  const dialog = within(await screen.findByRole('dialog', { name: 'Meeting Summary' }));
  fireEvent.change(await dialog.findByRole('textbox', { name: 'Meeting Summary' }), { target: { value: 'Agreed actions recorded.' } });
  fireEvent.click(dialog.getByRole('button', { name: 'Save Meeting Summary' }));
  expect(await row.findByText('Employer')).toBeVisible();
  expect(row.queryByText(/Meeting Summary also due/)).not.toBeInTheDocument();
});

it('confirms a saved summary draft without saying signatures are pending', async () => {
  vi.mocked(saveProgressReviewSummary).mockResolvedValue({
    instance: { id: 'imported-review:0', status: 'scheduled', completedAt: null },
  } as Awaited<ReturnType<typeof saveProgressReviewSummary>>);
  open();
  fireEvent.click(within((await screen.findByText('Synthetic scheduled learner')).closest('tr')!).getByRole('button', { name: 'Meeting Summary' }));
  const popup = await screen.findByRole('dialog', { name: 'Meeting Summary' });
  fireEvent.change(within(popup).getByRole('textbox', { name: 'Meeting Summary' }), { target: { value: 'Draft summary' } });
  fireEvent.click(within(popup).getByRole('button', { name: 'Save Meeting Summary' }));
  expect(await screen.findByText('Meeting Summary draft saved. Submit the review for signatures when ready.')).toBeVisible();
  expect(screen.queryByText('Meeting Summary saved. Waiting for the remaining signatures.')).not.toBeInTheDocument();
});
