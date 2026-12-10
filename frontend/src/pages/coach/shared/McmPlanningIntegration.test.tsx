import { cleanup, fireEvent, render as testingRender, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, expect, it, vi } from 'vitest';
import {
  completeReviewInstance, fetchReviewInstanceForm, fetchPreviousReviewSession, saveReviewInstanceAnswers, submitMigratedReview,
  MCM_OUTCOMES_KEY, MCM_TARGETS_KEY, type ReviewInstanceFormDefinition,
} from '@/api/reviewInstances';
import { ReviewInstanceModal } from './ReviewInstanceModal';

vi.mock('@/api/reviewInstances', async original => ({
  ...await original<typeof import('@/api/reviewInstances')>(),
  completeReviewInstance: vi.fn(), fetchReviewInstanceForm: vi.fn(), saveReviewInstanceAnswers: vi.fn(), submitMigratedReview: vi.fn(),
  fetchPreviousReviewSession: vi.fn(),
}));
vi.mock('@/hooks/useCoachIdentity', () => ({ useCoachIdentity: () => ({
  email: 'coach@example.test', name: 'Example Coach', isInitialized: true, isViewingAsCoach: false,
}) }));
vi.mock('@/hooks/useAuth', () => ({ useAuth: () => ({ auth: {} }) }));
vi.mock('./calendarEvents', async original => ({
  ...await original<typeof import('./calendarEvents')>(), fetchCoachCalendarEvents: vi.fn(), scheduleCoachCalendarEvent: vi.fn(),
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
      { id: 'evidence-field', title: 'Expected Evidence Next Month', fieldType: 'text_multiline', required: true,
        displayOrder: 2, configuration: {} },
    ] }],
  signatures: { advisor: { required: false, signed: false }, participant: { required: false, signed: false },
    employer: { required: false, signed: false }, referrer: { required: false, signed: false } },
  manualOverride: null,
  mcmPlanning: { targets: [], legacyTargets: [], previousInstanceId: 'mcm-1', previousOutcomes: {},
    previousTargets: [{ id: 'prior-goal', focus: 'Finish module one', evidence: 'Portfolio entry',
      dueAt: '2026-06-15T09:00:00Z' }] },
};

it.each(['MCM', 'PR', 'PR_SKILLS_RADAR'])('keeps signed %s targets and previous outcomes frozen', async family => {
  const saved = { ...definition.mcmPlanning!, targets: [{ id: 'saved-goal', focus: 'Signed action',
    evidence: 'Signed evidence', dueAt: '2026-07-20T09:30:00Z' }], previousOutcomes: { 'prior-goal': 'achieved' as const } };
  const signed: ReviewInstanceFormDefinition = {
    ...definition, source: 'aptem', migratedForm: true, readOnly: true,
    instance: { ...definition.instance, status: 'completed' },
    template: { ...definition.template, reviewFamily: family,
      reviewTypeCode: family === 'MCM' ? 'aptem_mcm' : 'aptem_progress_review' },
    mcmPlanning: undefined, reviewPlanning: saved,
    sections: family === 'MCM' ? definition.sections : [{ ...definition.sections[0], fields: [{
      ...definition.sections[0].fields[0], title: 'Agreed progress targets & actions from this review.',
    }] }],
  };
  vi.mocked(fetchReviewInstanceForm).mockResolvedValue(signed);
  render(<MemoryRouter><ReviewInstanceModal instanceId="signed-review" onClose={vi.fn()} presentation="page" /></MemoryRouter>);
  fireEvent.click(await screen.findByRole('button', { name: 'View target 1: Signed action' }));
  expect(screen.getByText('Signed evidence', { selector: 'p' })).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: /Targets agreed in the previous/ }));
  expect(screen.getByText('Achieved')).toBeVisible();
  expect(screen.queryByRole('button', { name: 'Add target' })).not.toBeInTheDocument();
  expect(screen.queryByRole('combobox', { name: /Outcome in this/ })).not.toBeInTheDocument();
  expect(fetchPreviousReviewSession).not.toHaveBeenCalled();
  expect(saveReviewInstanceAnswers).not.toHaveBeenCalled();
});

