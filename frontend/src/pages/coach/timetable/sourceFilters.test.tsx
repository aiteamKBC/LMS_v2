import type { ReactNode } from 'react';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { clearCoachSessionCache } from '@/features/coach/shared/coachSessionCache';
import CoachTimetablePage from './page';
import { buildCoachSourceOptions } from './sourceFilters';

const { fetchCoach, loadRoster, identity } = vi.hoisted(() => ({ fetchCoach: vi.fn(), loadRoster: vi.fn(), identity: { readOnly: false, superAdmin: false } }));
vi.mock('@/api/coachingRecordings', () => ({ loadCoachLearners: loadRoster }));
vi.mock('@/hooks/useCoachIdentity', () => ({ useCoachIdentity: () => ({
  email: 'coach@example.invalid', name: 'Example Coach', isInitialized: true, isViewingAsCoach: identity.readOnly,
  canChooseCoach: identity.superAdmin,
}) }));
vi.mock('@/lib/coachFetch', () => ({ coachFetch: fetchCoach }));
vi.mock('@/components/feature/WorkspaceShell', () => ({ WorkspaceShell: ({ children }: { children: ReactNode }) => <>{children}</> }));

const review = {
  id: 'review-2', eventKey: 'review-2', source: 'progress-review', type: 'review', title: 'Learner review 2',
  learnerId: '7', priority: 'normal', status: 'scheduled', reviewTypeId: 'REVT-PROGRESS_REVIEW',
  reviewTypeName: 'Progress Review', reviewTypeIsSystem: true, date: '2026-12-15', year: 2026, month: 11,
  dayOfMonth: 15, dayOfWeek: 1, startHour: 10, endHour: 11,
};
const outlook = {
  id: 'external', category: 'OTHER', title: 'Admin Work', day: '2026-12-15', endDay: '2026-12-15',
  clock: '12:00', endClock: '13:00', eventKey: null, reference: null,
};
const monthly = { ...outlook, id: 'external-monthly', category: 'MCM', title: 'Monthly coaching meeting from Outlook' };
const progress = { ...outlook, id: 'external-progress', category: 'PR', title: 'Progress review from Outlook' };

