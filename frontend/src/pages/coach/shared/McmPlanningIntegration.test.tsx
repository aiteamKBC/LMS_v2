import { cleanup, fireEvent, render as testingRender, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import Swal from 'sweetalert2';
import * as coachTransport from '@/lib/coachFetch';
import { afterEach, expect, it, vi } from 'vitest';
import {
  bookMigratedReview, cancelMigratedReviewMeeting, completeReviewInstance, fetchCoachReviewSlots, fetchNextMcmSelection, fetchReviewInstanceForm,
  fetchPreviousReviewSession, rescheduleMigratedReview, saveNextMcmSelection, saveReviewInstanceAnswers, submitMigratedReview,
  MCM_OUTCOMES_KEY, MCM_TARGETS_KEY, type ReviewInstanceFormDefinition,
} from '@/api/reviewInstances';
import { ReviewInstanceModal } from './ReviewInstanceModal';
import { fetchCoachCalendarEvents, scheduleCoachCalendarEvent, type CoachCalendarEvent } from './calendarEvents';
import { NEXT_MCM_DELAY_REASON, NEXT_MEETING_QUESTION, NEXT_REVIEW_DELAY_REASON } from '@/pages/shared/nextReviewBooking';

const coachViewAs = vi.hoisted(() => ({ enabled: false }));

vi.mock('@/api/reviewInstances', async original => ({
  ...await original<typeof import('@/api/reviewInstances')>(),
  bookMigratedReview: vi.fn(), fetchCoachReviewSlots: vi.fn(), fetchNextMcmSelection: vi.fn(), saveNextMcmSelection: vi.fn(),
  cancelMigratedReviewMeeting: vi.fn(), completeReviewInstance: vi.fn(), fetchReviewInstanceForm: vi.fn(), rescheduleMigratedReview: vi.fn(),
  saveReviewInstanceAnswers: vi.fn(), submitMigratedReview: vi.fn(),
  fetchPreviousReviewSession: vi.fn(),
}));
vi.mock('@/hooks/useCoachIdentity', () => ({ useCoachIdentity: () => ({
  email: 'coach@example.test', name: 'Example Coach', isInitialized: true, isViewingAsCoach: coachViewAs.enabled,
}) }));
vi.mock('@/hooks/useAuth', () => ({ useAuth: () => ({ auth: {} }) }));
vi.mock('./calendarEvents', async original => ({
  ...await original<typeof import('./calendarEvents')>(), fetchCoachCalendarEvents: vi.fn(), scheduleCoachCalendarEvent: vi.fn(),
}));

afterEach(() => { cleanup(); coachViewAs.enabled = false; vi.clearAllMocks(); vi.restoreAllMocks(); });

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

it('shows an existing next MCM and opens rescheduling without Yes/No controls', async () => {
  const bookingSection: ReviewInstanceFormDefinition['sections'][number] = {
    id: 'confirm-next', title: 'Confirm Next Meeting & Close (5 minutes)', estimatedMinutes: 5,
    displayOrder: 1, enabled: true, fields: [{ id: 'confirmation', title: NEXT_MEETING_QUESTION,
      fieldType: 'boolean_case_block', required: true, displayOrder: 1, configuration: {}, answer: 'no',
      yesFields: [{ id: 'next-date', title: 'The date for the next coaching session is',
        fieldType: 'date', required: true, displayOrder: 1, configuration: {} }],
      noFields: [{ id: 'reason', title: 'Why?', fieldType: 'text_multiline', required: true,
        displayOrder: 1, configuration: {}, answer: 'Booking was deferred.' }] }],
  };
  vi.mocked(fetchReviewInstanceForm).mockResolvedValue({ ...definition, mcmPlanning: undefined, sections: [bookingSection] });
  vi.mocked(saveReviewInstanceAnswers).mockResolvedValue({ ...definition, mcmPlanning: undefined, sections: [bookingSection] });
  const current: CoachCalendarEvent = { id: 'mcm-current', title: 'Current MCM', type: 'coaching',
    source: 'mcr', status: 'in-progress', learnerId: '1', reviewTemplateId: 'mcm-template',
    reviewInstanceId: 'mcm-2', occurrenceNumber: 2 };
  const next: CoachCalendarEvent = { ...current, id: 'mcm-next', title: 'Next MCM',
    reviewInstanceId: 'mcm-3', occurrenceNumber: 3, status: 'scheduled',
    scheduledDate: '2026-07-20', scheduledTime: '09:30' };
  const moved = { ...next, scheduledDate: '2026-07-22', scheduledTime: '10:00' };
  let savedNewTime = false;
  vi.mocked(fetchCoachCalendarEvents).mockImplementation(async () => ({ events: [current, savedNewTime ? moved : next] }));
  vi.mocked(scheduleCoachCalendarEvent).mockImplementation(async () => {
    savedNewTime = true;
    return { event: moved };
  });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}><MemoryRouter><ReviewInstanceModal
    instanceId="mcm-2" onClose={vi.fn()} presentation="page" /></MemoryRouter></QueryClientProvider>);

  await waitFor(() => expect(fetchCoachCalendarEvents).toHaveBeenCalled());
  expect(await screen.findByText(/Next MCM booked for/)).toHaveTextContent('20 Jul 2026 at 09:30');
  await waitFor(() => expect(screen.queryByText(NEXT_MCM_DELAY_REASON)).not.toBeInTheDocument());
  expect(screen.queryByDisplayValue('2026-07-20')).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'yes' })).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'no' })).not.toBeInTheDocument();
  expect(screen.getByText(/Next MCM booked for/)).toBeVisible();
  const reschedule = screen.getByRole('button', { name: 'Reschedule next Monthly Coaching Meeting' });
  HTMLDialogElement.prototype.showModal = function () { this.setAttribute('open', ''); };
  HTMLDialogElement.prototype.close = function () { this.removeAttribute('open'); };
  fireEvent.click(reschedule);
  expect(await screen.findByRole('dialog', { name: 'Reschedule next Monthly Coaching Meeting' })).toBeVisible();
  expect(screen.getByRole('button', { name: 'Save new time' })).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Close booking' }));
  fireEvent.click(screen.getByRole('button', { name: 'Save draft' }));
  await waitFor(() => expect(saveReviewInstanceAnswers).toHaveBeenCalled());
  expect(vi.mocked(saveReviewInstanceAnswers).mock.calls[0][1]).toMatchObject({ confirmation: 'yes', 'next-date': '2026-07-20' });
  expect(vi.mocked(saveReviewInstanceAnswers).mock.calls[0][1]).not.toHaveProperty('reason');
  fireEvent.click(screen.getByRole('button', { name: 'Reschedule next Monthly Coaching Meeting' }));
  await screen.findByRole('dialog', { name: 'Reschedule next Monthly Coaching Meeting' });
  fireEvent.change(screen.getByLabelText('Date'), { target: { value: '2026-07-22' } });
  fireEvent.change(screen.getByLabelText(/Time.*UK time/), { target: { value: '10:00' } });
  fireEvent.click(screen.getByRole('button', { name: 'Save new time' }));
  await waitFor(() => expect(scheduleCoachCalendarEvent).toHaveBeenCalled());
  await waitFor(() => expect(screen.getByText(/Next MCM booked for/)).toHaveTextContent('22 Jul 2026 at 10:00'));
  await waitFor(() => expect(screen.queryByText(NEXT_MCM_DELAY_REASON)).not.toBeInTheDocument());
  fireEvent.click(screen.getByRole('button', { name: 'Save draft' }));
  await waitFor(() => expect(saveReviewInstanceAnswers).toHaveBeenCalledTimes(2));
  expect(vi.mocked(saveReviewInstanceAnswers).mock.calls[1][1]).toMatchObject({ confirmation: 'yes', 'next-date': '2026-07-22' });
  expect(vi.mocked(saveReviewInstanceAnswers).mock.calls[1][1]).not.toHaveProperty('reason');
});