it('blocks saving if the previous context failed and retains the draft', async () => {
  const imported: ReviewInstanceFormDefinition = { ...definition, source: 'aptem', migratedForm: true,
    answerVersion: 'one', template: { ...definition.template, reviewTypeCode: 'aptem_mcm', reviewFamily: 'MCM' },
    mcmPlanning: undefined, reviewPlanning: definition.mcmPlanning };
  vi.mocked(fetchReviewInstanceForm).mockResolvedValue(imported);
  vi.mocked(fetchPreviousReviewSession).mockRejectedValue(new Error('Previous context unavailable'));
  render(<MemoryRouter><ReviewInstanceModal instanceId="imported-review:one" onClose={vi.fn()} presentation="page" /></MemoryRouter>);
  fireEvent.click(await screen.findByRole('button', { name: 'Add target' }));
  fireEvent.change(screen.getByRole('textbox', { name: /Target \/ action/ }), { target: { value: 'Keep this draft' } });
  fireEvent.click(screen.getByRole('button', { name: 'Save draft' }));
  expect(await screen.findByText('Load the previous review context before saving targets.')).toBeVisible();
  expect(screen.getByRole('textbox', { name: /Target \/ action/ })).toHaveValue('Keep this draft');
  expect(saveReviewInstanceAnswers).not.toHaveBeenCalled();
});

it('protects a changed previous-target outcome when saving before leaving fails', async () => {
  vi.mocked(fetchReviewInstanceForm).mockResolvedValue(definition);
  vi.mocked(saveReviewInstanceAnswers).mockRejectedValue(new Error('Save failed'));
  const onClose = vi.fn();
  render(<MemoryRouter><ReviewInstanceModal instanceId="mcm-2" onClose={onClose} presentation="page" /></MemoryRouter>);
  fireEvent.click(await screen.findByRole('button', { name: /Targets agreed in the previous MCM/ }));
  fireEvent.change(screen.getByRole('combobox', { name: /Outcome in this MCM/ }), { target: { value: 'partial' } });
  fireEvent.click(screen.getByRole('button', { name: 'Back to reviews' }));
  const dialog = await screen.findByRole('dialog');
  fireEvent.click(within(dialog).getByRole('button', { name: 'Save draft and leave' }));
  expect(await within(dialog).findByRole('alert')).toHaveTextContent('Save failed');
  expect(onClose).not.toHaveBeenCalled();
  expect(screen.getByRole('combobox', { name: /Outcome in this MCM/ })).toHaveValue('partial');
});

it('returns from the final step to each missing target detail before submitting', async () => {
  const imported: ReviewInstanceFormDefinition = {
    ...definition, source: 'aptem', migratedForm: true, answerVersion: 'version-1', localStatus: 'in-progress',
    instance: { ...definition.instance, id: 'imported-review:mcm-2' },
    template: { ...definition.template, reviewTypeCode: 'aptem_mcm', reviewFamily: 'MCM' },
    sections: [
      { ...definition.sections[0], fields: definition.sections[0].fields.map(field => ({
        ...field, answer: field.id === 'focus-field' ? '1. Finish module two' : '1. Portfolio item two',
      })) },
      { id: 'summary', title: 'Meeting Summary', estimatedMinutes: 5, displayOrder: 2, enabled: true,
        fields: [{ id: 'notes', title: 'Summary', fieldType: 'text_multiline', required: true,
          displayOrder: 1, configuration: {}, answer: 'Discussion recorded.' }] },
    ],
    mcmPlanning: undefined,
    reviewPlanning: { targets: [
      { id: 'first', focus: 'Finish module one', evidence: 'Portfolio item one', dueAt: '2026-07-15T09:00:00Z' },
      { id: 'second', focus: '', evidence: '', dueAt: '' },
    ], legacyTargets: [], previousInstanceId: null, previousTargets: [], previousOutcomes: {} },
  };
  vi.mocked(fetchReviewInstanceForm).mockResolvedValue(imported);
  vi.mocked(fetchPreviousReviewSession).mockResolvedValue({ available: false, summaryText: '', transcriptText: '',
    transcriptAvailable: false, transcriptTruncated: false });
  vi.mocked(submitMigratedReview).mockResolvedValue(imported);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}><MemoryRouter><ReviewInstanceModal
    instanceId="imported-review:mcm-2" onClose={vi.fn()} presentation="page" /></MemoryRouter></QueryClientProvider>);

  const planningStep = within(await screen.findByRole('navigation', { name: 'Review steps' }))
    .getByRole('button', { name: /Preparing for Next Month/ });
  expect(within(planningStep).getByText('Agreed targets incomplete')).toBeInTheDocument();
  expect(within(planningStep).queryByLabelText('Section complete')).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Next step' }));
  if (screen.queryByRole('button', { name: 'Next step' })) fireEvent.click(screen.getByRole('button', { name: 'Next step' }));
  fireEvent.click(screen.getByRole('button', { name: 'Complete review' }));
  expect(await screen.findByRole('textbox', { name: /Target \/ action \*/ })).toHaveFocus();
  expect(screen.getByRole('button', { name: /Edit target 2/ })).toHaveAttribute('aria-expanded', 'true');
  expect(submitMigratedReview).not.toHaveBeenCalled();

  fireEvent.change(screen.getByRole('textbox', { name: /Target \/ action \*/ }), { target: { value: 'Finish module two' } });
  if (screen.queryByRole('button', { name: 'Next step' })) fireEvent.click(screen.getByRole('button', { name: 'Next step' }));
  fireEvent.click(screen.getByRole('button', { name: 'Complete review' }));
  expect(await screen.findByRole('textbox', { name: /Expected evidence \*/ })).toHaveFocus();
  expect(submitMigratedReview).not.toHaveBeenCalled();

  fireEvent.change(screen.getByRole('textbox', { name: /Expected evidence \*/ }), { target: { value: 'Portfolio item two' } });
  if (screen.queryByRole('button', { name: 'Next step' })) fireEvent.click(screen.getByRole('button', { name: 'Next step' }));
  fireEvent.click(screen.getByRole('button', { name: 'Complete review' }));
  expect(screen.getByLabelText(/Deadline date and time/)).toHaveFocus();
  expect(submitMigratedReview).not.toHaveBeenCalled();

  fireEvent.change(screen.getByLabelText(/Deadline date and time/), { target: { value: '2026-07-20T10:30' } });
  expect(screen.queryByRole('button', { name: /Agreed targets incomplete/ })).not.toBeInTheDocument();
  if (screen.queryByRole('button', { name: 'Next step' })) fireEvent.click(screen.getByRole('button', { name: 'Next step' }));
  fireEvent.click(screen.getByRole('button', { name: 'Complete review' }));
  await waitFor(() => expect(submitMigratedReview).toHaveBeenCalledOnce());
});