beforeEach(() => {
  clearCoachSessionCache();
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(new Date('2026-12-15T10:00:00Z'));
  vi.stubGlobal('AppIcon', () => null);
  vi.stubGlobal('fetch', vi.fn(() => { throw new Error('Unexpected network request'); }));
});
afterEach(() => {
  cleanup();
  clearCoachSessionCache();
  fetchCoach.mockReset();
  loadRoster.mockReset();
  identity.readOnly = false;
  identity.superAdmin = false;
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

it.each(['release', 'replace'])('manages a disputed support plan without a separate calendar card (%s)', async action => {
  const appointment = { ...review, eventKey: 'imported-review:plan', title: 'Personal Support Plan',
    importedReviewType: 'Personal Support Plan', reviewSource: 'aptem', learner: 'Jamie H (Test)',
    booked: true, bookingReserved: true, bookingVersion: 'original', syncState: 'reconciliation',
    meetingOutcome: 'ended', scheduledDate: review.date, scheduledTime: '11:00' };
  let saved = false;
  fetchCoach.mockImplementation((url: string, options?: RequestInit) => {
    if (url.endsWith('/booking/manage')) {
      expect(JSON.parse(String(options?.body))).toEqual({ action, reviewKey: appointment.eventKey, learnerId: 7,
        bookingVersion: 'original', ...(action === 'replace' ? { reference: 'signed-occurrence' } : {}) });
      saved = true;
      return Promise.resolve(Response.json({ action }));
    }
    return Promise.resolve(Response.json({ events: url.includes('/outlook?')
      ? [{ ...progress, reference: 'signed-occurrence' }] : saved ? [] : [appointment] }));
  });
  render(<MemoryRouter><CoachTimetablePage /></MemoryRouter>);
  const bookingIssues = within(await screen.findByRole('region', { name: 'LMS bookings needing attention' }));
  expect(screen.queryByTitle(appointment.title)).toBeNull();
  fireEvent.click(bookingIssues.getByRole('button', { name: /Manage Personal Support Plan/ }));
  const dialog = within(await screen.findByRole('dialog'));
  fireEvent.click(dialog.getByRole('button', { name: 'Manage booking' }));
  expect(saved).toBe(false);
  if (action === 'replace') {
    fireEvent.change(dialog.getByLabelText('Booking action'), { target: { value: action } });
    const choose = await dialog.findByLabelText('Choose the meeting for Jamie H (Test)');
    expect(dialog.getByRole('button', { name: 'Confirm replacement' })).toBeDisabled();
    fireEvent.change(choose, { target: { value: progress.id } });
  }
  fireEvent.click(dialog.getByRole('button', { name: action === 'replace' ? 'Confirm replacement' : 'Confirm release' }));
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
  expect(saved).toBe(true);
  await waitFor(() => expect(screen.queryByRole('region', { name: 'LMS bookings needing attention' })).toBeNull());
});

it('shows the moved Outlook appointment once and explains the reserved LMS time in its details', async () => {
  const booked = { ...review, scheduledDate: review.date, scheduledTime: '11:00', durationMinutes: 60,
    startHour: 11, endHour: 12, bookingReserved: true };
  const moved = { ...progress, eventKey: review.eventKey, clock: '14:00', endClock: '15:00' };
  let synced = false;
  let timetableReads = 0;
  fetchCoach.mockImplementation((url: string) => {
    const reviewBookingRevision = synced ? '2026-12-15T10:05:00' : '2026-12-15T10:00:00';
    if (url.includes('/outlook?')) return Promise.resolve(Response.json({ events: [moved], reviewBookingRevision }));
    timetableReads++;
    return Promise.resolve(Response.json({ events: [synced
      ? { ...booked, scheduledTime: '14:00', startHour: 14, endHour: 15 } : booked], reviewBookingRevision }));
  });
  render(<MemoryRouter><CoachTimetablePage /></MemoryRouter>);
  const cell = within(document.getElementById('coach-day-events-2026-12-15')!);
  const card = await cell.findByTitle(review.title);
  expect(card).toHaveTextContent('14:00');
  expect(cell.getAllByRole('button')).toEqual([card]);
  expect(screen.getByRole('button', { name: /All Sources/ })).toHaveTextContent('1');
  fireEvent.click(card);
  expect(within(screen.getByRole('dialog')).getByText(/LMS review currently records/))
    .toHaveTextContent('11:00 UK time. This time stays reserved');
  const readsBeforeMove = timetableReads;
  synced = true;
  await act(async () => { document.dispatchEvent(new Event('visibilitychange')); });
  await waitFor(() => expect(screen.queryByText(/LMS review currently records/)).toBeNull());
  expect(timetableReads).toBe(readsBeforeMove + 1);
  await act(async () => { document.dispatchEvent(new Event('visibilitychange')); });
  expect(timetableReads).toBe(readsBeforeMove + 1);
});

it('shows only Outlook cards in time order in the month and upcoming list', async () => {
  const local = [
    { ...review, title: 'Team review', startHour: 11, endHour: 12 },
    { ...review, id: 'late', eventKey: 'late', title: 'Afternoon review', startHour: 14.5, endHour: 15.5 },
  ];
  const remote = [
    { ...outlook, id: 'morning', title: 'Morning session', clock: '09:00', endClock: '10:00' },
    { ...outlook, id: 'check-in', title: 'Check-in', clock: '11:00', endClock: '12:00' },
    { ...outlook, id: 'catch-up', title: 'Afternoon catch-up', clock: '14:00', endClock: '14:30' },
    { ...outlook, id: 'coaching', title: 'Afternoon coaching', clock: '14:00', endClock: '14:30' },
  ];
  fetchCoach.mockImplementation((url: string) => Promise.resolve(Response.json({
    events: url.includes('/timetable/outlook?') ? remote : local,
  })));
  render(<MemoryRouter><CoachTimetablePage /></MemoryRouter>);

  const expand = await screen.findByRole('button', { name: 'Show all 4 events for 15 December 2026' });
  const day = within(document.getElementById('coach-day-events-2026-12-15')!);
  const visibleTitles = () => day.getAllByRole('button').map(button => button.title).filter(Boolean);
  const expected = remote.map(meeting => meeting.title);
  expect(visibleTitles()).toEqual(expected.slice(0, 3));
  fireEvent.click(expand);
  expect(visibleTitles()).toEqual(expected);
  fireEvent.click(day.getByRole('button', { name: /Show fewer/ }));
  expect(visibleTitles()).toEqual(expected.slice(0, 3));
  const upcoming = within(screen.getByRole('region', { name: 'Upcoming events' }));
  expect(upcoming.getAllByRole('button')).toHaveLength(4);
  expect(upcoming.queryByText('Team review')).toBeNull();
  expect(upcoming.getByText('Afternoon coaching')).toBeVisible();
});

it('shows all-day and early Outlook appointments in the day and week views', async () => {
  const meetings = [
    { ...outlook, id: 'all-day', title: 'Outlook all-day appointment', allDay: true,
      day: '2026-12-15', endDay: '2026-12-16', clock: '00:00', endClock: '00:00' },
    { ...outlook, id: 'early', title: 'Early Outlook call', clock: '06:00', endClock: '06:30' },
    { ...outlook, id: 'later', title: 'Later Outlook call', day: '2026-12-17', endDay: '2026-12-17' },
  ];
  fetchCoach.mockImplementation((url: string) => Promise.resolve(Response.json({
    events: url.includes('/timetable/outlook?') ? meetings : [review],
  })));
  render(<MemoryRouter><CoachTimetablePage /></MemoryRouter>);
  for (const view of ['Day', 'Week']) {
    fireEvent.click(await screen.findByRole('button', { name: view }));
    for (const name of [/Outlook all-day appointment/, /Early Outlook call/]) {
      await waitFor(() => expect(screen.getAllByRole('button', { name })
        .some(button => button.getAttribute('aria-haspopup') === 'dialog')).toBe(true));
    }
    expect(screen.queryByRole('button', { name: /Learner review 2/ })).toBeNull();
  }
  fireEvent.click(screen.getByRole('button', { name: 'Day' }));
  const upcoming = within(screen.getByRole('region', { name: 'Upcoming events' }));
  expect(await upcoming.findByText('Later Outlook call')).toBeVisible();
  expect(screen.getAllByRole('button', { name: /Later Outlook call/ })).toHaveLength(1);
  expect(fetchCoach).toHaveBeenCalledWith(expect.stringContaining('start=2026-12-15&end=2026-12-21'), expect.anything());
});

it('keeps a learner introduction request actionable outside the Outlook grid', async () => {
  const request = { ...review, source: 'lms-introduction', title: 'Learner introduction request', status: 'not-scheduled' };
  fetchCoach.mockImplementation((url: string) => Promise.resolve(Response.json({
    events: url.includes('/timetable/outlook?') ? [] : [request],
  })));
  render(<MemoryRouter><CoachTimetablePage /></MemoryRouter>);
  const awaitingApproval = await screen.findByRole('button', { name: 'Approve Learner introduction request' });
  expect(screen.queryByTitle(request.title)).toBeNull();
  fireEvent.click(awaitingApproval);
  expect(within(screen.getByRole('dialog')).getByRole('button', { name: 'Approve & Schedule' })).toBeVisible();
});

it('filters eligible Outlook occurrences across meeting types and opens learner selection directly during a timetable outage', async () => {
  const meetings = [
    { ...outlook, id: 'general', reference: 'general-ref', title: 'External appointment' },
    { ...progress, reference: 'review-ref' }, monthly,
    { ...progress, id: 'linked', eventKey: 'existing', reference: null },
  ];
  fetchCoach.mockImplementation((url: string) => Promise.resolve(url.includes('/timetable/outlook?')
    ? Response.json({ events: meetings }) : new Response(null, { status: 502 })));
  loadRoster.mockRejectedValueOnce(new Error('Unavailable'))
    .mockResolvedValueOnce({ learners: [{ id: '6', name: 'First learner' }], coverage: { nextOffset: 1 } })
    .mockResolvedValueOnce({ learners: [{ id: '7', name: 'Second learner' }], coverage: { nextOffset: null } });
  render(<MemoryRouter><CoachTimetablePage /></MemoryRouter>);
  await screen.findByRole('alert');
  const toggle = await screen.findByRole('button', { name: /^Not linked to a review.*2/ });
  fireEvent.click(toggle);
  const day = within(document.getElementById('coach-day-events-2026-12-15')!);
  expect(day.getAllByRole('button').map(card => card.title).sort()).toEqual(['External appointment', progress.title].sort());
  fireEvent.click(screen.getByRole('button', { name: /^Progress Review, 1 visible/ }));
  const card = day.getByRole('button');
  expect(card).toHaveTextContent('Not linked');
  card.focus();
  fireEvent.click(card);
  const picker = within(await screen.findByRole('dialog', { name: 'Choose a learner' }));
  expect(picker.queryByText('Event details')).toBeNull();
  expect(await picker.findByRole('alert')).toHaveTextContent('Your caseload could not be loaded');
  fireEvent.click(picker.getByRole('button', { name: 'Retry' }));
  expect(await picker.findByRole('button', { name: /Second learner/ })).toBeVisible();
  expect(loadRoster.mock.calls.at(-1)?.[0]).toMatchObject({ offset: 1, coachEmail: 'coach@example.invalid' });
  fireEvent.change(picker.getByRole('searchbox'), { target: { value: 'Second' } });
  expect(picker.queryByRole('button', { name: /First learner/ })).toBeNull();
  fireEvent.keyDown(picker.getByRole('searchbox'), { key: 'Escape' });
  await waitFor(() => expect(card).toHaveFocus());
  expect(toggle).toHaveAttribute('aria-pressed', 'true');
  expect(screen.queryByRole('dialog')).toBeNull();
});

it('shows Outlook appointments and restores review linking after an evidence outage', async () => {
  let available = false;
  fetchCoach.mockImplementation((url: string) => Promise.resolve(url.includes('/timetable/outlook?')
    ? Response.json({
      events: [{ ...progress, reference: available ? 'review-ref' : null }],
      evidenceLinksAvailable: available,
    })
    : Response.json({ events: [] })));
  render(<MemoryRouter><CoachTimetablePage /></MemoryRouter>);
  const day = within(document.getElementById('coach-day-events-2026-12-15')!);
  await day.findByTitle(progress.title);
  expect(screen.getByText(/Review linking is temporarily unavailable/)).toBeVisible();
  expect(screen.getByRole('button', { name: /^Not linked to a review/ })).toBeDisabled();
  available = true;
  fireEvent.click(screen.getByRole('button', { name: 'Retry linking' }));
  await waitFor(() => expect(screen.getByRole('button', { name: /^Not linked to a review/ })).toBeEnabled());
  expect(screen.queryByText(/Review linking is temporarily unavailable/)).not.toBeInTheDocument();
  expect(day.getByTitle(progress.title)).toBeVisible();
});

it('explains read-only access on an unlinked meeting without opening the linking workflow', async () => {
  identity.readOnly = true;
  fetchCoach.mockImplementation((url: string) => Promise.resolve(Response.json({ events:
    url.includes('/timetable/outlook?') ? [{ ...progress, reference: 'review-ref' }] : [] })));
  render(<MemoryRouter><CoachTimetablePage /></MemoryRouter>);
  fireEvent.click(await screen.findByRole('button', { name: /^Not linked to a review.*1/ }));
  fireEvent.click(within(document.getElementById('coach-day-events-2026-12-15')!).getByRole('button'));
  const details = within(await screen.findByRole('dialog', { name: progress.title }));
  expect(details.getByText(/read-only mode/)).toBeVisible();
  expect(details.queryByRole('searchbox')).toBeNull();
  expect(loadRoster).not.toHaveBeenCalled();
});

it('opens the selected coach caseload for a super admin linking an Outlook meeting', async () => {
  identity.readOnly = true;
  identity.superAdmin = true;
  fetchCoach.mockImplementation((url: string) => Promise.resolve(Response.json({ events:
    url.includes('/timetable/outlook?') ? [{ ...progress, reference: 'review-ref' }] : [] })));
  loadRoster.mockResolvedValue({ learners: [{ id: '7', name: 'Test Learner' }], coverage: { nextOffset: null } });
  render(<MemoryRouter><CoachTimetablePage /></MemoryRouter>);
  fireEvent.click(await screen.findByRole('button', { name: /^Not linked to a review.*1/ }));
  fireEvent.click(within(document.getElementById('coach-day-events-2026-12-15')!).getByRole('button'));
  const picker = within(await screen.findByRole('dialog', { name: 'Choose a learner' }));
  expect(await picker.findByRole('button', { name: /Test Learner/ })).toBeVisible();
  expect(loadRoster).toHaveBeenCalledWith(expect.objectContaining({ coachEmail: 'coach@example.invalid' }), expect.anything());
});

it('keeps every loaded type and status available when Not linked narrows the results', async () => {
  const planned = { ...review, id: 'gateway', eventKey: 'gateway', reviewTypeId: 'GATEWAY', reviewTypeName: 'Gateway Review',
    month: 0, year: 2027, date: '2027-01-15' };
  fetchCoach.mockImplementation((url: string) => Promise.resolve(Response.json({ events:
    url.includes('/timetable/outlook?') ? [{ ...monthly, reference: 'signed-monthly' }] : [review, planned] })));
  render(<MemoryRouter><CoachTimetablePage /></MemoryRouter>);
  const sources = within(await screen.findByRole('group', { name: 'Source filters' }));
  const statuses = within(screen.getByRole('group', { name: 'Status filters' }));
  const labels = (group: ReturnType<typeof within>) => group.getAllByRole('button').map(button => button.textContent?.replace(/[0-9]+$/, ''));
  await sources.findByRole('button', { name: 'Monthly Coaching Meeting, 1' });
  const before = { sources: labels(sources), statuses: labels(statuses) };
  fireEvent.click(screen.getByRole('button', { name: /^Not linked to a review/ }));
  expect(labels(sources)).toEqual(before.sources);
  expect(labels(statuses)).toEqual(before.statuses);
  expect(sources.getByRole('button', { name: 'Gateway Review, 0' })).toBeVisible();
  expect(sources.getByRole('button', { name: 'Progress Review, 0' })).toBeVisible();
  expect(sources.getByRole('button', { name: 'Monthly Coaching Meeting, 1' })).toBeVisible();
});

it('keeps the original keyboard-scrollable rows for both filter groups when the pills overflow', async () => {
  fetchCoach.mockImplementation(() => Promise.resolve(Response.json({ events: [] })));
  render(<MemoryRouter><CoachTimetablePage /></MemoryRouter>);
  for (const label of ['Source filters', 'Status filters']) {
    const row = await screen.findByRole('group', { name: label });
    Object.defineProperties(row, { clientWidth: { value: 400 }, scrollWidth: { value: 900 } });
    fireEvent(window, new Event('resize'));
    const scrollbar = await screen.findByRole('scrollbar', { name: label + ' scrollbar' });
    expect(scrollbar).toHaveAttribute('aria-controls', row.id);
    fireEvent.keyDown(scrollbar, { key: 'End' });
    expect(row.scrollLeft).toBeGreaterThan(0);
    fireEvent.keyDown(scrollbar, { key: 'Home' });
    expect(row.scrollLeft).toBe(0);
  }
});

it('shows Outlook during an LMS outage and restores the linked learner and form after retry', async () => {
  const linked = { ...review, eventKey: 'imported-review:pr2', reviewSource: 'aptem', learner: 'Example learner' };
  const lms = vi.fn()
    .mockResolvedValueOnce(new Response(null, { status: 502 }))
    .mockResolvedValueOnce(Response.json({ events: [linked, { ...review, id: 'local-only', eventKey: 'local-only', title: 'LMS only' }] }));
  const remote = vi.fn(() => Promise.resolve(Response.json({ events: [outlook, monthly, { ...progress, eventKey: linked.eventKey }] })));
  fetchCoach.mockImplementation((url: string) => {
    if (url.includes('include_live_sessions=0')) return Promise.resolve(new Response(null, { status: 503 }));
    return url.includes('/timetable/outlook?') ? remote() : lms();
  });
  render(<MemoryRouter><Routes>
    <Route path="/" element={<CoachTimetablePage />} />
    <Route path="/coach/review-instances/:instanceId" element={<h1>Linked review form</h1>} />
  </Routes></MemoryRouter>);
  expect(await screen.findByRole('alert')).toHaveTextContent('LMS timetable (HTTP 502)');
  const sources = within(screen.getByRole('region', { name: 'Filter by source' }));
  const progressFilter = await sources.findByRole('button', { name: /^Progress Review, 1 visible/ });
  const monthlyFilter = sources.getByRole('button', { name: /^Monthly Coaching Meeting, 1 visible/ });
  expect(sources.queryByRole('button', { name: /^Outlook meetings/ })).toBeNull();
  const all = sources.getByRole('button', { name: 'All Sources, 3' });
  const day = within(document.getElementById('coach-day-events-2026-12-15')!);
  const cardTitles = () => day.getAllByRole('button').map(card => card.title);
  fireEvent.click(monthlyFilter);
  expect(cardTitles()).toEqual([monthly.title]);
  expect(day.getByRole('button')).toHaveStyle({ backgroundColor: '#EFF6FF' });
  fireEvent.click(all);
  expect(cardTitles().sort()).toEqual([monthly.title, progress.title, outlook.title].sort());
  fireEvent.click(progressFilter);
  expect(cardTitles()).toEqual([progress.title]);
  expect(day.getByRole('button')).toHaveStyle({ backgroundColor: '#F0FDFA' });
  expect(day.getByRole('button')).toHaveTextContent('Scheduled');
  fireEvent.click(screen.getByRole('button', { name: 'Retry LMS timetable' }));
  expect(await sources.findByRole('button', { name: 'Progress Review, 1' })).toHaveAttribute('aria-pressed', 'true');
  expect(sources.getByRole('button', { name: 'Monthly Coaching Meeting, 1' })).toBeVisible();
  expect(cardTitles()).toEqual([review.title]);
  expect(day.getByTitle(review.title)).toHaveTextContent('Example learner');
  expect(screen.queryByRole('alert')).toBeNull();
  expect(lms).toHaveBeenCalledTimes(2);
  expect(remote).toHaveBeenCalledTimes(1);
  fireEvent.click(day.getByTitle(review.title));
  fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'View form' }));
  expect(await screen.findByRole('heading', { name: 'Linked review form' })).toBeVisible();
});