it('recommends the next Aptem MCM but saves and reopens an earlier choice from review history', async () => {
  const currentKey = 'imported-review:current';
  const earlierKey = 'imported-review:earlier';
  const firstKey = 'imported-review:first';
  const laterKey = 'imported-review:later';
  const currentForm: ReviewInstanceFormDefinition = {
    ...definition, source: 'aptem', migratedForm: true, mcmPlanning: undefined, answerVersion: 'version-1',
    instance: { ...definition.instance, id: currentKey },
    template: { ...definition.template, reviewTypeCode: 'aptem_mcm' },
    booking: { booked: true, canBook: false, canReschedule: true, conflict: false, eventKey: currentKey,
      scheduledDate: '2098-12-17', scheduledTime: '12:00', durationMinutes: 60, meetingLink: null, syncState: 'synced',
      status: 'in-progress' },
    sections: [{ ...definition.sections[0], fields: [{ id: 'confirmation', title: NEXT_MEETING_QUESTION,
      fieldType: 'boolean', required: false, displayOrder: 1, configuration: {} }] }],
  };
  const bookableForm: ReviewInstanceFormDefinition = {
    ...currentForm,
    instance: { ...currentForm.instance, id: earlierKey, status: 'not-scheduled', targetDate: '2098-10-24' },
    booking: { booked: false, canBook: true, conflict: false, eventKey: null,
      scheduledDate: null, scheduledTime: null, durationMinutes: null, meetingLink: null, syncState: null },
  };
  const aptemEvent = (eventKey: string, detail: Partial<CoachCalendarEvent>): CoachCalendarEvent => ({
    id: eventKey, eventKey, learnerId: '1', source: 'mcr', type: 'coaching', reviewSource: 'aptem',
    importedReviewType: 'Monthly Coaching Meeting', title: 'Monthly Coaching Meeting', status: 'not-scheduled', ...detail,
  });
  const rows = [
    aptemEvent(currentKey, { sequence: 5, targetDate: '2098-11-24', status: 'in-progress', sourceStatus: 'in-progress',
      scheduledDate: '2098-12-17', scheduledTime: '12:00', bookingReserved: true, calendarEventKey: currentKey, syncState: 'synced' }),
    aptemEvent(firstKey, { sequence: 7, targetDate: '2098-12-24' }),
    aptemEvent(laterKey, { sequence: 8, targetDate: '2099-01-23' }),
  ];
  const history = [
    aptemEvent('imported-review:previous-one', { sequence: 1, targetDate: '2098-07-24', status: 'completed' }),
    aptemEvent('imported-review:previous-two', { sequence: 2, targetDate: '2098-08-24', status: 'completed' }),
    aptemEvent(earlierKey, { sequence: 4, targetDate: '2098-10-24' }),
    aptemEvent('imported-review:completed', { sequence: 6, targetDate: '2098-11-27', status: 'completed' }),
    aptemEvent('imported-review:someone-else', { learnerId: '2', sequence: 9, targetDate: '2099-02-24' }),
  ];
  const fetchHistory = vi.spyOn(coachTransport, 'coachFetch').mockImplementation(async url => {
    return Response.json(url === '/coach_api/coach/learners/1/reviews' ? { events: history } : { link: null });
  });
  let selectedKey: string | null = null;
  const date = '2099-01-28';
  const rescheduledCurrentDate = '2099-01-27';
  vi.mocked(fetchReviewInstanceForm).mockImplementation(async id => id === currentKey ? currentForm : bookableForm);
  vi.mocked(fetchNextMcmSelection).mockImplementation(async () => ({ reviewKey: selectedKey }));
  vi.mocked(saveNextMcmSelection).mockImplementation(async (_review, key) => {
    selectedKey = key;
    return { reviewKey: key };
  });
  vi.mocked(fetchCoachCalendarEvents).mockImplementation(async () => ({ events: rows }));
  vi.mocked(fetchCoachReviewSlots).mockResolvedValue(['09:00']);
  vi.mocked(rescheduleMigratedReview).mockImplementation(async () => {
    rows[0] = { ...rows[0], scheduledDate: rescheduledCurrentDate, scheduledTime: '09:00' };
    return { ...currentForm, booking: { ...currentForm.booking!, scheduledDate: rescheduledCurrentDate, scheduledTime: '09:00' } };
  });
  vi.mocked(bookMigratedReview).mockImplementation(async () => {
    history[2] = { ...history[2], status: 'scheduled', scheduledDate: date, scheduledTime: '09:00',
      calendarEventKey: earlierKey, bookingReserved: true, syncState: 'synced' };
    return { ...bookableForm, instance: { ...bookableForm.instance, status: 'scheduled' },
      booking: { ...bookableForm.booking!, booked: true, eventKey: earlierKey, scheduledDate: date,
        scheduledTime: '09:00', durationMinutes: 60, syncState: 'synced' } };
  });
  const open = () => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <MemoryRouter><ReviewInstanceModal instanceId={currentKey} onClose={vi.fn()} presentation="page" /></MemoryRouter>
  </QueryClientProvider>);
  const view = open();
  fireEvent.click(await screen.findByRole('button', { name: 'Book next Monthly Coaching Meeting' }));
  const picker = screen.getByRole('dialog', { name: 'Choose the next Monthly Coaching Meeting' });
  const timeline = within(picker).getByRole('region', { name: 'Monthly coaching programme timeline' });
  const recommended = within(timeline).getByRole('button', { name: /MCM 7.*Planned.*Recommended/ });
  expect(recommended).toHaveFocus();
  expect(recommended).toHaveAttribute('aria-pressed', 'true');
  await within(timeline).findByText('MCM 1');
  expect(fetchHistory).toHaveBeenCalledWith('/coach_api/coach/learners/1/reviews', expect.anything());
  for (const historicalLabel of ['MCM 1', 'MCM 2', 'MCM 6']) {
    expect(within(timeline).getByText(historicalLabel).closest('li')).toHaveAttribute('data-readonly', 'true');
  }
  expect(within(timeline).queryByText('MCM 9')).not.toBeInTheDocument();
  expect(bookMigratedReview).not.toHaveBeenCalled();
  expect(within(timeline).getByRole('button', { name: /MCM 8/ })).toBeEnabled();
  fireEvent.click(within(timeline).getByRole('button', { name: /MCM 5.*In Progress.*Current review/ }));
  fireEvent.click(within(picker).getByRole('button', { name: 'Reschedule' }));
  const currentBooking = await screen.findByRole('dialog', { name: 'Reschedule Monthly Coaching Meeting' });
  fireEvent.change(await within(currentBooking).findByLabelText('Date'), { target: { value: rescheduledCurrentDate } });
  const currentTime = within(currentBooking).getByLabelText('Time');
  await waitFor(() => expect(within(currentTime).getByRole('option', { name: '09:00' })).toBeInTheDocument());
  fireEvent.change(currentTime, { target: { value: '09:00' } });
  fireEvent.click(within(currentBooking).getByRole('button', { name: 'Save new time' }));
  await waitFor(() => expect(currentBooking).not.toBeInTheDocument());
  expect(rescheduleMigratedReview).toHaveBeenCalledExactlyOnceWith(currentKey,
    expect.objectContaining({ scheduledDate: rescheduledCurrentDate }), currentForm.booking);
  expect(saveNextMcmSelection).not.toHaveBeenCalled();

  fireEvent.click(await screen.findByRole('button', { name: 'Book next Monthly Coaching Meeting' }));
  const nextPicker = screen.getByRole('dialog', { name: 'Choose the next Monthly Coaching Meeting' });
  const earlier = within(nextPicker).getByRole('button', { name: /MCM 4/ });
  fireEvent.click(earlier);
  expect(earlier).toHaveAttribute('aria-pressed', 'true');
  expect(within(nextPicker).getByRole('button', { name: /MCM 7.*Recommended/ })).toHaveAttribute('aria-pressed', 'false');
  expect(screen.queryByRole('dialog', { name: 'Schedule Monthly Coaching Meeting' })).not.toBeInTheDocument();
  fireEvent.click(within(nextPicker).getByRole('button', { name: 'Book meeting' }));

  const booking = await screen.findByRole('dialog', { name: 'Schedule Monthly Coaching Meeting' });
  fireEvent.change(await within(booking).findByLabelText('Date'), { target: { value: date } });
  const time = within(booking).getByLabelText('Time');
  await waitFor(() => expect(within(time).getByRole('option', { name: '09:00' })).toBeInTheDocument());
  fireEvent.change(time, { target: { value: '09:00' } });
  fireEvent.click(within(booking).getByRole('button', { name: 'Confirm booking' }));
  await waitFor(() => expect(saveNextMcmSelection).toHaveBeenCalledWith(currentKey, earlierKey, null));
  expect(bookMigratedReview).toHaveBeenCalledExactlyOnceWith(earlierKey, expect.objectContaining({ scheduledDate: date }));
  expect(await screen.findByText(/Next MCM booked for/)).toHaveTextContent('28 Jan 2099 at 09:00');
  view.unmount();
  open();
  expect(await screen.findByText(/Next MCM booked for/)).toHaveTextContent('28 Jan 2099 at 09:00');
  fireEvent.click(screen.getByRole('button', { name: 'Reschedule next Monthly Coaching Meeting' }));
  const reopened = screen.getByRole('dialog', { name: 'Choose the next Monthly Coaching Meeting' });
  expect(within(reopened).getByRole('button', { name: /MCM 4.*Scheduled.*Selected for this review/ }))
    .toHaveAttribute('aria-pressed', 'true');
  expect(within(reopened).getByRole('button', { name: /MCM 7.*Recommended/ })).toBeEnabled();
  expect(within(reopened).getByRole('button', { name: 'Reschedule' })).toBeEnabled();
});