it('preserves native MCM completion when no structured target was added', async () => {
  const native = { ...definition, sections: [{ ...definition.sections[0],
    fields: definition.sections[0].fields.map(field => ({ ...field, answer: 'Review notes recorded.' })) }] };
  vi.mocked(fetchReviewInstanceForm).mockResolvedValue(native);
  vi.mocked(completeReviewInstance).mockResolvedValue(native);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}><MemoryRouter><ReviewInstanceModal
    instanceId="mcm-2" onClose={vi.fn()} presentation="page" /></MemoryRouter></QueryClientProvider>);

  expect(await screen.findByRole('button', { name: 'Complete review' })).toBeVisible();
  expect(screen.queryByText('Agreed targets incomplete')).not.toBeInTheDocument();
  if (screen.queryByRole('button', { name: 'Next step' })) fireEvent.click(screen.getByRole('button', { name: 'Next step' }));
  fireEvent.click(screen.getByRole('button', { name: 'Complete review' }));
  await waitFor(() => expect(completeReviewInstance).toHaveBeenCalledOnce());
});

it('focuses Add target when native MCM planning answers are still required', async () => {
  vi.mocked(fetchReviewInstanceForm).mockResolvedValue(definition);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}><MemoryRouter><ReviewInstanceModal
    instanceId="mcm-2" onClose={vi.fn()} presentation="page" /></MemoryRouter></QueryClientProvider>);

  fireEvent.click(await screen.findByRole('button', { name: 'Complete review' }));
  expect(screen.getByRole('button', { name: 'Add target' })).toHaveFocus();
  expect(completeReviewInstance).not.toHaveBeenCalled();
});

it('saves current target deadlines and prior outcomes on the current MCM', async () => {
  vi.mocked(fetchReviewInstanceForm).mockResolvedValue(definition);
  vi.mocked(saveReviewInstanceAnswers).mockResolvedValue(definition);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}><MemoryRouter><ReviewInstanceModal
    instanceId="mcm-2" onClose={vi.fn()} presentation="page" /></MemoryRouter></QueryClientProvider>);

  fireEvent.click(await screen.findByRole('button', { name: /Targets agreed in the previous MCM/ }));
  fireEvent.change(screen.getByRole('combobox', { name: /Outcome in this MCM/ }), { target: { value: 'achieved' } });
  fireEvent.click(screen.getByRole('button', { name: 'Add target' }));
  fireEvent.change(screen.getByRole('textbox', { name: /Target \/ action \*/ }), { target: { value: 'Finish module two' } });
  fireEvent.change(screen.getByRole('textbox', { name: /Expected evidence \*/ }), { target: { value: 'Portfolio item two' } });
  fireEvent.change(screen.getByLabelText(/Deadline date and time/), { target: { value: '2026-07-20T10:30' } });
  fireEvent.click(screen.getByRole('button', { name: 'Save draft' }));

  await waitFor(() => expect(saveReviewInstanceAnswers).toHaveBeenCalledOnce());
  const [instanceId, answers] = vi.mocked(saveReviewInstanceAnswers).mock.calls[0];
  expect(instanceId).toBe('mcm-2');
  expect(answers[MCM_TARGETS_KEY]).toEqual([expect.objectContaining({
    focus: 'Finish module two', evidence: 'Portfolio item two', dueAt: '2026-07-20T09:30:00.000Z',
  })]);
  expect(answers[MCM_OUTCOMES_KEY]).toEqual({ previousInstanceId: 'mcm-1', statuses: { 'prior-goal': 'achieved' } });
  expect(answers['focus-field']).toContain('Finish module two');
  expect(answers['evidence-field']).toContain('Portfolio item two');
});

