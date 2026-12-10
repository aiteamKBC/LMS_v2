import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render as testingRender, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { fetchReviewInstanceForm, saveReviewInstanceAnswers, type ReviewInstanceFormDefinition } from '@/api/reviewInstances';
import { ReviewInstanceModal } from './ReviewInstanceModal';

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