it('cancels an imported meeting without changing the review status', async () => {
  const imported: ReviewInstanceFormDefinition = {
    ...definition, source: 'aptem', migratedForm: true, canCancelMeeting: true,
    instance: { ...definition.instance, id: 'imported-review:synthetic', status: 'in-progress' },
    template: { ...definition.template, reviewTypeCode: 'aptem_progress_review' },
    booking: { booked: true, conflict: false, canBook: false, canReschedule: true,
      eventKey: 'imported-review:synthetic', scheduledDate: '2027-01-15', scheduledTime: '11:00',
      durationMinutes: 60, meetingLink: 'https://example.invalid/join', syncState: 'synced' },
  };
  const cancelled: ReviewInstanceFormDefinition = {
    ...imported, canCancelMeeting: false,
    booking: { ...imported.booking!, booked: false, canBook: true, canReschedule: false,
      scheduledDate: null, scheduledTime: null, meetingLink: null, syncState: 'cancelled' },
  };
  vi.mocked(fetchReviewInstanceForm).mockResolvedValueOnce(imported).mockResolvedValueOnce(cancelled);
  vi.mocked(cancelMigratedReviewMeeting).mockResolvedValue(undefined);
  const confirmation = vi.spyOn(Swal, 'fire').mockResolvedValue({ isConfirmed: true } as never);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}><MemoryRouter><ReviewInstanceModal
    instanceId="imported-review:synthetic" onClose={vi.fn()} presentation="page" />
  </MemoryRouter></QueryClientProvider>);

  const button = await screen.findByRole('button', { name: 'Cancel Meeting' });
  fireEvent.click(button);
  await waitFor(() => expect(cancelMigratedReviewMeeting).toHaveBeenCalledWith('imported-review:synthetic'));
  await waitFor(() => expect(screen.queryByRole('button', { name: 'Cancel Meeting' })).not.toBeInTheDocument());
  expect(screen.getByText('Meeting cancelled in LMS and Outlook/Teams.')).toBeVisible();
  expect(screen.queryByText('Meeting booked in LMS')).not.toBeInTheDocument();
  confirmation.mockRestore();
});