it('saves imported PR targets separately from template answers and follows up the prior PR', async () => {
  const imported: ReviewInstanceFormDefinition = {
    ...definition, source: 'aptem', migratedForm: true, answerVersion: 'version-1',
    instance: { ...definition.instance, id: 'imported-review:pr-2', occurrenceNumber: null },
    template: { ...definition.template, reviewTypeCode: 'aptem_progress_review', reviewFamily: 'PR' },
    sections: [{ ...definition.sections[0], id: 'progress-actions', title: 'Progress Targets & Actions',
      fields: [{ id: 'agreed-actions', title: 'Agreed progress targets & actions from this review.',
        fieldType: 'text_multiline', required: true, displayOrder: 1, configuration: { migrated: true } }] }],
    mcmPlanning: undefined,
    reviewPlanning: { targets: [], legacyTargets: [], previousInstanceId: null,
      previousTargets: [], previousOutcomes: {} },
  };
  vi.mocked(fetchReviewInstanceForm).mockResolvedValue(imported);
  vi.mocked(fetchPreviousReviewSession).mockResolvedValue({
    available: true, instance: { id: 'imported-review:pr-1', occurrenceNumber: null,
      targetDate: '2026-06-01', completedAt: null, status: 'completed' },
    review: { name: 'Progress Review' }, summaryText: '', transcriptText: '',
    transcriptAvailable: false, transcriptTruncated: false,
    planningTargets: [{ id: 'prior-goal', focus: 'Finish module one', evidence: 'Portfolio entry',
      dueAt: '2026-06-15T09:00:00Z' }],
  });
  vi.mocked(saveReviewInstanceAnswers).mockResolvedValue(imported);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}><MemoryRouter><ReviewInstanceModal
    instanceId="imported-review:pr-2" onClose={vi.fn()} presentation="page" /></MemoryRouter></QueryClientProvider>);

  fireEvent.click(await screen.findByRole('button', { name: /Targets agreed in the previous Progress Review/ }));
  fireEvent.change(screen.getByRole('combobox', { name: /Outcome in this Progress Review/ }), { target: { value: 'achieved' } });
  fireEvent.click(screen.getByRole('button', { name: 'Add target' }));
  fireEvent.change(screen.getByRole('textbox', { name: /Target \/ action \*/ }), { target: { value: 'Finish module two' } });
  fireEvent.change(screen.getByRole('textbox', { name: /Expected evidence \*/ }), { target: { value: 'Portfolio item two' } });
  fireEvent.change(screen.getByLabelText(/Deadline date and time/), { target: { value: '2026-07-20T10:30' } });
  fireEvent.click(screen.getByRole('button', { name: 'Save draft' }));

  await waitFor(() => expect(saveReviewInstanceAnswers).toHaveBeenCalledOnce());
  const [, answers, options] = vi.mocked(saveReviewInstanceAnswers).mock.calls[0];
  expect(answers).not.toHaveProperty(MCM_TARGETS_KEY);
  expect(answers['agreed-actions']).toContain('Finish module two');
  expect(options?.reviewPlanning?.targets).toEqual([expect.objectContaining({ dueAt: '2026-07-20T09:30:00.000Z' })]);
  expect(options?.reviewPlanning?.previousOutcomes).toEqual({
    previousInstanceId: 'imported-review:pr-1', statuses: { 'prior-goal': 'achieved' },
  });
});

function render(ui: Parameters<typeof testingRender>[0]) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return testingRender(ui, { wrapper: ({ children }) => <QueryClientProvider client={client}>{children}</QueryClientProvider> });
}
