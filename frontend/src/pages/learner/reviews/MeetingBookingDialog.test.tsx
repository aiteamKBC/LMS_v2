import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import type { LearnerCalendarEvent } from '@/api/learnerCalendar';
import type { ImportedReview } from '@/api/reviewHistory';

const mocks = vi.hoisted(() => ({
  fetchLearnerCalendarEvents: vi.fn(), fetchCalendarConnections: vi.fn(), fetchPersonalCalendarAvailability: vi.fn(),
  fetchReviewSlots: vi.fn(), bookLearnerCalendarSession: vi.fn(), rescheduleLearnerCalendarSession: vi.fn(),
}));
vi.mock('@/api/learnerCalendar', async importOriginal => ({
  ...(await importOriginal<typeof import('@/api/learnerCalendar')>()), ...mocks,
}));

import MeetingBookingDialog from './MeetingBookingDialog';

const review: LearnerCalendarEvent = {
  id: 'review-1', eventKey: 'review-1', title: 'Monthly Coaching Meeting', source: 'mcr', type: 'coaching',
  sequence: 1, status: 'not-scheduled', date: '2027-03-01', targetDate: '2027-03-01',
  scheduledDate: null, scheduledTime: null, durationMinutes: 60, coachName: 'Example Coach',
  coachEmail: 'coach@example.test', meetingProvider: '', meetingLink: '', notes: '',
};
const rules = { division: 'england-and-wales' as const, today: '2026-11-29', coveredYears: [2027], bankHolidays: [] };

function renderDialog() {
  return render(<MemoryRouter><MeetingBookingDialog session={review} title="Monthly Coaching Meeting"
    learner={{ kind: 'commercial', id: '1' }} rules={rules} onClose={() => undefined} onBooked={() => undefined} /></MemoryRouter>);
}