it('shows the imported meeting cancellation disabled in admin view-as', async () => {
  coachViewAs.enabled = true;
  vi.mocked(fetchReviewInstanceForm).mockResolvedValue({
    ...definition, source: 'aptem', migratedForm: true, canCancelMeeting: true,
    instance: { ...definition.instance, id: 'imported-review:synthetic' },
    template: { ...definition.template, reviewTypeCode: 'aptem_progress_review' },
    booking: { booked: true, conflict: false, canBook: false, canReschedule: false,
      eventKey: 'imported-review:synthetic', scheduledDate: '2027-01-15', scheduledTime: '11:00',
      durationMinutes: 60, meetingLink: 'https://example.invalid/join', syncState: 'synced' },
  });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}><MemoryRouter><ReviewInstanceModal
    instanceId="imported-review:synthetic" onClose={vi.fn()} presentation="page" />
  </MemoryRouter></QueryClientProvider>);

  const button = await screen.findByRole('button', { name: 'Cancel Meeting' });
  expect(button).toBeDisabled();
  fireEvent.click(button);
  expect(cancelMigratedReviewMeeting).not.toHaveBeenCalled();
});

it('shows completed cancellation when the follow-up refresh fails', async () => {
  const imported: ReviewInstanceFormDefinition = {
    ...definition, source: 'aptem', migratedForm: true, canCancelMeeting: true,
    instance: { ...definition.instance, id: 'imported-review:synthetic' },
    template: { ...definition.template, reviewTypeCode: 'aptem_progress_review' },
    booking: { booked: true, conflict: false, canBook: false, canReschedule: true,
      eventKey: 'imported-review:synthetic', scheduledDate: '2027-01-15', scheduledTime: '11:00',
      durationMinutes: 60, meetingLink: 'https://example.invalid/join', syncState: 'synced' },
  };
  vi.mocked(fetchReviewInstanceForm).mockResolvedValueOnce(imported)
    .mockRejectedValueOnce(new Error('Refresh unavailable'));
  vi.mocked(cancelMigratedReviewMeeting).mockResolvedValue(undefined);
  vi.spyOn(Swal, 'fire').mockResolvedValue({ isConfirmed: true } as never);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}><MemoryRouter><ReviewInstanceModal
    instanceId="imported-review:synthetic" onClose={vi.fn()} presentation="page" />
  </MemoryRouter></QueryClientProvider>);

  fireEvent.click(await screen.findByRole('button', { name: 'Cancel Meeting' }));
  expect(await screen.findByText('Meeting cancelled. Reload the review to refresh its booking details.')).toBeVisible();
  expect(screen.queryByRole('button', { name: 'Cancel Meeting' })).not.toBeInTheDocument();
  expect(screen.queryByText('Meeting booked in LMS')).not.toBeInTheDocument();
});

