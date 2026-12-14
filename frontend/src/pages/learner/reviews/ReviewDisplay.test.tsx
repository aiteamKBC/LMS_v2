import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, expect, it, vi } from 'vitest';
import type { ReviewInstanceFormDefinition } from '@/api/reviewInstances';
import type { LearnerCalendarEvent, LearnerReviewDefinition } from '@/api/learnerCalendar';
import { fetchReviewInstanceForm, submitMigratedReview } from '@/api/reviewInstances';
import { LearnerReviewInstanceForm } from './LearnerReviewInstanceForm';
import { ReviewInstanceModal } from '@/pages/coach/shared/ReviewInstanceModal';
import { NEXT_MCM_DELAY_REASON, NEXT_MEETING_QUESTION, NEXT_REVIEW_DELAY_REASON } from '@/pages/shared/nextReviewBooking';

vi.mock('@/api/reviewInstances', async original => ({
  ...await original<typeof import('@/api/reviewInstances')>(), fetchReviewInstanceForm: vi.fn(), submitMigratedReview: vi.fn(),
}));
vi.mock('@/hooks/useCoachIdentity', () => ({ useCoachIdentity: () => ({
  email: 'coach@example.test', name: 'Example Coach', isInitialized: true, isViewingAsCoach: false,
}) }));
vi.mock('@/hooks/useAuth', () => ({ useAuth: () => ({ auth: {} }) }));

afterEach(() => { cleanup(); vi.clearAllMocks(); });

function definition(family: string): ReviewInstanceFormDefinition {
  return {
    source: 'aptem', migratedForm: true, formAvailable: true, readOnly: true, localStatus: 'completed',
    instance: { id: 'imported-review:1', reviewTemplateId: '', learnerId: 1, programmeId: 'programme-1',
      occurrenceNumber: null, status: 'completed', targetDate: '2026-12-02', startedAt: null, completedAt: null },
    template: { id: '', name: `Phase B.5 validation ${family}`, reviewFamily: family,
      reviewTypeCode: family === 'MCM' ? 'aptem_mcm' : 'aptem_progress_review', topic: 'Risk Management',
      signatures: { advisor: false, participant: false, employer: false, referrer: false },
      visibleTo: { advisor: true, participant: true, employer: true, referrer: false },
      recurrence: { interval: 0, unit: 'none' }, notifications: {}, allowEditingPriorDays: 0 },
    sections: [], signatures: { advisor: { required: false, signed: false }, participant: { required: false, signed: false },
      employer: { required: false, signed: false }, referrer: { required: false, signed: false } },
    manualOverride: null,
  };
}

const families = [['MCM', 'Monthly Coaching Meeting'], ['PR', 'Progress Review'], ['PR_SKILLS_RADAR', 'Progress Review + Skills Radar']];

function deferredProgressReview(): ReviewInstanceFormDefinition {
  const data = definition('PR_SKILLS_RADAR');
  data.readOnly = false;
  data.localStatus = data.instance.status = 'scheduled';
  data.answerVersion = 'v1';
  data.progressReviewCompletion = { enabled: true, summaryFieldId: 'meeting-summary', stage: 'preparing',
    signatureNotice: 'The coach adds the summary separately without asking you to sign again.' };
  data.sections = ['Progress Checks', 'Learner Reflections', 'Manager Reflections', 'Tutor Reflections',
    'Additional Support', 'Safeguarding', 'Careers', 'Progress Targets', 'Confirm Next Meeting', 'Meeting Summary', 'Skills Radar']
    .map((title, index) => ({ id: `section-${index}`, title, estimatedMinutes: 0, displayOrder: index, enabled: true,
      fields: [{ id: title === 'Meeting Summary' ? 'meeting-summary' : `answer-${index}`, title: `${title} answer`,
        fieldType: 'text_multiline', required: true, displayOrder: 0,
        configuration: title === 'Meeting Summary' ? { semanticKey: 'meeting_summary' } : {},
        answer: title === 'Meeting Summary' ? '' : 'Recorded answer' }] }));
  return data;
}

