import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, expect, it, vi } from 'vitest';
import {
  fetchReviewInstanceForm, fetchPreviousReviewSession, saveReviewInstanceAnswers,
  MCM_OUTCOMES_KEY, MCM_TARGETS_KEY, type ReviewInstanceFormDefinition,
} from '@/api/reviewInstances';
import { ReviewInstanceModal } from './ReviewInstanceModal';

vi.mock('@/api/reviewInstances', async original => ({
  ...await original<typeof import('@/api/reviewInstances')>(),
  fetchReviewInstanceForm: vi.fn(), saveReviewInstanceAnswers: vi.fn(),
  fetchPreviousReviewSession: vi.fn(),
}));
vi.mock('@/hooks/useCoachIdentity', () => ({ useCoachIdentity: () => ({
  email: 'coach@example.test', name: 'Example Coach', isInitialized: true, isViewingAsCoach: false,
}) }));
vi.mock('@/hooks/useAuth', () => ({ useAuth: () => ({ auth: {} }) }));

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

it('keeps Complete review beside Save draft in the page footer on every step', async () => {
  vi.mocked(fetchReviewInstanceForm).mockResolvedValue({
    ...definition,
    sections: [...definition.sections, { id: 'next-step', title: 'Learning Resources', estimatedMinutes: 5,
      displayOrder: 2, enabled: true, fields: [] }],
  });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}><MemoryRouter><ReviewInstanceModal
    instanceId="mcm-2" onClose={vi.fn()} presentation="page" /></MemoryRouter></QueryClientProvider>);

  const complete = await screen.findByRole('button', { name: 'Complete review' });
  const saveFooter = screen.getByRole('button', { name: 'Save draft' }).closest('footer');
  expect(saveFooter).not.toBeNull();
  expect(within(saveFooter!).getByRole('button', { name: 'Complete review' })).toBe(complete);
  expect(screen.getAllByRole('button', { name: 'Complete review' })).toHaveLength(1);
  fireEvent.click(screen.getByRole('button', { name: 'Next step' }));
  expect(within(saveFooter!).getByRole('button', { name: 'Complete review' })).toBeVisible();
  expect(screen.getAllByRole('button', { name: 'Complete review' })).toHaveLength(1);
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
