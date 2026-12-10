import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render as testingRender, screen, waitFor, within } from '@testing-library/react';
import { BrowserRouter, MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { fetchReviewInstanceForm, saveReviewInstanceAnswers, type ReviewInstanceFormDefinition } from '@/api/reviewInstances';
import { ReviewInstanceModal } from './ReviewInstanceModal';
import { fetchCoachCalendarEvents } from './calendarEvents';
import { installReviewHistoryGuard } from '@/lib/reviewHistoryGuard';

installReviewHistoryGuard();
vi.mock('./calendarEvents', async original => ({
  ...await original<typeof import('./calendarEvents')>(), fetchCoachCalendarEvents: vi.fn(),
}));

vi.mock('@/api/reviewInstances', async original => ({
  ...await original<typeof import('@/api/reviewInstances')>(),
  fetchReviewInstanceForm: vi.fn(), saveReviewInstanceAnswers: vi.fn(),
}));
const identity = vi.hoisted(() => ({ email: 'coach@example.invalid', isInitialized: true, isViewingAsCoach: false }));
vi.mock('@/hooks/useCoachIdentity', () => ({ useCoachIdentity: () => identity }));
vi.mock('@/hooks/useAuth', () => ({ useAuth: () => ({ auth: {} }) }));
vi.mock('./MigratedMeetingIntelligence', () => ({ MigratedMeetingIntelligence: () => null }));
vi.mock('./CoachMeetingArtifactsPanel', () => ({ CoachMeetingArtifactsPanel: () => null }));

function definition(imported = false): ReviewInstanceFormDefinition {
  return {
    source: imported ? 'aptem' : 'curriculum', migratedForm: imported, answerVersion: imported ? 'version-1' : undefined,
    instance: { id: imported ? 'imported-review:synthetic' : 'review-1', reviewTemplateId: 'template-1', learnerId: 1,
      programmeId: 'programme-1', occurrenceNumber: 1, status: 'in-progress', targetDate: '2026-12-05', startedAt: null, completedAt: null },
    template: { id: 'template-1', name: 'Synthetic review', reviewTypeCode: imported ? 'aptem_progress_review' : 'progress_review',
      signatures: { advisor: false, participant: false, employer: false, referrer: false },
      visibleTo: { advisor: true, participant: true, employer: true, referrer: false },
      recurrence: { interval: 1, unit: 'months' }, notifications: {}, allowEditingPriorDays: 0 },
    sections: [{ id: 'discussion', title: 'Discussion', estimatedMinutes: 5, displayOrder: 1, enabled: true,
      fields: [{ id: 'answer', title: 'Agreed action', fieldType: 'text_multiline', required: true, displayOrder: 1,
        configuration: {}, answer: 'Saved answer' }] }],
    signatures: { advisor: { required: false, signed: false }, participant: { required: false, signed: false },
      employer: { required: false, signed: false }, referrer: { required: false, signed: false } }, manualOverride: null,
  };
}

beforeEach(() => {
  vi.clearAllMocks(); identity.isViewingAsCoach = false;
  vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('Unexpected network request in isolated test')));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

async function mount({ imported = false, modal = false, readOnly = false } = {}) {
  const data = { ...definition(imported), readOnly };
  vi.mocked(fetchReviewInstanceForm).mockResolvedValue(data);
  vi.mocked(saveReviewInstanceAnswers).mockResolvedValue(data);
  const onClose = vi.fn();
  const view = render(<MemoryRouter><ReviewInstanceModal instanceId={data.instance.id} onClose={onClose}
    presentation={modal ? 'modal' : 'page'} /></MemoryRouter>);
  const answer = await screen.findByDisplayValue('Saved answer');
  return { ...view, onClose, answer, data };
}
async function askToLeave() {
  fireEvent.click(screen.getByRole('button', { name: 'Back' }));
  return screen.findByRole('dialog', { name: 'Save your answers before leaving?' });
}

it.each([false, true])('asks before leaving edited answers (imported=%s) and waits for the save', async imported => {
  const { onClose, answer, data } = await mount({ imported });
  let resolve!: (value: ReviewInstanceFormDefinition) => void;
  vi.mocked(saveReviewInstanceAnswers).mockImplementation(() => new Promise(done => { resolve = done; }));
  fireEvent.change(answer, { target: { value: 'New answer' } });
  const dialog = await askToLeave();
  expect(onClose).not.toHaveBeenCalled();
  fireEvent.click(within(dialog).getByRole('button', { name: 'Save draft and leave' }));
  await waitFor(() => expect(saveReviewInstanceAnswers).toHaveBeenCalledTimes(1));
  expect(saveReviewInstanceAnswers).toHaveBeenCalledWith(data.instance.id, { answer: 'New answer' },
    ...(imported ? [{ answerVersion: 'version-1', editedFields: ['answer'] }] : []));
  expect(onClose).not.toHaveBeenCalled();
  expect(within(dialog).getByRole('button', { name: 'Leave without saving' })).toBeDisabled();
  await act(async () => resolve(data));
  await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
  expect(fetch).not.toHaveBeenCalled();
});

it.each(['Server unavailable', 'This review has been updated by another user'])('keeps answers and permits retry after %s', async message => {
  const { onClose, answer, data } = await mount();
  vi.mocked(saveReviewInstanceAnswers).mockRejectedValueOnce(new Error(message)).mockResolvedValueOnce(data);
  fireEvent.change(answer, { target: { value: 'Keep this answer' } });
  const dialog = await askToLeave();
  fireEvent.click(within(dialog).getByRole('button', { name: 'Save draft and leave' }));
  expect(await within(dialog).findByRole('alert')).toHaveTextContent(message);
  expect(onClose).not.toHaveBeenCalled(); expect(answer).toHaveValue('Keep this answer');
  fireEvent.click(within(dialog).getByRole('button', { name: 'Save draft and leave' }));
  await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
});

it('does not leave when saving is aborted', async () => {
  const { onClose, answer } = await mount();
  vi.mocked(saveReviewInstanceAnswers).mockRejectedValueOnce(new DOMException('Cancelled', 'AbortError'));
  fireEvent.change(answer, { target: { value: 'Keep this answer' } });
  const dialog = await askToLeave();
  fireEvent.click(within(dialog).getByRole('button', { name: 'Save draft and leave' }));
  await waitFor(() => expect(within(dialog).getByRole('button', { name: 'Save draft and leave' })).toBeEnabled());
  expect(onClose).not.toHaveBeenCalled(); expect(answer).toHaveValue('Keep this answer');
});

it('keeps a newer edit made while an earlier snapshot is being saved', async () => {
  const { onClose, answer, data } = await mount();
  let resolve!: (value: ReviewInstanceFormDefinition) => void;
  vi.mocked(saveReviewInstanceAnswers).mockImplementationOnce(() => new Promise(done => { resolve = done; }));
  fireEvent.change(answer, { target: { value: 'Earlier draft' } });
  const dialog = await askToLeave();
  fireEvent.click(within(dialog).getByRole('button', { name: 'Save draft and leave' }));
  await waitFor(() => expect(saveReviewInstanceAnswers).toHaveBeenCalledTimes(1));
  fireEvent.change(answer, { target: { value: 'Newer draft' } });
  await act(async () => resolve(data));
  expect(await within(dialog).findByRole('alert')).toHaveTextContent('newer changes');
  expect(onClose).not.toHaveBeenCalled(); expect(answer).toHaveValue('Newer draft');
});

it('protects Back to reviews in the page header too', async () => {
  const { onClose, answer } = await mount();
  fireEvent.change(answer, { target: { value: 'Keep this answer' } });
  fireEvent.click(screen.getByRole('button', { name: 'Back to reviews' }));
  expect(await screen.findByRole('dialog')).toBeVisible(); expect(onClose).not.toHaveBeenCalled();
});

it('stays without saving and keeps keyboard focus in the confirmation until dismissed', async () => {
  const { onClose, answer } = await mount();
  fireEvent.change(answer, { target: { value: 'Keep this answer' } });
  const dialog = await askToLeave();
  const save = within(dialog).getByRole('button', { name: 'Save draft and leave' });
  const discard = within(dialog).getByRole('button', { name: 'Leave without saving' });
  expect(save).toHaveFocus(); fireEvent.keyDown(save, { key: 'Tab', shiftKey: true }); expect(discard).toHaveFocus();
  fireEvent.keyDown(discard, { key: 'Tab' }); expect(save).toHaveFocus();
  fireEvent.keyDown(dialog, { key: 'Escape' });
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  expect(onClose).not.toHaveBeenCalled(); expect(saveReviewInstanceAnswers).not.toHaveBeenCalled();
  expect(answer).toHaveValue('Keep this answer');
});

it('discards only after an explicit choice', async () => {
  const { onClose, answer } = await mount();
  fireEvent.change(answer, { target: { value: 'Discard this answer' } });
  const dialog = await askToLeave();
  fireEvent.click(within(dialog).getByRole('button', { name: 'Leave without saving' }));
  expect(onClose).toHaveBeenCalledTimes(1); expect(saveReviewInstanceAnswers).not.toHaveBeenCalled();
});

it.each(['untouched', 'reverted', 'saved', 'readonly', 'view-as'])('does not warn for %s answers', async state => {
  identity.isViewingAsCoach = state === 'view-as';
  const { onClose, answer } = await mount({ readOnly: state === 'readonly' });
  if (state === 'reverted' || state === 'saved') {
    fireEvent.change(answer, { target: { value: 'Changed' } });
    if (state === 'reverted') fireEvent.change(answer, { target: { value: 'Saved answer' } });
    else {
      fireEvent.click(screen.getByRole('button', { name: 'Save draft' }));
      await waitFor(() => expect(saveReviewInstanceAnswers).toHaveBeenCalledTimes(1));
      await waitFor(() => expect(screen.getByRole('button', { name: 'Back' })).toBeEnabled());
    }
  }
  fireEvent.click(screen.getByRole('button', { name: 'Back' }));
  expect(onClose).toHaveBeenCalledTimes(1); expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
});

it.each(['Cancel', 'Close form', 'backdrop'])('protects modal exit through %s', async exit => {
  const { container, onClose, answer } = await mount({ modal: true });
  fireEvent.change(answer, { target: { value: 'Modal draft' } });
  if (exit === 'backdrop') fireEvent.click(container.querySelector('.backdrop-blur-sm')!);
  else fireEvent.click(screen.getByRole('button', { name: exit }));
  expect(await screen.findByRole('dialog', { name: 'Save your answers before leaving?' })).toBeVisible();
  expect(onClose).not.toHaveBeenCalled();
});

function render(ui: Parameters<typeof testingRender>[0]) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return testingRender(ui, { wrapper: ({ children }) => <QueryClientProvider client={client}>{children}</QueryClientProvider> });
}