describe('learner review booking availability feedback', () => {
  beforeEach(() => {
    Object.defineProperties(HTMLDialogElement.prototype, {
      showModal: { configurable: true, value: function (this: HTMLDialogElement) { this.setAttribute('open', ''); } },
      close: { configurable: true, value: function (this: HTMLDialogElement) { this.removeAttribute('open'); } },
    });
    mocks.fetchLearnerCalendarEvents.mockResolvedValue({ learner: { kind: 'commercial', id: 1 }, events: [review], bookingCalendar: rules });
    mocks.fetchCalendarConnections.mockResolvedValue({ connections: [] });
    mocks.fetchReviewSlots.mockResolvedValue([]);
  });
  afterEach(() => {
    cleanup();
    Reflect.deleteProperty(HTMLDialogElement.prototype, 'showModal');
    Reflect.deleteProperty(HTMLDialogElement.prototype, 'close');
    vi.clearAllMocks();
  });

  it('explains an empty day beside the time field and offers verified nearby coach dates', async () => {
    mocks.fetchReviewSlots.mockImplementation((_kind: string, _id: string, date: string) => Promise.resolve(
      date === '2027-03-03' ? ['09:30'] : date === '2027-03-04' ? ['10:00'] : [],
    ));
    renderDialog();
    const heading = await screen.findByText('No bookable times on Mon, 1 Mar 2027');
    const feedback = heading.closest('[role="status"]') as HTMLElement;
    expect(feedback.previousElementSibling).toContainElement(screen.getByLabelText('Time'));
    expect(feedback).toHaveTextContent('Your coach has no free times for this date and duration.');
    expect(screen.getByRole('button', { name: 'Book session' })).toBeDisabled();

    await userEvent.click(screen.getByRole('button', { name: 'Change date' }));
    expect(screen.getByLabelText('Day')).toHaveFocus();
    fireEvent.change(screen.getByRole('textbox', { name: /What would you like to cover/ }), { target: { value: 'Discuss progress' } });
    await userEvent.click(screen.getByRole('button', { name: 'Find nearby dates' }));
    const suggestion = await screen.findByRole('button', { name: 'Wed, 3 Mar 2027' });
    expect(screen.getByRole('button', { name: 'Thu, 4 Mar 2027' })).toBeInTheDocument();
    expect(mocks.fetchReviewSlots).toHaveBeenCalledWith('commercial', '1', '2027-03-03', 60, expect.anything());

    await userEvent.click(suggestion);
    expect(screen.getByLabelText('Day')).toHaveValue('2027-03-03');
    expect(screen.getByRole('textbox', { name: /What would you like to cover/ })).toHaveValue('Discuss progress');
    await waitFor(() => expect(screen.getByRole('option', { name: '09:30' })).toBeInTheDocument());
    expect(screen.queryByText(/No bookable times on/)).not.toBeInTheDocument();
  });

  it('shows a separate retryable error when coach availability cannot be loaded', async () => {
    mocks.fetchReviewSlots.mockRejectedValueOnce(new Error('Calendar service unavailable'))
      .mockResolvedValueOnce(['10:00']);
    renderDialog();
    expect(await screen.findByText("We couldn't check coach availability")).toBeInTheDocument();
    expect(screen.getByText('Calendar service unavailable')).toBeInTheDocument();
    expect(screen.queryByText(/No bookable times on/)).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Try again' }));
    await waitFor(() => expect(screen.getByRole('option', { name: '10:00' })).toBeInTheDocument());
    expect(screen.queryByText("We couldn't check coach availability")).not.toBeInTheDocument();
  });

  it('does not say the coach is busy when another meeting on the learner calendar blocks the time', async () => {
    const otherMeeting = { ...review, id: 'other-1', eventKey: 'other-1', status: 'scheduled',
      scheduledDate: '2027-03-01', scheduledTime: '09:00' };
    mocks.fetchLearnerCalendarEvents.mockResolvedValue({ learner: { kind: 'commercial', id: 1 },
      events: [review, otherMeeting], bookingCalendar: rules });
    mocks.fetchReviewSlots.mockResolvedValue(['09:00']);
    renderDialog();
    expect(await screen.findByText('No bookable times on Mon, 1 Mar 2027')).toBeInTheDocument();
    expect(screen.getByText(/No times fit both your calendar and your coach’s availability/)).toBeInTheDocument();
    expect(screen.queryByText(/Your coach has no free times/)).not.toBeInTheDocument();
  });

  it('drops nearby suggestions when the learner changes date during the search', async () => {
    let resolveNearby!: (times: string[]) => void;
    const pendingNearby = new Promise<string[]>(resolve => { resolveNearby = resolve; });
    mocks.fetchReviewSlots.mockImplementation((_kind: string, _id: string, date: string) =>
      date === '2027-03-02' ? pendingNearby : Promise.resolve([]));
    renderDialog();
    await screen.findByText('No bookable times on Mon, 1 Mar 2027');
    await userEvent.click(screen.getByRole('button', { name: 'Find nearby dates' }));
    await waitFor(() => expect(mocks.fetchReviewSlots).toHaveBeenCalledWith('commercial', '1', '2027-03-02', 60, expect.anything()));
    const nearbySignal = mocks.fetchReviewSlots.mock.calls.find((call: unknown[]) => call[2] === '2027-03-02')?.[4].signal as AbortSignal;
    fireEvent.change(screen.getByLabelText('Day'), { target: { value: '2027-03-03' } });
    await waitFor(() => expect(nearbySignal.aborted).toBe(true));
    resolveNearby(['10:00']);
    expect(await screen.findByText('No bookable times on Wed, 3 Mar 2027')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Tue, 2 Mar 2027' })).not.toBeInTheDocument();
  });

  it('books the selected Aptem Gateway Review through the review booking service', async () => {
    const gateway: LearnerCalendarEvent = {
      ...review, id: 'imported-review:gateway', eventKey: 'imported-review:gateway',
      title: 'Gateway Review', source: 'progress-review', reviewSource: 'aptem', reviewId: '42',
      importedReview: { id: '42', type: 'Gateway Review', modernVisibility: 'current' } as ImportedReview,
    };
    const saved = { ...gateway, calendarEventKey: gateway.eventKey, status: 'scheduled' };
    mocks.fetchLearnerCalendarEvents.mockResolvedValue({ events: [gateway], bookingCalendar: rules });
    mocks.fetchReviewSlots.mockResolvedValue(['09:00']);
    mocks.bookLearnerCalendarSession.mockResolvedValue({ event: saved });
    const booked = vi.fn();
    render(<MemoryRouter><MeetingBookingDialog session={gateway} title={gateway.title}
      learner={{ kind: 'commercial', id: '1' }} rules={rules} onClose={() => undefined} onBooked={booked} /></MemoryRouter>);

    await screen.findByRole('heading', { name: 'Book Gateway Review' });
    await waitFor(() => expect(screen.getByRole('button', { name: 'Book session' })).toBeEnabled());
    await userEvent.click(screen.getByRole('button', { name: 'Book session' }));
    expect(mocks.bookLearnerCalendarSession).toHaveBeenCalledWith('commercial', '1', expect.objectContaining({
      sessionType: 'progress-review', reviewId: '42', scheduledDate: '2027-03-01', scheduledTime: '09:00',
    }));
    expect(booked).toHaveBeenCalledWith({ event: saved });
  });
});