it('recovers the selected coach’s full set of review types when the combined timetable fails on first load', async () => {
  const gateway = { ...review, id: 'gateway', eventKey: 'gateway', title: 'Learner gateway appointment',
    reviewTypeId: 'gateway-type', reviewTypeName: 'Gateway Review', reviewTypeIsSystem: false };
  const eligibility = { ...gateway, id: 'eligibility', eventKey: 'eligibility', reviewTypeId: 'eligibility-type',
    reviewTypeName: 'Eligibility Review & FS Discussion', dayOfMonth: 1, month: 0, year: 2027, date: '2027-01-01' };
  const reduced = vi.fn(() => Promise.resolve(Response.json({
    owner: { email: 'coach@example.invalid' }, events: [gateway, eligibility],
  })));
  fetchCoach.mockImplementation((url: string) => {
    if (url.includes('/outlook?')) return Promise.resolve(Response.json({ events: [
      { ...monthly, reference: 'signed' }, { ...progress, eventKey: gateway.eventKey },
    ] }));
    if (url.endsWith('?include_live_sessions=0&include_scheduler_queues=0')) return reduced();
    return Promise.resolve(new Response(null, { status: 502 }));
  });
  render(<MemoryRouter><CoachTimetablePage /></MemoryRouter>);
  const sources = within(await screen.findByRole('group', { name: 'Source filters' }));
  const gatewayButton = await sources.findByRole('button', { name: /^Gateway Review, 1 visible/ });
  expect(sources.getByRole('button', { name: /^Eligibility Review & FS Discussion, 0 visible/ })).toBeVisible();
  fireEvent.click(gatewayButton);
  const day = within(document.getElementById('coach-day-events-2026-12-15')!);
  expect(day.getByRole('button')).toHaveAttribute('title', gateway.title);
  fireEvent.click(screen.getByRole('button', { name: /^Not linked to a review/ }));
  expect(sources.getByRole('button', { name: /^Gateway Review, 0 visible/ })).toHaveAttribute('aria-pressed', 'true');
  expect(day.queryByRole('button')).toBeNull();
  expect(screen.getByRole('alert')).toHaveTextContent('LMS reviews loaded');
  expect(reduced).toHaveBeenCalledTimes(1);
});