const incomingDefinition: ReviewInstanceFormDefinition = {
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

function renderIncomingReview(onClose: () => void) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  vi.mocked(fetchCoachCalendarEvents).mockResolvedValue({ events: [] });
  return render(<QueryClientProvider client={client}><MemoryRouter><ReviewInstanceModal
    instanceId="mcm-2" onClose={onClose} presentation="page" /></MemoryRouter></QueryClientProvider>);
}

it('asks before Back discards unsaved answers, and can save the draft on the way out', async () => {
  vi.mocked(fetchReviewInstanceForm).mockResolvedValue(incomingDefinition);
  vi.mocked(saveReviewInstanceAnswers).mockResolvedValue(incomingDefinition);
  const onClose = vi.fn();
  renderIncomingReview(onClose);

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
  vi.mocked(fetchReviewInstanceForm).mockResolvedValue(incomingDefinition);
  const onClose = vi.fn();
  renderIncomingReview(onClose);

  fireEvent.change(await screen.findByRole('textbox'), { target: { value: 'Draft text' } });
  fireEvent.click(screen.getByRole('button', { name: 'Back' }));
  fireEvent.click(await screen.findByRole('button', { name: 'Leave without saving' }));

  await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
  expect(saveReviewInstanceAnswers).not.toHaveBeenCalled();
});