it('shows ten PR steps and submits without a summary while preserving the original answers', async () => {
  const data = deferredProgressReview();
  const original = JSON.stringify(data);
  vi.mocked(fetchReviewInstanceForm).mockResolvedValue(data);
  vi.mocked(submitMigratedReview).mockResolvedValue({ ...data, readOnly: true, localStatus: 'awaiting-signature',
    instance: { ...data.instance, status: 'awaiting-signature' },
    progressReviewCompletion: { ...data.progressReviewCompletion!, stage: 'awaiting-summary' } });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}><MemoryRouter><ReviewInstanceModal instanceId={data.instance.id}
    onClose={vi.fn()} presentation="page" /></MemoryRouter></QueryClientProvider>);
  const nav = await screen.findByRole('navigation', { name: 'Review steps' });
  expect(nav.querySelectorAll('button')).toHaveLength(10);
  expect(nav).not.toHaveTextContent('Meeting Summary');
  expect(nav).toHaveTextContent('Skills Radar');
  fireEvent.click(screen.getByRole('button', { name: /Step 10\s*Skills Radar/ }));
  expect(screen.getByText('Step 10 of 10')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Submit Review' }));
  await waitFor(() => expect(submitMigratedReview).toHaveBeenCalledOnce());
  expect(vi.mocked(submitMigratedReview).mock.calls[0][1]).toEqual(Object.fromEntries(data.sections.flatMap(section => section.fields).map(field => [field.id, field.answer])));
  expect(JSON.stringify(data)).toBe(original);
});

it.each(['participant', 'employer'] as const)('shows the %s a saved summary separately from the ten signing steps', viewerRole => {
  const data = deferredProgressReview();
  data.localStatus = data.instance.status = 'awaiting-signature';
  data.readOnly = true;
  data.progressReviewCompletion = { ...data.progressReviewCompletion!, stage: 'awaiting-signatures', summarySavedAt: '2026-12-08T10:00:00Z' };
  data.sections[9].fields[0].answer = 'Separately saved summary';
  render(<MemoryRouter><LearnerReviewInstanceForm definition={data} viewerRole={viewerRole} /></MemoryRouter>);
  expect(screen.getAllByText(/^Section \d+ of 10$/)).toHaveLength(10);
  expect(screen.queryByRole('button', { name: 'Meeting Summary' })).not.toBeInTheDocument();
  fireEvent.click(screen.getByText('Saved Meeting Summary'));
  expect(screen.getByText('Separately saved summary')).toBeVisible();
  expect(screen.queryByRole('textbox', { name: 'Meeting Summary answer' })).not.toBeInTheDocument();
});

it.each(['MCM', 'PR_SKILLS_RADAR'])('preserves the inline summary for the original %s completion workflow', family => {
  const data = deferredProgressReview();
  data.template.reviewFamily = family;
  data.template.reviewTypeCode = family === 'MCM' ? 'aptem_mcm' : 'aptem_progress_review';
  delete data.progressReviewCompletion;
  data.readOnly = true;
  data.instance.status = 'completed';
  render(<MemoryRouter><LearnerReviewInstanceForm definition={data} /></MemoryRouter>);
  expect(screen.getAllByText(/^Section \d+ of 11$/)).toHaveLength(11);
  expect(screen.getByRole('button', { name: 'Meeting Summary' })).toBeInTheDocument();
});

it('keeps additional custom questions when the summary shares their section', () => {
  const data = deferredProgressReview();
  data.sections[9].fields.push({ id: 'custom-note', title: 'Additional review note', fieldType: 'text_multiline',
    required: false, displayOrder: 1, configuration: {}, answer: 'Keep this custom answer' });
  render(<MemoryRouter><LearnerReviewInstanceForm definition={data} /></MemoryRouter>);
  fireEvent.click(screen.getByRole('button', { name: 'Meeting Summary' }));
  expect(screen.getByText('Keep this custom answer')).toBeVisible();
  expect(screen.queryByText('Meeting Summary answer')).not.toBeInTheDocument();
  expect(data.sections[9].fields).toHaveLength(2);
});

it.each(families)('shows the public %s title on the actual coach form', async (family, title) => {
  const data = definition(family);
  vi.mocked(fetchReviewInstanceForm).mockResolvedValue(data);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}><MemoryRouter><ReviewInstanceModal instanceId={data.instance.id}
    onClose={vi.fn()} presentation="page" /></MemoryRouter></QueryClientProvider>);
  expect(await screen.findByRole('heading', { name: title, level: 1 })).toBeVisible();
  expect(screen.getByText('Risk Management')).toBeVisible();
  expect(screen.queryByText(/Phase B\.5|#null|#undefined/)).not.toBeInTheDocument();
  expect(data.template.name).toBe(`Phase B.5 validation ${family}`);
});

