import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { StrictMode, useState } from 'react';
import type { CoachCalendarEvent } from './calendarEvents';

const { fetchCoachCalendarEvents, scheduleCoachCalendarEvent } = vi.hoisted(() => ({
  fetchCoachCalendarEvents: vi.fn(), scheduleCoachCalendarEvent: vi.fn(),
}));
vi.mock('./calendarEvents', async importOriginal => ({
  ...(await importOriginal<typeof import('./calendarEvents')>()),
  fetchCoachCalendarEvents,
  scheduleCoachCalendarEvent,
}));
vi.mock('./ImportedReviewBookingDialog', () => ({
  default: ({ event: review }: { event: CoachCalendarEvent }) => <div role="dialog" aria-label="Imported review booking">{review.id}</div>,
}));

import { LearnerReviewTimelineDialog } from './LearnerReviewTimelineDialog';

const originalShowModal = Object.getOwnPropertyDescriptor(HTMLDialogElement.prototype, 'showModal');
const originalClose = Object.getOwnPropertyDescriptor(HTMLDialogElement.prototype, 'close');
const originalScrollTo = Object.getOwnPropertyDescriptor(HTMLElement.prototype, 'scrollTo');

function restorePrototypeMethod(prototype: object, name: string, original?: PropertyDescriptor) {
  if (original) Object.defineProperty(prototype, name, original);
  else Reflect.deleteProperty(prototype, name);
}

function event(status: CoachCalendarEvent['status']): CoachCalendarEvent {
  return { id: 'mcm-10', eventKey: 'mcm-10', learnerId: 'learner-1', source: 'mcr', type: 'coaching',
    title: 'Monthly Coaching Meeting', status, targetDate: '2026-12-28', scheduledDate: '2027-01-07',
    scheduledTime: '11:00', occurrenceNumber: 10 };
}

function ActionHarness() {
  const [open, setOpen] = useState(false);
  return <div data-testid="coach-page-content">
    <button type="button">View form</button>
    <button type="button" aria-label="View review timeline for Example Learner" onClick={() => setOpen(true)}>Review timeline</button>
    {open && <LearnerReviewTimelineDialog learnerId="learner-1" learnerName="Example Learner"
      initialCategory="mcr" initialEventId="mcm-10" viewingAsCoach={false}
      onEventUpdated={() => undefined} onClose={() => setOpen(false)} />}
  </div>;
}