it('keeps the coach on the review when they choose to stay', async () => {
  vi.mocked(fetchReviewInstanceForm).mockResolvedValue(incomingDefinition);
  const onClose = vi.fn();
  renderIncomingReview(onClose);

  fireEvent.change(await screen.findByRole('textbox'), { target: { value: 'Draft text' } });
  fireEvent.click(screen.getByRole('button', { name: 'Back' }));
  fireEvent.click(await screen.findByRole('button', { name: 'Stay on this review' }));

  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  expect(onClose).not.toHaveBeenCalled();
  expect(screen.getByRole('textbox')).toHaveValue('Draft text');
});

it('leaves straight away when nothing has been entered', async () => {
  vi.mocked(fetchReviewInstanceForm).mockResolvedValue(incomingDefinition);
  const onClose = vi.fn();
  renderIncomingReview(onClose);

  await screen.findByRole('textbox');
  fireEvent.click(screen.getByRole('button', { name: 'Back' }));

  await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
});

it('warns on browser Back from an imported review with unsaved answers', async () => {
  const imported: ReviewInstanceFormDefinition = {
    ...incomingDefinition, source: 'aptem', migratedForm: true, answerVersion: 'version-1',
    instance: { ...incomingDefinition.instance, id: 'imported-review:example', occurrenceNumber: null },
    template: { ...incomingDefinition.template, reviewTypeCode: 'aptem_progress_review', reviewFamily: 'PR' },
    sections: [{ ...incomingDefinition.sections[0], fields: [
      { ...incomingDefinition.sections[0].fields[0], configuration: { migrated: true } },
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