it.each(['participant', 'employer'] as const)('uses identical naming for the %s form without changing its data', viewerRole => {
  const data = definition('PR_SKILLS_RADAR');
  render(<MemoryRouter><LearnerReviewInstanceForm definition={data} viewerRole={viewerRole} /></MemoryRouter>);
  expect(screen.getByTestId('learner-review-instance-title')).toHaveTextContent(/^Progress Review \+ Skills Radar$/);
  expect(screen.getByText('Risk Management')).toBeVisible();
  expect(screen.queryByText(/Phase B\.5|#null|#undefined/)).not.toBeInTheDocument();
  expect(data.template.name).toBe('Phase B.5 validation PR_SKILLS_RADAR');
});

it('shows saved imported PR + Skills Radar targets and prior outcomes to the learner', () => {
  const data = definition('PR_SKILLS_RADAR');
  data.sections = [{ id: 'targets', title: 'Progress Targets & Actions', estimatedMinutes: 0,
    displayOrder: 1, enabled: true, fields: [{ id: 'agreed',
      title: 'Agreed progress targets & actions from this review.', fieldType: 'text_multiline',
      required: true, displayOrder: 1, configuration: {}, answer: 'Complete module two' }] }];
  data.reviewPlanning = {
    targets: [{ id: 'new-goal', focus: 'Complete module two', evidence: 'Portfolio item two',
      dueAt: '2027-01-15T10:00:00Z' }], legacyTargets: [],
    previousInstanceId: 'imported-review:prior',
    previousTargets: [{ id: 'old-goal', focus: 'Complete module one', evidence: 'Portfolio item one',
      dueAt: '2026-12-15T10:00:00Z' }], previousOutcomes: { 'old-goal': 'achieved' },
  };
  render(<MemoryRouter><LearnerReviewInstanceForm definition={data} /></MemoryRouter>);
  fireEvent.click(screen.getByRole('button', { name: /Targets agreed in the previous Progress Review/ }));
  expect(screen.getByText(/Complete module two/)).toBeVisible();
  expect(screen.getByText('Achieved')).toBeVisible();
});

it('keeps the original No reason visible in a completed imported MCM', () => {
  const data = definition('MCM');
  data.sections = [{ id: 'confirm-next', title: 'Confirm Next Meeting & Close (5 minutes)',
    estimatedMinutes: 5, displayOrder: 1, enabled: true, fields: [{ id: 'confirmation',
      title: NEXT_MEETING_QUESTION, fieldType: 'boolean_case_block', required: true,
      displayOrder: 1, configuration: { respondentRoles: ['participant'] }, answer: 'no',
      yesFields: [], noFields: [{ id: 'reason', title: 'Why?', fieldType: 'text_multiline', required: true,
        displayOrder: 1, configuration: { respondentRoles: ['participant'] }, answer: 'Booking was deferred.' }] }] }];
  render(<MemoryRouter><LearnerReviewInstanceForm definition={data} /></MemoryRouter>);

  expect(screen.getByText('Why?')).toBeVisible();
  expect(screen.getByText('Booking was deferred.')).toBeVisible();
  expect(screen.queryByText(NEXT_MCM_DELAY_REASON)).not.toBeInTheDocument();
});

it('saves an explained No from an editable imported MCM without booking the next one', async () => {
  const data = { ...definition('MCM'), readOnly: false, localStatus: 'in-progress', answerVersion: 'version-1',
    instance: { ...definition('MCM').instance, status: 'in-progress' as const },
    sections: [{ id: 'confirm-next', title: 'Confirm Next Meeting & Close (5 minutes)',
      estimatedMinutes: 5, displayOrder: 1, enabled: true, fields: [{ id: 'confirmation',
        title: NEXT_MEETING_QUESTION, fieldType: 'boolean_case_block' as const, required: true,
        displayOrder: 1, configuration: { respondentRoles: ['participant'] },
        yesFields: [], noFields: [{ id: 'reason', title: 'Why?', fieldType: 'text_multiline' as const,
          required: true, displayOrder: 1, configuration: { respondentRoles: ['participant'] } }] }] }],
  };
  const current = { id: 'imported-review:1', eventKey: 'imported-review:1', source: 'mcr',
    reviewTypeCode: 'mcm', occurrenceNumber: 1, status: 'in-progress' };
  const next = { id: 'next-mcm', eventKey: 'next-mcm', source: 'mcr', reviewTypeCode: 'mcm',
    occurrenceNumber: 2, status: 'not-scheduled' };
  const onSaveAnswers = vi.fn().mockResolvedValue(data);
  render(<MemoryRouter><LearnerReviewInstanceForm definition={data} onSaveAnswers={onSaveAnswers}
    canBookNext onBookNext={vi.fn()} nextMcmEvents={[current, next] as LearnerCalendarEvent[]} /></MemoryRouter>);

  expect(await screen.findByRole('button', { name: 'Book next Monthly Coaching Meeting' })).toBeVisible();
  expect(screen.getByText(NEXT_MCM_DELAY_REASON)).toBeVisible();
  fireEvent.change(screen.getByRole('textbox'), { target: { value: 'The learner needs to confirm availability.' } });
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Save my answers' })); });
  await waitFor(() => expect(onSaveAnswers).toHaveBeenCalledWith(expect.objectContaining({
    confirmation: 'no', reason: 'The learner needs to confirm availability.',
  }), 'version-1'));
});

it('derives the next MCM answer from the booking and offers the appropriate action', async () => {
  const data: LearnerReviewDefinition = {
    ...definition('MCM'), source: 'curriculum', migratedForm: false, readOnly: false,
    instance: { ...definition('MCM').instance, status: 'in-progress' },
    sections: [{ id: 'confirm-next', title: 'Confirm Next Meeting & Close (5 minutes)',
      estimatedMinutes: 5, displayOrder: 1, enabled: true, fields: [{ id: 'confirmation',
        title: NEXT_MEETING_QUESTION, fieldType: 'boolean_case_block', required: true,
        displayOrder: 1, configuration: { respondentRoles: ['participant'] },
        yesFields: [{ id: 'next-date', title: 'The date for the next coaching session is',
          fieldType: 'date', required: true, displayOrder: 1,
          configuration: { respondentRoles: ['participant'] } }],
        noFields: [{ id: 'reason', title: 'Why?', fieldType: 'text_multiline', required: true,
          displayOrder: 1, configuration: { respondentRoles: ['participant'] } }] }] }],
  };
  const current = { id: 'imported-review:1', eventKey: 'imported-review:1', source: 'mcr',
    reviewTypeCode: 'mcm', occurrenceNumber: 1, status: 'in-progress' };
  const next = { id: 'next-mcm', eventKey: 'next-mcm', source: 'mcr', reviewTypeCode: 'mcm',
    occurrenceNumber: 2, status: 'scheduled', bookingReserved: true,
    scheduledDate: '2026-12-20', scheduledTime: '10:15' };
  const onSaveAnswers = vi.fn().mockResolvedValue(data);
  const onBookNext = vi.fn();
  const unbooked = { ...next, status: 'not-scheduled', bookingReserved: false,
    scheduledDate: null, scheduledTime: null };
  const { rerender } = render(<MemoryRouter><LearnerReviewInstanceForm definition={data} onSaveAnswers={onSaveAnswers}
    canBookNext onBookNext={onBookNext}
    nextMcmEvents={[current, unbooked] as LearnerCalendarEvent[]} /></MemoryRouter>);

  expect(screen.getByText('No booking for the next MCM has been confirmed.')).toBeVisible();
  expect(screen.queryByRole('button', { name: 'yes' })).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'no' })).not.toBeInTheDocument();
  expect(screen.queryByText(/Next MCM booked for/)).not.toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Book next Monthly Coaching Meeting' })).toBeVisible();
  expect(screen.getByText(NEXT_MCM_DELAY_REASON)).toBeVisible();
  expect(screen.queryByText('Why?')).not.toBeInTheDocument();
  rerender(<MemoryRouter><LearnerReviewInstanceForm definition={data} onSaveAnswers={onSaveAnswers}
    canBookNext onBookNext={onBookNext}
    nextMcmEvents={[current, next] as LearnerCalendarEvent[]} /></MemoryRouter>);

  expect(await screen.findByText(/Next MCM booked for/)).toHaveTextContent('20 Dec 2026 at 10:15');
  await waitFor(() => expect(screen.queryByText(NEXT_MCM_DELAY_REASON)).not.toBeInTheDocument());
  fireEvent.click(screen.getByRole('button', { name: 'Reschedule next Monthly Coaching Meeting' }));
  expect(onBookNext).toHaveBeenCalledWith(data.instance.id);
  rerender(<MemoryRouter><LearnerReviewInstanceForm definition={data} onSaveAnswers={onSaveAnswers}
    canBookNext onBookNext={onBookNext} nextBookingCompleted={{ eventId: next.id, revision: 1 }}
    nextMcmEvents={[current, next] as LearnerCalendarEvent[]} /></MemoryRouter>);
  expect(screen.queryByText(NEXT_MCM_DELAY_REASON)).not.toBeInTheDocument();
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Save my answers' })); });
  expect(onSaveAnswers).toHaveBeenCalledWith(expect.objectContaining({ confirmation: 'yes', 'next-date': '2026-12-20' }));
  expect(onSaveAnswers.mock.calls[0][0].reason).toBeUndefined();
  expect(screen.queryByRole('button', { name: 'no' })).not.toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Reschedule next Monthly Coaching Meeting' })).toBeVisible();
});

