import { cleanup, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { EmployerLearnerCard } from '@/api/employerPortal';
import type { LearnerCalendarEvent } from '@/api/learnerCalendar';
import { EmployerMeetings } from './EmployerMeetings';

vi.mock('@/api/employerMeetings', () => ({ fetchEmployerTeamsMeetings: vi.fn(async () => ({ status: 'ready', meetings: [] })) }));

const learner: EmployerLearnerCard = { id: '11', kind: 'apprenticeship', name: 'Alex Learner', email: 'alex@example.test',
  programme: 'Test programme', cohort: '', programmeStatus: 'Active', onboardingStatus: '', isActive: true,
  outstandingCount: 0, documentsTotal: 0, otjhProgress: null };
const planned: LearnerCalendarEvent = { id: 'imported-review:44', eventKey: 'imported-review:44', title: 'Progress Review 3',
  source: 'progress-review', importedReviewType: 'Progress Review', type: 'review', sequence: 3, status: 'not-scheduled',
  date: '2027-02-16', targetDate: '2027-02-16', scheduledDate: null, scheduledTime: null,
  durationMinutes: 60, coachName: 'Test Coach', coachEmail: 'coach@example.test', meetingProvider: '', meetingLink: '', notes: '',
  reviewSource: 'aptem', reviewId: '44', importedReview: { id: '44', aptemReviewId: 'source-44', name: 'Progress Review 3',
    type: 'Progress Review', reviewerName: 'Test Coach', plannedDate: '2027-02-16', plannedTime: null,
    status: 'planned', completedDate: null, extractionStatus: 'ready', detailsAvailable: true, sections: [] } };
const base = '/learner_api/employer-portal/8/learner/apprenticeship/11/progress-reviews/imported-review%3A44/booking/';
const fetchMock = vi.fn();
const onBooked = vi.fn();
let saveResult: { status: number; data: unknown };

function show(events = [planned], kind: 'apprenticeship' | 'commercial' = 'apprenticeship') {
  return render(<MemoryRouter><EmployerMeetings employerId="8" learners={[{ ...learner, kind }]}
    reviews={{ [`${kind}:11`]: { status: 'ready', data: events } }} today="2026-12-01" onBooked={onBooked} /></MemoryRouter>);
}

beforeEach(() => {
  vi.clearAllMocks();
  vi.setSystemTime(new Date('2026-12-01T12:00:00Z'));
  Object.defineProperty(HTMLDialogElement.prototype, 'showModal', { configurable: true, value: function (this: HTMLDialogElement) { this.open = true; } });
  Object.defineProperty(HTMLDialogElement.prototype, 'close', { configurable: true, value: function (this: HTMLDialogElement) { this.open = false; } });
  saveResult = { status: 200, data: { event: { ...planned, scheduledDate: '2027-02-16', scheduledTime: '10:00',
    status: 'scheduled', calendarEventKey: 'calendar:44', invited: true, syncState: 'synced' } } };
  fetchMock.mockImplementation(async (url: string, init?: RequestInit) => {
    if (!url.startsWith('/learner_api/employer-portal/8/learner/') || !url.includes('/booking/')) throw new Error(`Unexpected request: ${url}`);
    const result = init?.method === 'POST' ? saveResult : { status: 200, data: url.includes('?') ? { times: ['10:00', '11:00'] }
      : { learner: { kind: 'apprenticeship', id: 11 }, events: [planned], csrfToken: 'synthetic-csrf',
        bookingCalendar: { today: '2026-12-01', division: 'england-and-wales', coveredYears: [2026, 2027], bankHolidays: [] } } };
    return { ok: result.status < 400, status: result.status, json: async () => result.data };
  });
  vi.stubGlobal('fetch', fetchMock);
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.useRealTimers(); });

async function openBooking() {
  const trigger = screen.getByRole('button', { name: 'Book time for Alex Learner: Progress Review 3' });
  await userEvent.click(trigger);
  const dialog = within(await screen.findByRole('dialog', { name: 'Book progress review' }));
  await waitFor(() => expect(dialog.getByRole('combobox', { name: 'Time' })).toBeEnabled());
  await userEvent.selectOptions(dialog.getByRole('combobox', { name: 'Time' }), '10:00');
  return { dialog, trigger };
}

describe('employer direct review booking', () => {
  it.each(['apprenticeship', 'commercial'] as const)('opens the owned %s review and saves through the scoped API', async kind => {
    show([planned], kind);
    const { dialog } = await openBooking();
    expect(dialog.getByText('Choose the day and time for Alex Learner: Progress Review 3.')).toBeVisible();
    expect(dialog.queryByRole('link', { name: /Connect your personal calendar/ })).not.toBeInTheDocument();
    await userEvent.type(dialog.getByRole('textbox'), 'Employer notes');
    await userEvent.click(dialog.getByRole('button', { name: 'Book session' }));
    await waitFor(() => expect(onBooked).toHaveBeenCalledOnce());
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(screen.getByText('Your meeting time has been saved.')).toBeVisible();
    const post = fetchMock.mock.calls.find(([, init]) => init?.method === 'POST')!;
    expect(post[0]).toBe(base.replace('apprenticeship', kind));
    expect(post[1].headers).toEqual({ 'Content-Type': 'application/json', 'X-CSRFToken': 'synthetic-csrf' });
    expect(JSON.parse(post[1].body)).toEqual({ scheduledDate: '2027-02-16', scheduledTime: '10:00',
      durationMinutes: 60, notes: 'Employer notes', timezoneOffsetMinutes: 0 });
    expect(fetchMock.mock.calls.every(([url]) => url.includes('/employer-portal/'))).toBe(true);
  });

  it('retains the chosen time and notes after a conflict so the employer can retry', async () => {
    saveResult = { status: 409, data: { error: 'That time is already booked. Choose another time.' } };
    show();
    const { dialog } = await openBooking();
    await userEvent.type(dialog.getByRole('textbox'), 'Keep these notes');
    await userEvent.click(dialog.getByRole('button', { name: 'Book session' }));
    expect(await dialog.findByRole('alert')).toHaveTextContent('That time is already booked.');
    expect(dialog.getByRole('textbox')).toHaveValue('Keep these notes');
    expect(dialog.getByRole('combobox', { name: 'Time' })).toHaveValue('10:00');
    expect(onBooked).not.toHaveBeenCalled();
    await userEvent.selectOptions(dialog.getByRole('combobox', { name: 'Time' }), '11:00');
    saveResult = { status: 200, data: { event: planned, warning: 'The meeting is saved; invitation sync is pending.' } };
    await userEvent.click(dialog.getByRole('button', { name: 'Book session' }));
    expect(await screen.findByText('The meeting is saved; invitation sync is pending.')).toBeVisible();
    expect(screen.queryByText('Your meeting time has been saved.')).not.toBeInTheDocument();
  });

  it('keeps booking disabled on an availability outage and lets the employer retry', async () => {
    fetchMock.mockImplementationOnce(async () => ({ ok: true, json: async () => ({ events: [planned], csrfToken: 'test' }) }))
      .mockImplementationOnce(async () => ({ ok: false, json: async () => ({ error: 'Coach calendar unavailable.' }) }));
    show();
    await userEvent.click(screen.getByRole('button', { name: /^Book time/ }));
    const dialog = within(await screen.findByRole('dialog'));
    const availabilityError = await dialog.findByRole('alert');
    expect(availabilityError).toHaveTextContent('Coach calendar unavailable.');
    expect(dialog.getByRole('button', { name: 'Book session' })).toBeDisabled();
    await userEvent.click(within(availabilityError).getByRole('button', { name: 'Try again' }));
    await waitFor(() => expect(dialog.getByRole('combobox', { name: 'Time' })).toBeEnabled());
  });

  it('closes without writing and restores focus to Book time', async () => {
    show();
    const { dialog, trigger } = await openBooking();
    await userEvent.click(dialog.getByRole('button', { name: 'Cancel' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(trigger).toHaveFocus();
    expect(fetchMock.mock.calls.some(([, init]) => init?.method === 'POST')).toBe(false);
  });

  it('blocks repeat submissions while the booking is being saved', async () => {
    show();
    const { dialog } = await openBooking();
    let finish!: (value: unknown) => void;
    fetchMock.mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }));
    await userEvent.dblClick(dialog.getByRole('button', { name: 'Book session' }));
    expect(dialog.getByRole('button', { name: 'Saving' })).toBeDisabled();
    expect(dialog.getByRole('button', { name: 'Cancel' })).toBeDisabled();
    expect(fetchMock.mock.calls.filter(([, init]) => init?.method === 'POST')).toHaveLength(1);
    finish({ ok: true, json: async () => saveResult.data });
    await waitFor(() => expect(onBooked).toHaveBeenCalledOnce());
  });

  it('shows a stale-booking error without saving when the review was booked elsewhere', async () => {
    fetchMock.mockImplementationOnce(async () => ({ ok: false, json: async () => ({ error: 'This review cannot be booked. Refresh the meeting list or contact the coach.' }) }));
    show();
    await userEvent.click(screen.getByRole('button', { name: /^Book time/ }));
    const dialog = within(await screen.findByRole('dialog'));
    expect(await dialog.findByRole('alert')).toHaveTextContent('This review cannot be booked.');
    expect(dialog.getByRole('button', { name: 'Book session' })).toBeDisabled();
    expect(fetchMock.mock.calls.some(([, init]) => init?.method === 'POST')).toBe(false);
  });

  it.each([
    ['reserved', { ...planned, bookingReserved: true }],
    ['confirmed', { ...planned, id: 'booked', eventKey: 'booked', calendarEventKey: 'booked:44',
      status: 'scheduled', bookingStatus: 'scheduled', scheduledDate: '2027-02-16', scheduledTime: '10:00' }],
  ] as const)('does not offer a second booking for a %s review', async (_state, event) => {
    show([event]);
    await waitFor(() => expect(screen.queryByText('Checking Teams invitations')).not.toBeInTheDocument());
    expect(screen.queryByRole('button', { name: /^Book time/ })).not.toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'View review' })).toHaveAttribute('href',
      `/employers/8/learner/apprenticeship/11?tab=reviews&reviewId=${encodeURIComponent(event.eventKey)}`);
    expect(fetchMock).not.toHaveBeenCalled();
  });
});