it('does not request recovery after access is refused or accept a recovery for another coach', async () => {
  const reduced = vi.fn(() => Promise.resolve(Response.json({ owner: { email: 'other@example.invalid' }, events: [review] })));
  let failure = 403;
  fetchCoach.mockImplementation((url: string) => {
    if (url.includes('/outlook?')) return Promise.resolve(Response.json({ events: [] }));
    if (url.includes('include_live_sessions=0')) return reduced();
    return Promise.resolve(new Response(null, { status: failure }));
  });
  render(<MemoryRouter><CoachTimetablePage /></MemoryRouter>);
  expect(await screen.findByRole('alert')).toHaveTextContent('HTTP 403');
  expect(reduced).not.toHaveBeenCalled();
  failure = 502;
  fireEvent.click(screen.getByRole('button', { name: 'Retry LMS timetable' }));
  await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent('HTTP 502'));
  await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent('some source filters are unavailable'));
  expect(reduced).toHaveBeenCalledTimes(1);
  expect(screen.queryByRole('button', { name: /^Progress Review,/ })).toBeNull();
});

it('uses the same calendar type for the card colour and the Live Sessions, Support and Catch-up filters', async () => {
  const examples = [
    { category: 'LECTURE', filter: 'Live Sessions', colour: '#F5F3FF' },
    { category: 'SUPPORT', filter: 'Support', colour: '#ECFEFF' },
    { category: 'CATCH_UP', filter: 'Catch-up', colour: '#FFF7ED' },
  ];
  const appointments = examples.map(({ category }) => ({ ...outlook, category, id: category, title: 'Appointment ' + category }));
  fetchCoach.mockImplementation((url: string) => Promise.resolve(Response.json({ events:
    url.includes('/timetable/outlook?') ? [...appointments, outlook] : [] })));
  render(<MemoryRouter><CoachTimetablePage /></MemoryRouter>);
  const sources = within(await screen.findByRole('region', { name: 'Filter by source' }));
  const day = within(document.getElementById('coach-day-events-2026-12-15')!);
  for (const { category, filter, colour } of examples) {
    fireEvent.click(await sources.findByRole('button', { name: filter + ', 1' }));
    const card = day.getByRole('button');
    expect(card.title).toBe('Appointment ' + category);
    expect(card).toHaveStyle({ backgroundColor: colour });
    expect(card).toHaveTextContent('Scheduled');
  }
  fireEvent.click(day.getByRole('button'));
  expect(await screen.findByText('From Outlook calendar')).toBeVisible();
  expect(screen.queryByRole('button', { name: 'Link to a review' })).toBeNull();
});