describe('coach review timeline dialog', () => {
  beforeEach(() => {
    fetchCoachCalendarEvents.mockReset();
    scheduleCoachCalendarEvent.mockReset();
    vi.stubGlobal('ResizeObserver', undefined);
    Object.defineProperty(HTMLDialogElement.prototype, 'showModal', { configurable: true, value: function (this: HTMLDialogElement) { this.open = true; } });
    Object.defineProperty(HTMLDialogElement.prototype, 'close', { configurable: true, value: function (this: HTMLDialogElement) {
      this.open = false;
      queueMicrotask(() => this.dispatchEvent(new Event('close')));
    } });
    Object.defineProperty(HTMLElement.prototype, 'scrollTo', { configurable: true, value: vi.fn() });
  });
  afterEach(() => {
    cleanup();
    restorePrototypeMethod(HTMLDialogElement.prototype, 'showModal', originalShowModal);
    restorePrototypeMethod(HTMLDialogElement.prototype, 'close', originalClose);
    restorePrototypeMethod(HTMLElement.prototype, 'scrollTo', originalScrollTo);
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it('loads current reviews when opened and again when refreshed', async () => {
    fetchCoachCalendarEvents.mockResolvedValueOnce({ events: [{ ...event('scheduled'), durationMinutes: 60,
      reviewerName: 'Example Reviewer', syncWarning: 'Connection needs retry' }] })
      .mockResolvedValueOnce({ events: [event('completed')], reviewGenerationIssues: [
        { learnerId: 'learner-1', code: 'aptem_reviews_unavailable' },
      ] });
    render(<LearnerReviewTimelineDialog learnerId="learner-1" learnerName="Example Learner"
      initialCategory="mcr" initialEventId="mcm-10" viewingAsCoach={false}
      onEventUpdated={() => undefined} onClose={() => undefined} />);

    expect(await screen.findByText('December 2026')).toBeInTheDocument();
    expect(screen.getByText('28 Dec 2026')).toBeInTheDocument();
    expect(screen.getByText('7 Jan 2027 · 11:00 · 60 min')).toBeInTheDocument();
    expect(screen.getByText('Booked in January 2027; this review still belongs to the December 2026 plan.')).toBeInTheDocument();
    expect(screen.getByText('Reviewer: Example Reviewer')).toBeInTheDocument();
    expect(screen.getByText('Meeting sync needs attention: Connection needs retry')).toBeInTheDocument();
    expect(fetchCoachCalendarEvents).toHaveBeenCalledTimes(1);

    await userEvent.click(screen.getByRole('button', { name: 'Refresh' }));
    await waitFor(() => expect(fetchCoachCalendarEvents).toHaveBeenCalledTimes(2));
    expect(await screen.findByRole('button', { name: /Monthly Coaching Meeting, 7 Jan 2027, Attended/ })).toBeInTheDocument();
    expect(screen.getByText('Some planned reviews could not be loaded for this learner. Available meetings are shown.')).toBeInTheDocument();
  });

  it('opens as a pop-up from the visible row button and returns focus when closed', async () => {
    fetchCoachCalendarEvents.mockResolvedValue({ events: [event('scheduled')] });
    render(<StrictMode><ActionHarness /></StrictMode>);
    const trigger = screen.getByRole('button', { name: 'View review timeline for Example Learner' });
    await userEvent.click(trigger);

    const dialog = await screen.findByRole('dialog', { name: 'Review timeline for Example Learner' });
    await new Promise(resolve => setTimeout(resolve, 20));
    expect(dialog).toHaveProperty('open', true);
    expect(dialog.parentElement).toBe(document.body);
    expect(screen.getByTestId('coach-page-content')).not.toContainElement(dialog);
    await userEvent.click(screen.getByRole('button', { name: 'Close review timeline' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(trigger).toHaveFocus();
  });

  it('updates the selected details and brings them into the visible dialog area', async () => {
    const first = { ...event('not-scheduled'), scheduledDate: undefined, scheduledTime: undefined };
    const second = { ...first, id: 'mcm-11', eventKey: 'mcm-11', occurrenceNumber: 11, targetDate: '2027-01-28' };
    fetchCoachCalendarEvents.mockResolvedValue({ events: [first, second] });
    render(<LearnerReviewTimelineDialog learnerId="learner-1" learnerName="Example Learner"
      initialCategory="mcr" initialEventId="mcm-10" viewingAsCoach={false}
      onEventUpdated={() => undefined} onClose={() => undefined} />);

    await screen.findByText('December 2026');
    const details = screen.getByRole('region', { name: 'Selected review details' });
    const body = details.parentElement as HTMLElement;
    vi.spyOn(body, 'getBoundingClientRect').mockReturnValue({ top: 100, bottom: 500 } as DOMRect);
    vi.spyOn(details, 'getBoundingClientRect').mockReturnValue({ top: 600, bottom: 700 } as DOMRect);
    vi.spyOn(window, 'requestAnimationFrame').mockImplementation(callback => { callback(0); return 1; });

    await userEvent.click(screen.getByRole('button', { name: 'Monthly Coaching Meeting, 28 Jan 2027, Planned' }));
    expect(screen.getByRole('region', { name: 'Selected review details' })).toHaveTextContent('January 2027');
    expect(screen.getByText('Next step: choose a date and time for this review.')).toBeInTheDocument();
    expect(body.scrollTo).toHaveBeenCalledWith({ top: 212, behavior: 'smooth' });
  });

  it('books the selected planned review in a second dialog and refreshes the timeline', async () => {
    const planned = { ...event('not-scheduled'), scheduledDate: undefined, scheduledTime: undefined };
    const booked = { ...planned, status: 'scheduled' as const, scheduledDate: '2027-01-07', scheduledTime: '10:30' };
    fetchCoachCalendarEvents.mockResolvedValueOnce({ events: [planned] }).mockResolvedValueOnce({ events: [booked] });
    scheduleCoachCalendarEvent.mockResolvedValue({ event: booked });
    const onEventUpdated = vi.fn();
    render(<LearnerReviewTimelineDialog learnerId="learner-1" learnerName="Example Learner"
      initialCategory="mcr" initialEventId="mcm-10" viewingAsCoach={false}
      onEventUpdated={onEventUpdated} onClose={() => undefined} />);

    await screen.findByText('Not booked');
    await userEvent.click(screen.getByRole('button', { name: 'Book review' }));
    expect(screen.getByRole('dialog', { name: 'Schedule Monthly Coaching Meeting' })).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText(/Time.*UK time/), { target: { value: '10:30' } });
    await userEvent.click(screen.getByRole('button', { name: 'Confirm booking' }));

    await waitFor(() => expect(scheduleCoachCalendarEvent).toHaveBeenCalledWith(planned, {
      date: '2026-12-28', time: '10:30', durationMinutes: 60,
    }));
    await waitFor(() => expect(onEventUpdated).toHaveBeenCalledWith(booked, undefined));
    expect(await screen.findByText('7 Jan 2027 · 10:30')).toBeInTheDocument();
    expect(fetchCoachCalendarEvents).toHaveBeenCalledTimes(2);
  });

  it('explains why a planned MCM cannot be booked in admin View as', async () => {
    const planned = { ...event('not-scheduled'), scheduledDate: undefined, scheduledTime: undefined };
    fetchCoachCalendarEvents.mockResolvedValue({ events: [planned] });
    render(<LearnerReviewTimelineDialog learnerId="learner-1" learnerName="Example Learner"
      initialCategory="mcr" initialEventId="mcm-10" viewingAsCoach
      onEventUpdated={() => undefined} onClose={() => undefined} />);

    await screen.findByText('Not booked');
    expect(screen.getByRole('note')).toHaveTextContent('Admin View as is read-only. The assigned coach can book this review from their own account.');
    expect(screen.queryByRole('button', { name: 'Book review' })).not.toBeInTheDocument();
  });

  it('books the Progress Review selected after switching tabs from an MCM', async () => {
    const mcm = { ...event('not-scheduled'), scheduledDate: undefined, scheduledTime: undefined };
    const progress = { ...mcm, id: 'progress-2', eventKey: 'progress-2', source: 'progress-review',
      type: 'review', reviewTypeCode: 'progress_review', title: 'Progress Review', targetDate: '2027-02-20' };
    fetchCoachCalendarEvents.mockResolvedValue({ events: [mcm, progress] });
    scheduleCoachCalendarEvent.mockResolvedValue({ event: { ...progress, status: 'scheduled' } });
    render(<LearnerReviewTimelineDialog learnerId="learner-1" learnerName="Example Learner"
      initialCategory="mcr" initialEventId="mcm-10" viewingAsCoach={false}
      onEventUpdated={() => undefined} onClose={() => undefined} />);

    await screen.findByText('Not booked');
    await userEvent.click(screen.getByRole('button', { name: /Progress reviews 1/ }));
    await userEvent.click(screen.getByRole('button', { name: 'Book review' }));
    expect(screen.getByRole('dialog', { name: 'Schedule Progress Review' })).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Confirm booking' }));
    await waitFor(() => expect(scheduleCoachCalendarEvent).toHaveBeenCalledWith(progress, {
      date: '2027-02-20', time: '09:00', durationMinutes: 60,
    }));
  });

  it('routes a bookable native Other Review to the existing calendar booking dialog', async () => {
    const other = { ...event('not-scheduled'), id: 'other-1', eventKey: 'other-1', source: 'review',
      type: 'review', reviewTypeCode: 'support_review', title: 'Support Review', targetDate: '2027-03-10',
      scheduledDate: undefined, scheduledTime: undefined };
    fetchCoachCalendarEvents.mockResolvedValue({ events: [other] });
    scheduleCoachCalendarEvent.mockResolvedValue({ event: { ...other, status: 'scheduled' } });
    render(<LearnerReviewTimelineDialog learnerId="learner-1" learnerName="Example Learner"
      initialCategory="review" initialEventId="other-1" viewingAsCoach={false}
      onEventUpdated={() => undefined} onClose={() => undefined} />);

    await screen.findByText('Not booked');
    await userEvent.click(screen.getByRole('button', { name: 'Book review' }));
    expect(screen.getByRole('dialog', { name: 'Schedule Review' })).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Confirm booking' }));
    await waitFor(() => expect(scheduleCoachCalendarEvent).toHaveBeenCalledWith(other, {
      date: '2027-03-10', time: '09:00', durationMinutes: 60,
    }));
  });

  it('offers booking for supported imported reviews only and respects read-only view-as', async () => {
    const supported = { ...event('not-scheduled'), id: 'support-plan', eventKey: undefined,
      source: 'review', type: 'review', reviewSource: 'aptem', aptemReviewId: 'source-support',
      title: 'Personal Support Plan', importedReviewType: 'Personal Support Plan',
      scheduledDate: '2027-01-29', scheduledTime: '09:00' };
    const unsupported = { ...supported, id: 'other-plan', aptemReviewId: 'source-other',
      title: 'Internal Review', importedReviewType: 'Internal Review' };
    fetchCoachCalendarEvents.mockResolvedValue({ events: [supported, unsupported] });
    const { rerender } = render(<LearnerReviewTimelineDialog learnerId="learner-1" learnerName="Example Learner"
      initialCategory="review" initialEventId="support-plan" viewingAsCoach={false}
      onEventUpdated={() => undefined} onClose={() => undefined} />);

    await screen.findByText('Not booked');
    await userEvent.click(screen.getByRole('button', { name: 'Book review' }));
    expect(screen.getByRole('dialog', { name: 'Imported review booking' })).toHaveTextContent('support-plan');
    await userEvent.click(screen.getByRole('button', { name: /Internal Review/ }));
    expect(screen.queryByRole('button', { name: 'Book review' })).not.toBeInTheDocument();
    rerender(<LearnerReviewTimelineDialog learnerId="learner-1" learnerName="Example Learner"
      initialCategory="review" initialEventId="support-plan" viewingAsCoach={true}
      onEventUpdated={() => undefined} onClose={() => undefined} />);
    expect(screen.queryByRole('button', { name: 'Book review' })).not.toBeInTheDocument();
  });
});
