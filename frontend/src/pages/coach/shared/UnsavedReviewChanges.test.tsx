import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { BrowserRouter, MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, expect, it, vi } from 'vitest';
import {
  fetchReviewInstanceForm, saveReviewInstanceAnswers, type ReviewInstanceFormDefinition,
} from '@/api/reviewInstances';
import { ReviewInstanceModal } from './ReviewInstanceModal';
import { fetchCoachCalendarEvents } from './calendarEvents';

vi.mock('@/api/reviewInstances', async original => ({
  ...await original<typeof import('@/api/reviewInstances')>(),
  fetchReviewInstanceForm: vi.fn(), saveReviewInstanceAnswers: vi.fn(),
}));
vi.mock('@/hooks/useCoachIdentity', () => ({ useCoachIdentity: () => ({
  email: 'coach@example.test', name: 'Example Coach', isInitialized: true, isViewingAsCoach: false,
}) }));
vi.mock('@/hooks/useAuth', () => ({ useAuth: () => ({ auth: {} }) }));
vi.mock('./calendarEvents', async original => ({
  ...await original<typeof import('./calendarEvents')>(), fetchCoachCalendarEvents: vi.fn(),
}));

afterEach(() => { cleanup(); vi.clearAllMocks(); });

const definition: ReviewInstanceFormDefinition = {
  source: 'curriculum',
  instance: { id: 'mcm-2', reviewTemplateId: 'mcm-template', learnerId: 1, programmeId: 'programme-1',
    occurrenceNumber: 2, status: 'in-progress', targetDate: '2026-06-30', startedAt: null, completedAt: null },
  template: { id: 'mcm-template', name: 'Monthly Coaching Meeting', reviewTypeCode: 'mcm',
    signatures: { advisor: false, participant: false, employer: false, referrer: false },
    visibleTo: { advisor: true, participant: true, employer: true, referrer: false },
    recurrence: { interval: 1, unit: 'months' }, notifications: {}, allowEditingPriorDays: 0 },
  sections: [{ id: 'next-month', title: 'Preparing for Next Month (10 minutes)', estimatedMinutes: 10,
    displayOrder: 1, enabled: true, fields: [
      { id: 'focus-field', title: 'Next Month Focus', fieldType: 'text_multiline', required: true,
        displayOrder: 1, configuration: {} },
    ] }],
  signatures: { advisor: { required: false, signed: false }, participant: { required: false, signed: false },
    employer: { required: false, signed: false }, referrer: { required: false, signed: false } },
  manualOverride: null,
};

function renderReview(onClose: () => void) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  vi.mocked(fetchCoachCalendarEvents).mockResolvedValue({ events: [] });
  return render(<QueryClientProvider client={client}><MemoryRouter><ReviewInstanceModal
    instanceId="mcm-2" onClose={onClose} presentation="page" /></MemoryRouter></QueryClientProvider>);
}

it('asks before Back discards unsaved answers, and can save the draft on the way out', async () => {
  vi.mocked(fetchReviewInstanceForm).mockResolvedValue(definition);
  vi.mocked(saveReviewInstanceAnswers).mockResolvedValue(definition);
  const onClose = vi.fn();
  renderReview(onClose);

  const answer = await screen.findByRole('textbox');
  fireEvent.change(answer, { target: { value: 'Finish the portfolio evidence.' } });
  fireEvent.click(screen.getByRole('button', { name: 'Back' }));

  const dialog = await screen.findByRole('dialog', { name: 'Save your answers before leaving?' });
  expect(onClose).not.toHaveBeenCalled();
  expect(dialog).toBeVisible();

  fireEvent.click(screen.getByRole('button', { name: /Save draft and leave/ }));
  await waitFor(() => expect(saveReviewInstanceAnswers).toHaveBeenCalledWith('mcm-2',
    { 'focus-field': 'Finish the portfolio evidence.' }));
  await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
});

it('leaves without saving when the coach chooses to discard the answers', async () => {
  vi.mocked(fetchReviewInstanceForm).mockResolvedValue(definition);
  const onClose = vi.fn();
  renderReview(onClose);

  fireEvent.change(await screen.findByRole('textbox'), { target: { value: 'Draft text' } });
  fireEvent.click(screen.getByRole('button', { name: 'Back' }));
  fireEvent.click(await screen.findByRole('button', { name: 'Leave without saving' }));

  await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
  expect(saveReviewInstanceAnswers).not.toHaveBeenCalled();
});

it('keeps the coach on the review when they choose to stay', async () => {
  vi.mocked(fetchReviewInstanceForm).mockResolvedValue(definition);
  const onClose = vi.fn();
  renderReview(onClose);

  fireEvent.change(await screen.findByRole('textbox'), { target: { value: 'Draft text' } });
  fireEvent.click(screen.getByRole('button', { name: 'Back' }));
  fireEvent.click(await screen.findByRole('button', { name: 'Stay on this review' }));

  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  expect(onClose).not.toHaveBeenCalled();
  expect(screen.getByRole('textbox')).toHaveValue('Draft text');
});

it('leaves straight away when nothing has been entered', async () => {
  vi.mocked(fetchReviewInstanceForm).mockResolvedValue(definition);
  const onClose = vi.fn();
  renderReview(onClose);

  await screen.findByRole('textbox');
  fireEvent.click(screen.getByRole('button', { name: 'Back' }));

  await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
});

it('warns on browser Back from an imported review with unsaved answers', async () => {
  const imported: ReviewInstanceFormDefinition = {
    ...definition, source: 'aptem', migratedForm: true, answerVersion: 'version-1',
    instance: { ...definition.instance, id: 'imported-review:example', occurrenceNumber: null },
    template: { ...definition.template, reviewTypeCode: 'aptem_progress_review', reviewFamily: 'PR' },
    sections: [{ ...definition.sections[0], fields: [
      { ...definition.sections[0].fields[0], configuration: { migrated: true } },
    ] }],
  };
  vi.mocked(fetchReviewInstanceForm).mockResolvedValue(imported);
  vi.mocked(fetchCoachCalendarEvents).mockResolvedValue({ events: [] });
  window.history.replaceState(null, '', '/coach/reviews');
  window.history.pushState(null, '', '/coach/review-instances/imported-review%3Aexample');

  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}><BrowserRouter><Routes>
    <Route path="/coach/reviews" element={<p>Review list</p>} />
    <Route path="/coach/review-instances/:instanceId" element={<ReviewInstanceModal
      instanceId="imported-review:example" onClose={vi.fn()} presentation="page" />} />
  </Routes></BrowserRouter></QueryClientProvider>);

  fireEvent.change(await screen.findByRole('textbox'), { target: { value: 'Unsaved imported answer' } });
  await act(async () => { window.history.back(); });
  expect(await screen.findByRole('dialog', { name: 'Save your answers before leaving?' })).toBeVisible();
  expect(screen.getByRole('textbox')).toHaveValue('Unsaved imported answer');
  expect(window.location.pathname).toBe('/coach/review-instances/imported-review%3Aexample');
});
