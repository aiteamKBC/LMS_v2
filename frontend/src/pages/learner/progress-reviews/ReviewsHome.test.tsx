import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { LearnerCalendarEvent, LearnerReviewDefinition } from '@/api/learnerCalendar';
import type { MeetingAttendance } from '@/api/meetingAttendance';
import ReviewsHome, { type ReviewsHomeProps } from './ReviewsHome';

const today = '2026-09-14';
const learner = { kind: 'apprenticeship', id: '12' };
const session = (id: string, overrides: Partial<LearnerCalendarEvent> = {}): LearnerCalendarEvent => ({
  id, eventKey: id, title: `Progress Review ${id}`, source: 'progress-review', type: 'review', sequence: 1,
  status: 'scheduled', date: today, targetDate: today, scheduledDate: today, scheduledTime: '10:00',
  durationMinutes: 60, coachName: 'Coach', coachEmail: '', meetingLink: 'https://teams.microsoft.com/meet/123',
  meetingProvider: 'Microsoft Teams', notes: '', ...overrides,
});
const attendance = (id: string, overrides: Partial<MeetingAttendance> = {}): MeetingAttendance => ({
  id, title: 'Progress Review', date: today, startTime: '10:00', durationMinutes: 60, status: 'scheduled',
  meetingLink: 'https://teams.microsoft.com/meet/123', meetingProvider: 'Microsoft Teams',
  canAttend: true, attendanceConfirmed: false, creditedMinutes: null, canReportAbsence: false,
  absenceReported: false, absenceSessionId: 'absence:12:1', missed: false, ...overrides,
});
const signatureDefinition = (): LearnerReviewDefinition => ({
  manualOverride: null,
  instance: { id: 'instance-1', reviewTemplateId: 'template-1', learnerId: 12, programmeId: 'programme-1',
    occurrenceNumber: 1, targetDate: today, status: 'awaiting-signature', startedAt: null, completedAt: today },
  template: { id: 'template-1', name: 'Progress Review',
    signatures: { participant: true, advisor: true, employer: false, referrer: false },
    visibleTo: { participant: true, advisor: true, employer: false, referrer: false },
    recurrence: { interval: 3, unit: 'month' }, notifications: {}, allowEditingPriorDays: 0 },
  sections: [], signatures: {
    participant: { required: true, signed: false }, advisor: { required: true, signed: true },
    employer: { required: false, signed: false }, referrer: { required: false, signed: false },
  },
});

function LocationProbe() {
  const location = useLocation();
  return <output data-testid="location">{location.pathname}{location.search}</output>;
}
function mount(overrides: Partial<ReviewsHomeProps> = {}, search = '?kind=apprenticeship&learner=12') {
  const props: ReviewsHomeProps = {
    sessions: [], attendance: [], learner, today, timeZone: 'Europe/London', loading: false, error: '', busy: false,
    canAct: true, titleOf: row => row.title, onSchedule: vi.fn(), onAttend: vi.fn(), onReport: vi.fn(), ...overrides,
  };
  render(<MemoryRouter initialEntries={[`/learner/progress-reviews${search}`]}><ReviewsHome {...props}/><LocationProbe/></MemoryRouter>);
  return props;
}

afterEach(cleanup);

it.each(['curriculum', 'aptem'] as const)('shows a missed %s review in the timeline without changing its form status', reviewSource => {
  const row = session('missed', { status: 'in-progress', reviewSource, scheduledDate: '2026-09-13', reviewAttendance: 'missed' });
  mount({ sessions: [row], attendance: [attendance(row.id, { date: '2026-09-13', missed: true })] });
  const timeline = within(screen.getByRole('region', { name: /programme timeline/ }));
  const marker = timeline.getByRole('button', { name: /Missed/ });
  expect(marker.closest('[data-status]')).toHaveAttribute('data-status', 'missed');
  fireEvent.click(marker);
  expect(screen.getAllByText('Meeting missed').length).toBeGreaterThan(0);
  expect(row.status).toBe('in-progress');
});