it('shows the Outlook error without substituting LMS-only bookings', async () => {
  const outlookRead = vi.fn().mockResolvedValueOnce(new Response(null, { status: 503 }))
    .mockResolvedValueOnce(Response.json({ events: [progress] }));
  fetchCoach.mockImplementation((url: string) => url.includes('/timetable/outlook?')
    ? outlookRead() : Promise.resolve(Response.json({ events: [review] })));
  render(<MemoryRouter><CoachTimetablePage /></MemoryRouter>);
  const alert = await screen.findByRole('alert');
  expect(alert).toHaveTextContent('Outlook could not be refreshed');
  expect(screen.getByRole('button', { name: 'All Sources, 0 visible, Outlook count unavailable' })).toBeVisible();
  const day = within(document.getElementById('coach-day-events-2026-12-15')!);
  expect(day.queryByRole('button')).toBeNull();
  fireEvent.click(within(alert).getByRole('button', { name: 'Retry' }));
  expect(await day.findByTitle(progress.title)).toBeVisible();
  expect(day.queryByTitle(review.title)).toBeNull();
});

it('keeps loaded Curriculum types across search results and shows only the review types present', () => {
  const renamed = { ...review, reviewTypeName: 'Programme progress' };
  const custom = { source: 'review', reviewTypeId: 'CUSTOM', reviewTypeName: 'Career Review' };
  const missingName = { source: 'mcr', reviewTypeId: 'REVT-MCM' };
  const external = { source: 'outlook', outlook: progress };
  const options = buildCoachSourceOptions([external, renamed, custom, missingName], [renamed, custom, external]);
  expect(options.filter(option => option.value === 'review:REVT-PROGRESS_REVIEW')).toMatchObject([
    { label: 'Programme progress', count: 2 },
  ]);
  expect(options).toContainEqual(expect.objectContaining({ label: 'Monthly Coaching Meeting', count: 0 }));
  expect(options).toContainEqual(expect.objectContaining({ label: 'Career Review', count: 1 }));
  const onlyProgress = buildCoachSourceOptions([external], [external]);
  expect(onlyProgress.filter(option => option.value.startsWith('review:'))).toMatchObject([{ label: 'Progress Review', count: 1 }]);
  const admin = { source: 'outlook', outlook };
  expect(buildCoachSourceOptions([admin], [admin]).filter(option => option.value.startsWith('review:'))).toEqual([]);
});