it('offers booking and a required reason on an unbooked MCM without Yes/No controls', async () => {
  const bookingSection: ReviewInstanceFormDefinition['sections'][number] = {
    id: 'confirm-next', title: 'Confirm Next Meeting & Close (5 minutes)', estimatedMinutes: 5,
    displayOrder: 1, enabled: true, fields: [{ id: 'confirmation', title: NEXT_MEETING_QUESTION,
      fieldType: 'boolean_case_block', required: true, displayOrder: 1, configuration: {},
      yesFields: [], noFields: [{ id: 'reason', title: 'Why?', fieldType: 'text_multiline',
        required: true, displayOrder: 1, configuration: {} }] }],
  };
  vi.mocked(fetchReviewInstanceForm).mockResolvedValue({ ...definition, mcmPlanning: undefined, sections: [bookingSection] });
  vi.mocked(completeReviewInstance).mockResolvedValue({ ...definition, mcmPlanning: undefined, sections: [bookingSection] });
  const current: CoachCalendarEvent = { id: 'mcm-current', title: 'Current MCM', type: 'coaching',
    source: 'mcr', status: 'in-progress', learnerId: '1', reviewTemplateId: 'mcm-template',
    reviewInstanceId: 'mcm-2', occurrenceNumber: 2 };
  vi.mocked(fetchCoachCalendarEvents).mockResolvedValue({ events: [current] });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}><MemoryRouter><ReviewInstanceModal
    instanceId="mcm-2" onClose={vi.fn()} presentation="page" /></MemoryRouter></QueryClientProvider>);

  const book = await screen.findByRole('button', { name: 'Book next Monthly Coaching Meeting' });
  expect(screen.queryByRole('button', { name: 'yes' })).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'no' })).not.toBeInTheDocument();
  const reason = await screen.findByText(NEXT_MCM_DELAY_REASON);
  expect(book.compareDocumentPosition(reason) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(screen.queryByText('Why?')).not.toBeInTheDocument();
  fireEvent.change(screen.getByRole('textbox'), { target: { value: 'The learner is unavailable for a booking today.' } });
  fireEvent.click(screen.getByRole('button', { name: 'Complete review' }));
  await waitFor(() => expect(completeReviewInstance).toHaveBeenCalledWith('mcm-2', {
    confirmation: 'no', reason: 'The learner is unavailable for a booking today.',
  }));
});