it.each(['participant', 'employer'] as const)('keeps completed APTEM records selectable without a fabricated next action for %s', viewerRole => {
  mount({ viewerRole, sessions: [session('history', { reviewSource: 'aptem', status: 'completed', effectiveLmsStatus: 'completed', learnerSigned: true })] });
  expect(screen.getByRole('heading', { name: 'No current review' })).toBeVisible();
  expect(screen.queryByText('Your next step')).not.toBeInTheDocument();
  const marker = screen.getByRole('button', { name: /Progress Review history,/ });
  expect(marker).toHaveAttribute('aria-pressed', 'false');
  fireEvent.click(marker);
  expect(within(screen.getByRole('article', { name: 'Selected review' })).getByRole('heading', { name: 'Progress Review history' })).toBeVisible();
  expect(screen.queryByText('Your next step')).not.toBeInTheDocument();
});

it('opts only APTEM markers into circular selection and retains keyboard activation', async () => {
  const user = userEvent.setup();
  const props = mount({ viewerRole: 'employer', sessions: [session('native'), session('imported', {
    reviewSource: 'aptem', status: 'not-scheduled', effectiveLmsStatus: 'not-scheduled', scheduledDate: null,
  })] });
  const native = screen.getByRole('button', { name: /Progress Review native,/ });
  const imported = screen.getByRole('button', { name: /Progress Review imported,/ });
  expect(native.closest('li')).not.toHaveAttribute('data-selection', 'marker');
  expect(imported.closest('li')).toHaveAttribute('data-selection', 'marker');
  native.focus();
  await user.tab();
  expect(imported).toHaveFocus();
  await user.keyboard('{Enter}');
  expect(imported).toHaveAttribute('aria-pressed', 'true');
  expect(screen.getByRole('article', { name: 'Selected review' })).toHaveTextContent('Progress Review imported');
  await user.tab({ shift: true });
  expect(native).toHaveFocus();
  await user.keyboard(' ');
  expect(native).toHaveAttribute('aria-pressed', 'true');
  expect(props.onSchedule).not.toHaveBeenCalled();
  expect(props.onAttend).not.toHaveBeenCalled();
});

it.each(['card', 'list', 'timeline', 'preview', 'employer'])('offers Book beside View review for an unbooked Aptem PR in the %s view', view => {
  const imported = session('imported-review:A-2', { status: 'not-scheduled', scheduledDate: null, scheduledTime: null,
    date: '2027-03-11', targetDate: '2027-03-11', reviewSource: 'aptem', reviewId: '2', importedReview: {
      id: '2', aptemReviewId: 'A-2', name: 'Progress Review 2', type: 'Progress Review', reviewerName: 'Coach',
      plannedDate: '2027-03-11', plannedTime: null, completedDate: null, status: 'Not Scheduled',
      extractionStatus: 'complete', detailsAvailable: false, sections: [],
    } });
  const props = mount({ sessions: view === 'timeline' ? [session('booked'), imported] : [imported],
    titleOf: row => row.importedReview?.name || row.title, canAct: view !== 'preview',
    viewerRole: view === 'employer' ? 'employer' : 'participant' }, view === 'list' ? '?view=all' : '');
  if (view === 'timeline') fireEvent.click(screen.getByRole('button', { name: /Progress Review 2,/ }));
  if (view === 'employer') {
    expect(screen.queryByRole('button', { name: 'Book a time' })).not.toBeInTheDocument();
    return;
  }
  expect(screen.queryByText('Archived review')).not.toBeInTheDocument();
  const book = screen.getByRole('button', { name: 'Book a time' });
  const read = screen.getByRole('link', { name: 'View review' });
  expect(read).toHaveAttribute('href', expect.stringContaining('/imported-review%3AA-2?'));
  expect(book.parentElement).toContainElement(read);
  if (view === 'preview') expect(book).toBeDisabled();
  fireEvent.click(book);
  if (view === 'preview') expect(props.onSchedule).not.toHaveBeenCalled();
  else expect(props.onSchedule).toHaveBeenCalledExactlyOnceWith(imported);
});