it('keeps the selected Outlook review type while the next period loads, then removes absent types', async () => {
  let resolveJanuary!: (response: Response) => void;
  const january = new Promise<Response>(resolve => { resolveJanuary = resolve; });
  fetchCoach.mockImplementation((url: string) => {
    if (url.includes('start=2026-12-01')) return Promise.resolve(Response.json({ events: [progress] }));
    if (url.includes('start=2027-01-01')) return january;
    return Promise.resolve(Response.json({ events: [] }));
  });
  render(<MemoryRouter><CoachTimetablePage /></MemoryRouter>);
  const sources = within(await screen.findByRole('region', { name: 'Filter by source' }));
  fireEvent.click(await sources.findByRole('button', { name: 'Progress Review, 1' }));
  fireEvent.click(screen.getByRole('button', { name: 'Next period' }));
  await waitFor(() => expect(fetchCoach).toHaveBeenCalledWith(expect.stringContaining('start=2027-01-01'), expect.anything()));
  await act(async () => {
    resolveJanuary(Response.json({ events: [{ ...progress, day: '2027-01-05', endDay: '2027-01-05' }] }));
  });
  expect(await sources.findByRole('button', { name: 'Progress Review, 1' })).toHaveAttribute('aria-pressed', 'true');
  fireEvent.click(screen.getByRole('button', { name: 'Next period' }));
  await waitFor(() => expect(sources.getByRole('button', { name: 'All Sources, 0' })).toHaveAttribute('aria-pressed', 'true'));
  expect(sources.queryByRole('button', { name: /^Progress Review,/ })).toBeNull();
});

it('keeps the last verified review count when refreshing a previously loaded coach timetable fails', async () => {
  const lms = vi.fn()
    .mockResolvedValueOnce(Response.json({ events: [review] }))
    .mockResolvedValueOnce(new Response(null, { status: 502 }));
  fetchCoach.mockImplementation((url: string) => url.includes('/timetable/outlook?')
    ? Promise.resolve(Response.json({ events: [{ ...progress, eventKey: review.eventKey }] })) : lms());
  const first = render(<MemoryRouter><CoachTimetablePage /></MemoryRouter>);
  expect(await screen.findByRole('button', { name: 'Progress Review, 1' })).toBeVisible();
  first.unmount();
  render(<MemoryRouter><CoachTimetablePage /></MemoryRouter>);
  expect(await screen.findByRole('alert')).toHaveTextContent('Showing the last loaded LMS timetable');
  expect(screen.getByRole('button', { name: 'Progress Review, 1' })).toBeVisible();
});