it('shows Book or Reschedule for the learner Progress Review without Yes/No controls', async () => {
  const data = { ...definition('PR'), readOnly: false, localStatus: 'in-progress',
    instance: { ...definition('PR').instance, status: 'in-progress' as const },
    sections: [{ id: 'confirm-next', title: 'Confirm Next Meeting & Close (5 minutes)',
      estimatedMinutes: 5, displayOrder: 1, enabled: true, fields: [{ id: 'confirmation',
        title: NEXT_MEETING_QUESTION, fieldType: 'boolean_case_block' as const, required: true,
        displayOrder: 1, configuration: { respondentRoles: ['participant'] },
        yesFields: [], noFields: [{ id: 'reason', title: 'Why?', fieldType: 'text_multiline' as const,
          required: true, displayOrder: 1, configuration: { respondentRoles: ['participant'] } }] }] }],
  };
  const current = { id: 'imported-review:1', eventKey: 'imported-review:1', source: 'mcr',
    reviewTypeCode: 'progress_review', occurrenceNumber: 1, status: 'in-progress' };
  const next = { id: 'next-pr', eventKey: 'next-pr', source: 'mcr', reviewTypeCode: 'progress_review',
    occurrenceNumber: 2, status: 'not-scheduled' };
  const onBookNext = vi.fn();
  const { rerender } = render(<MemoryRouter><LearnerReviewInstanceForm definition={data}
    onSaveAnswers={vi.fn().mockResolvedValue(data)} canBookNext onBookNext={onBookNext}
    nextMcmEvents={[current, next] as LearnerCalendarEvent[]} /></MemoryRouter>);

  expect(await screen.findByRole('button', { name: 'Book next Progress Review' })).toBeVisible();
  expect(screen.queryByRole('button', { name: 'yes' })).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'no' })).not.toBeInTheDocument();
  expect(await screen.findByText(NEXT_REVIEW_DELAY_REASON)).toBeVisible();
  const booked = { ...next, status: 'scheduled', scheduledDate: '2026-12-20', scheduledTime: '10:15',
    bookingReserved: true };
  rerender(<MemoryRouter><LearnerReviewInstanceForm definition={data}
    onSaveAnswers={vi.fn().mockResolvedValue(data)} canBookNext onBookNext={onBookNext}
    nextMcmEvents={[current, booked] as LearnerCalendarEvent[]} /></MemoryRouter>);
  expect(await screen.findByText(/Next Progress Review booked for/)).toHaveTextContent('20 Dec 2026 at 10:15');
  await waitFor(() => expect(screen.queryByText(NEXT_REVIEW_DELAY_REASON)).not.toBeInTheDocument());
  fireEvent.click(screen.getByRole('button', { name: 'Reschedule next Progress Review' }));
  expect(onBookNext).toHaveBeenCalledWith(data.instance.id);
});