it.each([
  { loading: true, error: '', message: 'Loading your reviews…' },
  { loading: false, error: 'Request failed', message: 'Your reviews could not be loaded' },
])('does not claim there are zero reviews before a successful read: $message', state => {
  mount(state);
  if (state.loading) expect(screen.getByRole('status', { name: state.message })).toBeVisible();
  else expect(screen.getByText(state.message)).toBeVisible();
  expect(screen.getByRole('link', { name: 'View all reviews' })).toBeVisible();
  expect(screen.queryByRole('link', { name: 'View all reviews (0)' })).not.toBeInTheDocument();
  expect(screen.queryByText('No current review')).not.toBeInTheDocument();
});

it('shows a real zero count after an empty successful read', () => {
  mount();
  expect(screen.getByRole('link', { name: 'View all reviews (0)' })).toBeVisible();
  expect(screen.getByText('No current review')).toBeVisible();
});

describe('review learner navigation and safe actions', () => {
  it.each(['today', 'future'])('shows a booked Aptem PSP in upcoming reviews with its %s meeting link', timing => {
    const date = timing === 'today' ? today : '2026-09-20';
    const psp = session('imported-review:A-11', {
      title: 'Personal Support Plan', scheduledDate: date, reviewSource: 'aptem', reviewId: '11',
      calendarEventKey: 'booking:11', importedReview: {
        id: '11', aptemReviewId: 'A-11', name: 'Personal Support Plan', type: 'Personal Support Plan',
        reviewerName: 'Coach', plannedDate: date, plannedTime: null, completedDate: null,
        status: 'Not Scheduled', extractionStatus: 'complete', detailsAvailable: false, sections: [],
      },
    });
    const props = mount({ sessions: [psp], basePath: '/learner/reviews' }, '?view=all');
    expect(screen.getByRole('button', { name: 'Upcoming (1)' })).toBeVisible();
    expect(screen.getByRole('button', { name: 'Past (0)' })).toBeVisible();
    expect(screen.queryByText('Archived review')).not.toBeInTheDocument();
    fireEvent.click(screen.getByText('More options'));
    expect(screen.getByRole('link', { name: timing === 'today' ? 'Join meeting' : 'Open meeting link' }))
      .toHaveAttribute('href', psp.meetingLink);
    const calendar = new URL(screen.getByRole('link', { name: 'View in calendar' }).getAttribute('href')!, 'http://localhost');
    expect(Object.fromEntries(calendar.searchParams)).toEqual({ kind: 'apprenticeship', learner: '12', event: 'booking:11', date });
    expect(screen.queryByRole('button', { name: /Book a time|Reschedule meeting/ })).not.toBeInTheDocument();
    expect(props.onSchedule).not.toHaveBeenCalled();
    expect(props.onAttend).not.toHaveBeenCalled();
  });

  it('selects a future programme review in the summary card without opening its detail page', () => {
    const props = mount({ sessions: [
      session('attended', { date: '2026-09-01', targetDate: '2026-09-01', scheduledDate: '2026-09-01', meetingOutcome: 'completed' }),
      session('next', { date: '2026-09-15', targetDate: '2026-09-15', scheduledDate: '2026-09-15' }),
      session('future', { date: '2027-01-01', targetDate: '2027-01-01', scheduledDate: null, status: 'not-scheduled' }),
    ] });
    const timeline = within(screen.getByRole('region', { name: 'Progress review programme timeline' }));
    expect(timeline.getAllByRole('button')).toHaveLength(3);
    expect(timeline.getByRole('button', { name: /Progress Review attended, 1 Sept 2026, Attended/ }).closest('[data-status]')).toHaveAttribute('data-status', 'attended');
    const next = timeline.getByRole('button', { name: /Progress Review next, 15 Sept 2026, Scheduled/ });
    expect(next).toHaveAttribute('aria-pressed', 'true');
    const future = timeline.getByRole('button', { name: /Progress Review future, 1 Jan 2027, Planned/ });
    expect(screen.queryByRole('heading', { name: 'Progress Review future' })).not.toBeInTheDocument();
    fireEvent.click(future);
    expect(future).toHaveAttribute('aria-pressed', 'true');
    expect(next).toHaveAttribute('aria-pressed', 'false');
    const selected = within(screen.getByRole('article', { name: 'Selected review' }));
    expect(selected.getByRole('heading', { name: 'Progress Review future' })).toBeInTheDocument();
    fireEvent.click(selected.getByRole('button', { name: 'Book a time' }));
    expect(props.onSchedule).toHaveBeenCalledExactlyOnceWith(props.sessions[2]);
    expect(screen.getByTestId('location')).toHaveTextContent('/learner/progress-reviews?kind=apprenticeship&learner=12');
  });

  it('shows a closed, fully signed progress review as attended in the timeline without recording attendance', () => {
    const definition = signatureDefinition();
    definition.instance!.status = 'completed';
    definition.signatures.participant.signed = true;
    const closed = session('closed:4', { reviewTemplateId: 'template-1' });
    const props = mount({ sessions: [closed], definitions: { [closed.eventKey]: definition } });
    const timeline = within(screen.getByRole('region', { name: 'Progress review programme timeline' }));
    const review = timeline.getByRole('button', { name: /Progress Review closed:4, 14 Sept 2026, Attended/ });
    expect(review.closest('[data-status]')).toHaveAttribute('data-status', 'attended');
    expect(props.onAttend).not.toHaveBeenCalled();
  });

  it('shows a completed progress review status in green before signature details load', () => {
    const closed = session('closed:4', { status: 'completed' });
    mount({ sessions: [closed] });
    const timeline = within(screen.getByRole('region', { name: 'Progress review programme timeline' }));
    expect(timeline.getByRole('button', { name: /Progress Review closed:4, 14 Sept 2026, Attended/ }).closest('[data-status]')).toHaveAttribute('data-status', 'attended');
  });

  it('lets a completed progress review status override a stale missed flag', () => {
    const definition = signatureDefinition();
    definition.instance!.status = 'completed';
    definition.signatures.participant.signed = true;
    const closed = session('closed:4', { reviewTemplateId: 'template-1' });
    mount({ sessions: [closed], definitions: { [closed.eventKey]: definition }, attendance: [attendance(closed.id, { missed: true })] });
    const timeline = within(screen.getByRole('region', { name: 'Progress review programme timeline' }));
    expect(timeline.getByRole('button', { name: /Progress Review closed:4, 14 Sept 2026, Attended/ }).closest('[data-status]')).toHaveAttribute('data-status', 'attended');
  });

  it('opens the overview card when selecting a review from the full list view', () => {
    mount({ sessions: [session('next', { scheduledDate: '2026-09-15' }), session('later', { date: '2026-11-01', targetDate: '2026-11-01', scheduledDate: null, status: 'not-scheduled' })] }, '?kind=apprenticeship&learner=12&view=all');
    fireEvent.click(within(screen.getByRole('region', { name: 'Progress review programme timeline' })).getByRole('button', { name: /Progress Review later, 1 Nov 2026, Planned/ }));
    expect(within(screen.getByRole('article', { name: 'Selected review' })).getByRole('heading', { name: 'Progress Review later' })).toBeInTheDocument();
    expect(screen.getByTestId('location')).toHaveTextContent('/learner/progress-reviews?kind=apprenticeship&learner=12');
    fireEvent.click(screen.getByRole('link', { name: 'View all reviews (2)' }));
    fireEvent.click(screen.getByRole('link', { name: 'Back to current review' }));
    expect(within(screen.getByRole('article', { name: 'Current review' })).getByRole('heading', { name: 'Progress Review next' })).toBeInTheDocument();
  });
  it('keeps the next booked review and older required signature visible without listing every future review', () => {
    const sign = session('sign:1', { status: 'awaiting-signature', scheduledDate: '2026-09-01', reviewTemplateId: 'template-1' });
    mount({ sessions: [sign, session('next:2', { scheduledDate: '2026-09-15' }), session('far-future', { scheduledDate: '2027-01-01' })],
      definitions: { 'sign:1': signatureDefinition() } });
    const current = within(screen.getByRole('article', { name: 'Current review' }));
    expect(current.getByRole('heading', { name: 'Progress Review next:2' })).toBeInTheDocument();
    const attention = within(screen.getByRole('region', { name: 'Reviews needing attention' }));
    expect(attention.getByRole('heading', { name: 'Progress Review sign:1' })).toBeInTheDocument();
    expect(attention.getByRole('link', { name: 'Read & sign' })).toHaveAttribute('href', '/learner/progress-reviews/sign%3A1?kind=apprenticeship&learner=12');
    expect(screen.queryByText('Progress Review far-future')).not.toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'View all reviews (3)' })).toBeInTheDocument();
  });

  it('passes the exact original calendar event to the existing booking callback', () => {
    const planned = session('review:12:3', { eventKey: 'programme:8:review:3', status: 'not-scheduled', scheduledDate: null, scheduledTime: null });
    const original = structuredClone(planned);
    Object.freeze(planned);
    const props = mount({ sessions: [planned] });
    fireEvent.click(screen.getByRole('button', { name: 'Book a time' }));
    expect(props.onSchedule).toHaveBeenCalledExactlyOnceWith(planned);
    expect(vi.mocked(props.onSchedule).mock.calls[0][0]).toBe(planned);
    expect(planned).toEqual(original);
    expect(props.onAttend).not.toHaveBeenCalled();
  });

  it('keeps future joining in More options and does not mark attendance when a meeting link is opened', () => {
    const props = mount({ sessions: [session('future', { scheduledDate: '2026-09-15' })], canAct: false });
    expect(screen.queryByRole('link', { name: 'Join meeting' })).not.toBeInTheDocument();
    fireEvent.click(screen.getByText('More options'));
    const link = screen.getByRole('link', { name: 'Open meeting link' });
    expect(link).toHaveAttribute('href', 'https://teams.microsoft.com/meet/123');
    expect(link).toHaveAttribute('target', '_blank');
    expect(link).toHaveAttribute('rel', 'noopener noreferrer');
    fireEvent.click(link);
    expect(props.onAttend).not.toHaveBeenCalled();
    expect(props.onReport).not.toHaveBeenCalled();
    expect(props.onSchedule).not.toHaveBeenCalled();
  });

  it('records attendance only on explicit Attend and uses the attendance record durable id', () => {
    const calendar = session('calendar:22', { eventKey: 'event:22' });
    const matched = attendance('imported-review:8', { calendarEventKey: 'event:22' });
    const props = mount({ sessions: [calendar], attendance: [matched] });
    fireEvent.click(screen.getByRole('link', { name: 'Join meeting' }));
    expect(props.onAttend).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Attend' }));
    expect(props.onAttend).toHaveBeenCalledExactlyOnceWith('imported-review:8');
    expect(props.onReport).not.toHaveBeenCalled();
    expect(props.onSchedule).not.toHaveBeenCalled();
  });

  it('preserves rescheduling and absence actions for a non-current review in the full list', () => {
    const later = session('later', { scheduledDate: '2026-10-01' });
    const matched = attendance('later', { date: '2026-10-01', canAttend: false, canReportAbsence: true });
    const props = mount({ sessions: [session('next'), later], attendance: [matched] }, '?view=all&filter=upcoming');
    const row = within(screen.getByRole('heading', { name: 'Progress Review later' }).closest('li')!);
    expect(row.getByRole('button', { name: 'Reschedule meeting' })).toBeVisible();
    fireEvent.click(row.getByRole('button', { name: 'Reschedule meeting' }));
    expect(vi.mocked(props.onSchedule).mock.calls[0][0]).toBe(later);
    fireEvent.click(row.getByText('More options'));
    fireEvent.click(row.getByRole('button', { name: 'Report Absence' }));
    expect(vi.mocked(props.onReport).mock.calls[0][0]).toBe(matched);
  });

  it.each([{ canAct: false, busy: false }, { canAct: true, busy: true }])('disables booking and attendance writes with action permissions $canAct and busy $busy', flags => {
    const planned = session('planned', { status: 'not-scheduled', scheduledDate: null });
    const props = mount({ sessions: [session('today'), planned], attendance: [attendance('today', { canReportAbsence: true })], ...flags }, '?view=all');
    fireEvent.click(within(screen.getByRole('heading', { name: 'Progress Review today' }).closest('li')!).getByText('More options'));
    const buttons = screen.getAllByRole('button').filter(button => /Book a time|Reschedule meeting|Attend|Saving|Report Absence/.test(button.textContent || ''));
    expect(buttons.length).toBeGreaterThanOrEqual(4);
    buttons.forEach(button => { expect(button).toBeDisabled(); fireEvent.click(button); });
    expect(props.onSchedule).not.toHaveBeenCalled();
    expect(props.onAttend).not.toHaveBeenCalled();
    expect(props.onReport).not.toHaveBeenCalled();
  });

  it('keeps a required signature readable in preview without promising a signing action', () => {
    const sign = session('sign', { status: 'awaiting-signature', reviewTemplateId: 'template-1' });
    mount({ sessions: [sign], definitions: { sign: signatureDefinition() }, canAct: false });
    expect(screen.queryByRole('link', { name: 'Read & sign' })).not.toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'View review' })).toHaveAttribute('href', '/learner/progress-reviews/sign?kind=apprenticeship&learner=12');
  });

  it('navigates current/all views, focuses their headings, and retains resolved learner identity', () => {
    mount({ sessions: [session('next'), session('done', { status: 'completed', learnerSigned: true })] }, '?kind=bootcamp&learner=999');
    fireEvent.click(screen.getByRole('link', { name: 'View all reviews (2)' }));
    expect(screen.getByRole('heading', { level: 1, name: 'All reviews' })).toHaveFocus();
    fireEvent.click(screen.getByRole('button', { name: 'Past (1)' }));
    expect(screen.getByRole('button', { name: 'Past (1)' })).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByRole('heading', { name: 'Progress Review done' })).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'Progress Review next' })).not.toBeInTheDocument();
    const location = new URL(screen.getByTestId('location').textContent!, 'http://localhost');
    expect(Object.fromEntries(location.searchParams)).toEqual({ kind: 'apprenticeship', learner: '12', view: 'all', filter: 'past' });
    fireEvent.click(screen.getByRole('link', { name: 'Back to current review' }));
    expect(screen.getByRole('heading', { level: 1, name: 'My reviews' })).toHaveFocus();
    expect(screen.getByTestId('location')).toHaveTextContent('/learner/progress-reviews?kind=apprenticeship&learner=12');
  });

  it('carries full-list filter and page context into details with the resolved learner', () => {
    const sessions = Array.from({ length: 10 }, (_, index) => session(`review:${index + 1}`, { scheduledDate: `2026-10-${String(index + 1).padStart(2, '0')}` }));
    mount({ sessions }, '?kind=bootcamp&learner=999&view=all&filter=upcoming');
    fireEvent.click(screen.getByRole('button', { name: 'Next' }));
    expect(screen.getByText('Page 2 of 2')).toBeInTheDocument();
    const href = within(within(screen.getByRole('region', { name: 'All reviews' })).getAllByRole('listitem')[0]).getByRole('link', { name: 'View review' }).getAttribute('href')!;
    const url = new URL(href, 'http://localhost');
    expect(url.pathname).toBe('/learner/progress-reviews/review%3A9');
    expect(Object.fromEntries(url.searchParams)).toEqual({ kind: 'apprenticeship', learner: '12', view: 'all', filter: 'upcoming', page: '2' });
  });

  it('keeps the saved-booking sync warning visible beside the review', () => {
    mount({ sessions: [session('pending', { syncWarning: 'Saved locally; invitation is pending.' })] });
    expect(within(screen.getByRole('article', { name: 'Current review' })).getByRole('status')).toHaveTextContent('Saved locally; invitation is pending.');
  });

  it.each(['completed', 'cancelled', 'awaiting-signature'])('does not expose attendance or booking writes for a %s review with stale attendance flags', status => {
    const props = mount({ sessions: [session('closed', { status, learnerSigned: true })],
      attendance: [attendance('closed', { canAttend: true, canReportAbsence: true, missed: true })] }, '?view=all');
    fireEvent.click(screen.getByText('More options'));
    const archive = within(screen.getByRole('region', { name: 'All reviews' }));
    expect(archive.queryByRole('button', { name: /Attend|Report Absence|Reschedule meeting|Book a time/ })).not.toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'View in calendar' })).toBeInTheDocument();
    expect(props.onAttend).not.toHaveBeenCalled();
    expect(props.onSchedule).not.toHaveBeenCalled();
    expect(props.onReport).not.toHaveBeenCalled();
  });

  it('keeps imported history read-only even when an old attendance record offers actions', () => {
    const importedReview: NonNullable<LearnerCalendarEvent['importedReview']> = {
      id: 'archive-1', aptemReviewId: 'A-1', name: 'Imported review', type: 'Progress Review', reviewerName: 'Coach',
      plannedDate: today, plannedTime: '10:00', completedDate: today, status: 'completed',
      extractionStatus: 'complete', detailsAvailable: true, sections: [],
    };
    const props = mount({ sessions: [session('imported', { importedReview })],
      attendance: [attendance('imported', { canAttend: true, canReportAbsence: true, missed: true, calendarEventKey: 'imported' })] }, '?view=all');
    fireEvent.click(screen.getByText('More options'));
    expect(screen.queryByRole('button', { name: /Attend|Report Absence|Reschedule meeting|Book a time/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('link', { name: /Read & sign|Join meeting|Open meeting link/ })).not.toBeInTheDocument();
    expect(props.onAttend).not.toHaveBeenCalled();
  });

  it('shows one absence action when the attendance step and meeting options are both open', () => {
    mount({ sessions: [session('today')], attendance: [attendance('today', { canReportAbsence: true })] });
    fireEvent.click(screen.getByText('More options'));
    expect(screen.getAllByRole('button', { name: 'Report Absence' })).toHaveLength(1);
  });

  it.each(['current', 'all', 'missed', 'preview', 'employer'])('offers the original linked Aptem booking in the %s view only when the learner can act', view => {
    const imported = session('imported-review:11', {
      reviewSource: 'aptem', reviewId: '11', calendarEventKey: 'booking:11', importedReview: {
        id: '11', aptemReviewId: 'A-11', name: 'Imported review', type: 'Progress Review', reviewerName: 'Coach',
        plannedDate: today, plannedTime: '10:00', completedDate: null, status: 'scheduled',
        extractionStatus: 'complete', detailsAvailable: true, sections: [],
      },
    });
    const props = mount({ sessions: [imported], canAct: view !== 'preview',
      viewerRole: view === 'employer' ? 'employer' : 'participant',
      attendance: view === 'missed' ? [attendance('local:11', { calendarEventKey: 'booking:11', missed: true })] : [],
    }, view === 'all' ? '?view=all' : '');
    if (view === 'employer') {
      expect(screen.queryByText('More options')).not.toBeInTheDocument();
      expect(screen.queryByRole('button', { name: 'Reschedule meeting' })).not.toBeInTheDocument();
      expect(props.onSchedule).not.toHaveBeenCalled();
      return;
    }
    const reschedule = screen.getByRole('button', { name: 'Reschedule meeting' });
    expect(reschedule).toBeVisible();
    expect(reschedule.closest('details')).toBeNull();
    fireEvent.click(screen.getByText('More options'));
    expect(screen.getAllByRole('button', { name: 'Reschedule meeting' })).toHaveLength(1);
    expect(screen.getByRole('link', { name: 'View in calendar' })).toHaveAttribute('href', expect.stringContaining('event=booking%3A11'));
    if (view === 'preview') {
      expect(reschedule).toBeDisabled();
      fireEvent.click(reschedule);
      expect(props.onSchedule).not.toHaveBeenCalled();
    } else {
      fireEvent.click(reschedule);
      expect(props.onSchedule).toHaveBeenCalledExactlyOnceWith(imported);
      expect(vi.mocked(props.onSchedule).mock.calls[0][0]).toBe(imported);
    }
    expect(props.onAttend).not.toHaveBeenCalled();
    expect(props.onReport).not.toHaveBeenCalled();
  });
});