it('shows a booked Progress Review and opens its existing reschedule dialog', async () => {
  const bookingSection: ReviewInstanceFormDefinition['sections'][number] = {
    id: 'confirm-next', title: 'Confirm Next Meeting & Close (5 minutes)', estimatedMinutes: 5,
    displayOrder: 1, enabled: true, fields: [{ id: 'confirmation', title: NEXT_MEETING_QUESTION,
      fieldType: 'boolean_case_block', required: true, displayOrder: 1, configuration: {},
      noFields: [{ id: 'reason', title: 'Why?', fieldType: 'text_multiline', required: true,
        displayOrder: 1, configuration: {} }] }],
  };
  const progressDefinition: ReviewInstanceFormDefinition = {
    ...definition, mcmPlanning: undefined, sections: [bookingSection],
    instance: { ...definition.instance, id: 'pr-2', reviewTemplateId: 'pr-template' },
    template: { ...definition.template, id: 'pr-template', name: 'Progress Review', reviewTypeCode: 'progress_review' },
  };
  vi.mocked(fetchReviewInstanceForm).mockResolvedValue(progressDefinition);
  const current: CoachCalendarEvent = { id: 'pr-current', title: 'Current PR', type: 'coaching',
    source: 'mcr', status: 'in-progress', learnerId: '1', reviewTemplateId: 'pr-template',
    reviewInstanceId: 'pr-2', reviewTypeCode: 'progress_review', occurrenceNumber: 2 };
  const next: CoachCalendarEvent = { ...current, id: 'pr-next', title: 'Next PR',
    reviewInstanceId: 'pr-3', occurrenceNumber: 3, status: 'scheduled',
    scheduledDate: '2026-07-20', scheduledTime: '09:30' };
  vi.mocked(fetchCoachCalendarEvents).mockResolvedValue({ events: [current, next] });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}><MemoryRouter><ReviewInstanceModal
    instanceId="pr-2" onClose={vi.fn()} presentation="page" /></MemoryRouter></QueryClientProvider>);

  expect(await screen.findByText(/Next Progress Review booked for/)).toHaveTextContent('20 Jul 2026 at 09:30');
  expect(screen.queryByRole('button', { name: 'yes' })).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'no' })).not.toBeInTheDocument();
  await waitFor(() => expect(screen.queryByText(NEXT_REVIEW_DELAY_REASON)).not.toBeInTheDocument());
  HTMLDialogElement.prototype.showModal = function () { this.setAttribute('open', ''); };
  HTMLDialogElement.prototype.close = function () { this.removeAttribute('open'); };
  fireEvent.click(screen.getByRole('button', { name: 'Reschedule next Progress Review' }));
  expect(await screen.findByRole('dialog', { name: 'Reschedule next Progress Review' })).toBeVisible();
});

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
  fireEvent.click(screen.getByRole('button', { name: 'Complete review' }));
  expect(await screen.findByRole('textbox', { name: /Target \/ action \*/ })).toHaveFocus();
  expect(screen.getByRole('button', { name: /Edit target 2/ })).toHaveAttribute('aria-expanded', 'true');
  expect(submitMigratedReview).not.toHaveBeenCalled();

  fireEvent.change(screen.getByRole('textbox', { name: /Target \/ action \*/ }), { target: { value: 'Finish module two' } });
  fireEvent.click(screen.getByRole('button', { name: 'Complete review' }));
  expect(await screen.findByRole('textbox', { name: /Expected evidence \*/ })).toHaveFocus();
  expect(submitMigratedReview).not.toHaveBeenCalled();

  fireEvent.change(screen.getByRole('textbox', { name: /Expected evidence \*/ }), { target: { value: 'Portfolio item two' } });
  fireEvent.click(screen.getByRole('button', { name: 'Complete review' }));
  expect(screen.getByRole('combobox', { name: 'Month' })).toHaveFocus();
  expect(submitMigratedReview).not.toHaveBeenCalled();

  fireEvent.change(screen.getByRole('combobox', { name: 'Month' }), { target: { value: '03' } });
  fireEvent.click(screen.getByRole('button', { name: 'Complete review' }));
  expect(screen.getByRole('combobox', { name: 'Year' })).toHaveFocus();
  expect(submitMigratedReview).not.toHaveBeenCalled();
  fireEvent.change(screen.getByRole('combobox', { name: 'Year' }), { target: { value: '2027' } });
  expect(screen.queryByRole('button', { name: /Agreed targets incomplete/ })).not.toBeInTheDocument();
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