it.each(['card', 'list'])('shows an Aptem appointment in the %s while preserving the booking callback', view => {
  const row: LearnerCalendarEvent = { ...session('imported-review:42'), id: 'imported-review:42', eventKey: 'imported-review:42',
    title: 'Progress Review 1', source: 'progress-review', reviewSource: 'aptem', status: 'scheduled',
    targetDate: '2026-12-16', scheduledDate: '2026-12-16', scheduledTime: null,
    importedReview: { id: '42', aptemReviewId: '42', name: 'Progress Review 1', type: 'Progress Review',
      reviewerName: 'Synthetic Coach', plannedDate: '2026-12-08', plannedTime: '12:00', targetDate: '2026-11-25', completedDate: null,
      status: 'scheduled', extractionStatus: 'partial', detailsAvailable: false, sections: [] } };
  const before = structuredClone(row);
  const onSchedule = vi.fn();
  render(<MemoryRouter initialEntries={[`/learner/progress-reviews${view === 'list' ? '?view=all' : ''}`]}>
    <ReviewsHome sessions={[row]} attendance={[]} learner={{ kind: 'apprenticeship', id: '11' }}
      today="2026-12-08" timeZone="Europe/London" loading={false} error="" busy={false} canAct
      titleOf={event => event.title} onSchedule={onSchedule} onAttend={vi.fn()} onReport={vi.fn()} />
  </MemoryRouter>);
  const display = within(view === 'card' ? screen.getByRole('article', { name: 'Current review' })
    : screen.getByRole('link', { name: row.title }).closest('li')!);
  const timeline = within(screen.getByRole('region', { name: 'Scroll through progress review meetings' }));
  expect(timeline.getByText('8 Dec 2026')).toBeVisible();
  expect(timeline.queryByText('25 Nov 2026')).not.toBeInTheDocument();
  expect(display.getByText('Scheduled')).toBeVisible();
  if (view === 'card') {
    expect(display.getByText('Original target date')).toBeVisible();
    expect(display.getByText('LMS booked meeting')).toBeVisible();
    expect(display.getByText('Scheduled in Aptem')).toBeVisible();
    expect(display.getByText('25 November 2026')).toBeVisible();
    expect(display.getByText('No LMS booking recorded')).toBeVisible();
  }
  expect(display.getByText('8 December 2026')).toBeVisible();
  expect(display.getByText('12:00 · Europe/London')).toBeVisible();
  expect(display.queryByText(/meeting time has not been booked/)).not.toBeInTheDocument();
  expect(screen.queryByRole('link', { name: 'Join meeting' })).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Reschedule meeting' })).not.toBeInTheDocument();
  fireEvent.click(display.getByRole('button', { name: 'Book a time' }));
  expect(onSchedule).toHaveBeenCalledExactlyOnceWith(row);
  expect(row).toEqual(before);
});

it('shows the separate LMS appointment for an imported review', () => {
  const row: LearnerCalendarEvent = { ...session('imported-review:42'), id: 'imported-review:42', eventKey: 'imported-review:42',
    source: 'progress-review', reviewSource: 'aptem', status: 'scheduled',
    date: '2027-01-14', targetDate: '2027-01-12', scheduledDate: '2027-01-14', scheduledTime: '15:00',
    calendarEventKey: 'review:42', bookingStatus: 'scheduled', syncState: 'synced',
    importedReview: { id: '42', aptemReviewId: '42', name: 'Progress Review 2', type: 'Progress Review',
      reviewerName: 'Synthetic Coach', plannedDate: '2027-01-12', plannedTime: '14:00', targetDate: '2026-11-25', completedDate: null,
      status: 'scheduled', extractionStatus: 'partial', detailsAvailable: false, sections: [] } };
  render(<MemoryRouter><ReviewsHome sessions={[row]} attendance={[]}
    learner={{ kind: 'apprenticeship', id: '11' }} today="2026-12-09" timeZone="Europe/London"
    loading={false} error="" busy={false} canAct titleOf={event => event.title}
    onSchedule={vi.fn()} onAttend={vi.fn()} onReport={vi.fn()} /></MemoryRouter>);
  const card = within(screen.getByRole('article', { name: 'Current review' }));
  const timeline = within(screen.getByRole('region', { name: 'Scroll through progress review meetings' }));
  expect(timeline.getByText('14 Jan 2027')).toBeVisible();
  expect(timeline.queryByText('25 Nov 2026')).not.toBeInTheDocument();
  expect(card.getByText('25 November 2026')).toBeVisible();
  expect(card.getByText('12 January 2027')).toBeVisible();
  expect(card.getByText('14 January 2027')).toBeVisible();
  expect(card.getByText('14:00 · Europe/London')).toBeVisible();
  expect(card.getByText('15:00 · Europe/London · 60 minutes')).toBeVisible();
  expect(card.queryByText('No LMS booking recorded')).not.toBeInTheDocument();
});