it('saves a target month and prior outcomes on the native MCM', async () => {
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
  fireEvent.change(screen.getByRole('combobox', { name: 'Month' }), { target: { value: '07' } });
  fireEvent.change(screen.getByRole('combobox', { name: 'Year' }), { target: { value: '2026' } });
  fireEvent.click(screen.getByRole('button', { name: 'Save draft' }));

  await waitFor(() => expect(saveReviewInstanceAnswers).toHaveBeenCalledOnce());
  const [instanceId, answers] = vi.mocked(saveReviewInstanceAnswers).mock.calls[0];
  expect(instanceId).toBe('mcm-2');
  expect(answers[MCM_TARGETS_KEY]).toEqual([expect.objectContaining({
    focus: 'Finish module two', evidence: 'Portfolio item two', dueAt: '', dueMonth: '2026-07',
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
  fireEvent.change(screen.getByRole('combobox', { name: 'Month' }), { target: { value: '07' } });
  fireEvent.change(screen.getByRole('combobox', { name: 'Year' }), { target: { value: '2026' } });
  fireEvent.click(screen.getByRole('button', { name: 'Save draft' }));

  await waitFor(() => expect(saveReviewInstanceAnswers).toHaveBeenCalledOnce());
  const [, answers, options] = vi.mocked(saveReviewInstanceAnswers).mock.calls[0];
  expect(answers).not.toHaveProperty(MCM_TARGETS_KEY);
  expect(answers['agreed-actions']).toContain('Finish module two');
  expect(options?.reviewPlanning?.targets).toEqual([expect.objectContaining({ dueAt: '', dueMonth: '2026-07' })]);
  expect(options?.reviewPlanning?.previousOutcomes).toEqual({
    previousInstanceId: 'imported-review:pr-1', statuses: { 'prior-goal': 'achieved' },
  });
});

function render(ui: Parameters<typeof testingRender>[0]) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return testingRender(ui, { wrapper: ({ children }) => <QueryClientProvider client={client}>{children}</QueryClientProvider> });
}
it('saves imported Aptem MCM targets as months too', async () => {
  const imported: ReviewInstanceFormDefinition = {
    ...definition, source: 'aptem', migratedForm: true, answerVersion: 'version-1',
    instance: { ...definition.instance, id: 'imported-review:mcm-2', occurrenceNumber: null },
    template: { ...definition.template, reviewTypeCode: 'aptem_mcm', reviewFamily: 'MCM' },
    mcmPlanning: undefined,
    reviewPlanning: { targets: [], legacyTargets: [], previousInstanceId: null,
      previousTargets: [], previousOutcomes: {} },
  };
  vi.mocked(fetchReviewInstanceForm).mockResolvedValue(imported);
  vi.mocked(fetchPreviousReviewSession).mockResolvedValue({
    available: false, instance: null, review: null, summaryText: '', transcriptText: '',
    transcriptAvailable: false, transcriptTruncated: false, planningTargets: [],
  });
  vi.mocked(saveReviewInstanceAnswers).mockResolvedValue(imported);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}><MemoryRouter><ReviewInstanceModal
    instanceId="imported-review:mcm-2" onClose={vi.fn()} presentation="page" /></MemoryRouter></QueryClientProvider>);

  fireEvent.click(await screen.findByRole('button', { name: 'Add target' }));
  fireEvent.change(screen.getByRole('textbox', { name: /Target \/ action \*/ }), { target: { value: 'Finish module two' } });
  fireEvent.change(screen.getByRole('textbox', { name: /Expected evidence \*/ }), { target: { value: 'Portfolio item two' } });
  fireEvent.change(screen.getByRole('combobox', { name: 'Month' }), { target: { value: '12' } });
  fireEvent.change(screen.getByRole('combobox', { name: 'Year' }), { target: { value: '2026' } });
  expect(screen.queryByLabelText(/Deadline date and time/)).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Save draft' }));

  await waitFor(() => expect(saveReviewInstanceAnswers).toHaveBeenCalledOnce());
  const [, answers, options] = vi.mocked(saveReviewInstanceAnswers).mock.calls[0];
  expect(answers).not.toHaveProperty(MCM_TARGETS_KEY);
  expect(answers['evidence-field']).toContain('December 2026');
  expect(options?.reviewPlanning?.targets).toEqual([expect.objectContaining({
    focus: 'Finish module two', evidence: 'Portfolio item two', dueAt: '', dueMonth: '2026-12',
  })]);
});
