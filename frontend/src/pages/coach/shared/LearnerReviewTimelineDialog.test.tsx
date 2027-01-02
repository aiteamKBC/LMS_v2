import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { StrictMode, useState } from 'react';
import { loadCoachingSession, loadSavedCoachingEvidence } from '@/api/coachingRecordings';
import type { CoachCalendarEvent } from './calendarEvents';

const { fetchCoachCalendarEvents, scheduleCoachCalendarEvent, openReviewInstanceForEvent, startMigratedReview, navigate } = vi.hoisted(() => ({
  fetchCoachCalendarEvents: vi.fn(), scheduleCoachCalendarEvent: vi.fn(),
  openReviewInstanceForEvent: vi.fn(), startMigratedReview: vi.fn(), navigate: vi.fn(),
}));
vi.mock('react-router-dom', async importOriginal => ({
  ...(await importOriginal<typeof import('react-router-dom')>()),
  useNavigate: () => navigate,
  useLocation: () => ({ pathname: '/coach/progress-reviews', search: '?filter=all' }),
}));
vi.mock('@/api/reviewInstances', () => ({ openReviewInstanceForEvent, startMigratedReview }));
vi.mock('./calendarEvents', async importOriginal => ({
  ...(await importOriginal<typeof import('./calendarEvents')>()),
  fetchCoachCalendarEvents,
  scheduleCoachCalendarEvent,
}));
vi.mock('./ImportedReviewBookingDialog', () => ({
  default: ({ event: review }: { event: CoachCalendarEvent }) => <div role="dialog" aria-label="Imported review booking">{review.id}</div>,
}));
vi.mock('@/api/coachingRecordings', async importOriginal => ({
  ...(await importOriginal<typeof import('@/api/coachingRecordings')>()),
  loadCoachingSession: vi.fn(), loadSavedCoachingEvidence: vi.fn(),
}));

import { LearnerReviewTimelineDialog } from './LearnerReviewTimelineDialog';
import * as transport from '@/lib/coachFetch';

const realCoachFetch = transport.coachFetch;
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
  it.each([false, true])('links only the selected review when viewing as the coach is %s', async (viewingAsCoach) => {
    const save = vi.spyOn(transport, 'coachFetch').mockResolvedValue(new Response('{}'));
    const onLinked = vi.fn();
    fetchCoachCalendarEvents.mockResolvedValue({ events: [{ ...event('not-scheduled'), learnerId: '7',
      scheduledDate: null, scheduledTime: null }] });
    render(<LearnerReviewTimelineDialog learnerId="7" learnerName="Jamie H (Test)" initialCategory="mcr"
      initialEventId="" viewingAsCoach={viewingAsCoach} onClose={vi.fn()} onEventUpdated={vi.fn()} onLinked={onLinked}
      outlookMeeting={{ id: 'outlook-event', reference: 'signed-occurrence', title: 'Teams meeting', day: '2026-12-16',
        clock: '16:00', endDay: '2026-12-16', endClock: '17:00', allDay: false, cancelled: false,
        startsAt: '', endsAt: '', eventKey: null, category: 'MCM', organizerManaged: true, meetingLink: '' }} />);
    expect(await screen.findByText('Select a review to link the Outlook meeting.')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Link meeting to this review' })).toBeNull();
    await userEvent.click(screen.getByRole('button', { name: /Monthly Coaching Meeting,.*Planned/i }));
    expect(screen.queryByRole('button', { name: 'Book review' })).toBeNull();
    expect(screen.queryByText(/Admin View as is read-only/)).toBeNull();
    await userEvent.click(screen.getByRole('checkbox', { name: 'Use as the official review appointment' }));
    await userEvent.click(await screen.findByRole('button', { name: 'Link meeting to this review' }));
    await waitFor(() => expect(onLinked).toHaveBeenCalledOnce());
    expect(save).toHaveBeenCalledWith('/coach_api/coach/timetable/outlook/link', expect.objectContaining({
      method: 'POST', body: JSON.stringify({ reference: 'signed-occurrence', learnerId: 7, reviewKey: 'mcm-10' }),
    }));
    expect(scheduleCoachCalendarEvent).not.toHaveBeenCalled();
  });
  beforeEach(() => {
    fetchCoachCalendarEvents.mockReset();
    scheduleCoachCalendarEvent.mockReset();
    openReviewInstanceForEvent.mockReset();
    startMigratedReview.mockReset();
    vi.mocked(loadCoachingSession).mockReset();
    vi.mocked(loadSavedCoachingEvidence).mockReset();
    vi.spyOn(transport, 'coachFetch').mockImplementation((url, init) => typeof url === 'string' && url.startsWith('/coach_api/coach/review-meeting-evidence?')
      ? Promise.resolve(Response.json({ link: null })) : realCoachFetch(url, init));
    vi.spyOn(window, 'open').mockReturnValue(null);
    navigate.mockReset();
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

  it('offers an unbooked in-progress Personal Support Plan in Other reviews when linking Outlook', async () => {
    const plan = { ...event('in-progress'), id: 'imported-review:plan', eventKey: 'imported-review:plan',
      learnerId: '7', source: 'progress-review', reviewSource: 'aptem', importedReviewType: 'Personal Support Plan',
      title: 'Personal Support Plan', meetingLink: '', scheduledDate: null, scheduledTime: null };
    fetchCoachCalendarEvents.mockResolvedValue({ events: [plan, { ...plan, id: 'internal', eventKey: 'internal',
      importedReviewType: 'Internal Review', title: 'Internal Review' }] });
    render(<LearnerReviewTimelineDialog learnerId="7" learnerName="Jamie H (Test)" initialCategory="mcr"
      initialEventId="" viewingAsCoach={false} onClose={vi.fn()} onEventUpdated={vi.fn()}
      outlookMeeting={{ id: 'meeting', reference: 'signed', title: 'Support meeting', day: '2026-12-16',
        clock: '11:00', endDay: '2026-12-16', endClock: '11:30', allDay: false, cancelled: false,
        startsAt: '', endsAt: '', eventKey: null, category: 'OTHER', organizerManaged: false, meetingLink: '' }} />);
    await userEvent.click(await screen.findByRole('button', { name: /Other reviews 2/i }));
    await userEvent.click(await screen.findByRole('button', { name: /Personal Support Plan,/i }));
    expect(screen.getByRole('button', { name: 'Link meeting to this review' })).toBeEnabled();
  });

  it('attaches evidence to a completed custom review using its exact key without booking it', async () => {
    const save = vi.spyOn(transport, 'coachFetch').mockResolvedValue(new Response('{}'));
    const onLinked = vi.fn();
    const reviewKey = 'review:7:custom-template:manual:one';
    fetchCoachCalendarEvents.mockResolvedValue({ events: [{ ...event('completed'), learnerId: '7', source: 'review',
      id: reviewKey, eventKey: reviewKey, reviewSource: 'curriculum', reviewTemplateId: 'custom-template', title: 'Custom Review' }] });
    render(<LearnerReviewTimelineDialog learnerId="7" learnerName="Example Learner" initialCategory="review"
      initialEventId="" viewingAsCoach={false} onClose={vi.fn()} onEventUpdated={vi.fn()} onLinked={onLinked}
      outlookMeeting={{ id: 'existing-invite', reference: 'signed-occurrence', title: 'Existing Teams meeting', day: '2024-04-08',
        clock: '10:00', endDay: '2024-04-08', endClock: '11:00', allDay: false, cancelled: false,
        startsAt: '', endsAt: '', eventKey: null, category: 'OTHER', organizerManaged: false, meetingLink: '' }} />);

    await userEvent.click(await screen.findByRole('button', { name: /Custom Review,/i }));
    expect(screen.getByText('Completed', { exact: true })).toBeInTheDocument();
    expect(screen.queryByRole('checkbox', { name: 'Use as the official review appointment' })).toBeNull();
    await userEvent.click(screen.getByRole('button', { name: 'Link meeting to this review' }));
    await waitFor(() => expect(onLinked).toHaveBeenCalledWith('evidence'));
    expect(save).toHaveBeenCalledWith('/coach_api/coach/timetable/outlook/link', expect.objectContaining({
      method: 'POST', body: JSON.stringify({ reference: 'signed-occurrence', learnerId: 7, reviewKey, purpose: 'evidence' }),
    }));
    expect(scheduleCoachCalendarEvent).not.toHaveBeenCalled();
  });

  it.each(['link', 'booking'] as const)('opens saved meeting evidence for a %s from the review timeline', async source => {
    const reviewKey = 'imported-review:historical';
    const eventKey = 'coach-calendar:synthetic';
    const reference = source === 'link' ? 'signed-occurrence' : undefined;
    const evidence = vi.spyOn(transport, 'coachFetch').mockResolvedValue(Response.json({
      link: null, [source]: { eventKey, reference, startsAt: '2024-04-08T09:00:00Z' },
    }));
    vi.mocked(loadCoachingSession).mockResolvedValueOnce({ eventKey, partial: false,
      media: { state: 'ready', readyCount: 1, recordings: [{ id: 'recording', state: 'ready' }] },
      attendance: { state: 'available', reportCount: 1, rows: [{ name: 'Example Learner', status: 'attended', role: 'attendee' }] },
    });
    vi.mocked(loadSavedCoachingEvidence).mockResolvedValueOnce({ state: 'matched', source: 'coaching-session', analyses: [],
      transcript: { source: 'microsoft', durationSeconds: null, updatedAt: null },
    });
    fetchCoachCalendarEvents.mockResolvedValue({ events: [{ ...event('completed'), learnerId: '7',
      id: reviewKey, eventKey: reviewKey, reviewSource: 'aptem' }] });
    render(<LearnerReviewTimelineDialog learnerId="7" learnerName="Example Learner" initialCategory="mcr"
      initialEventId={reviewKey} viewingAsCoach onClose={vi.fn()} onEventUpdated={vi.fn()} />);
    const summary = await screen.findByText(source === 'link' ? /Attached Teams evidence/ : /Booked Teams meeting/);
    expect(summary).toHaveTextContent('10:00 UK time');
    expect(evidence).toHaveBeenCalledWith('/coach_api/coach/review-meeting-evidence?reviewKey=imported-review%3Ahistorical', expect.anything());
    await userEvent.click(summary);
    expect(await screen.findByRole('button', { name: 'Play recording 1' })).toBeVisible();
    expect(screen.getByRole('table', { name: 'Saved meeting attendance' })).toBeVisible();
    await userEvent.click(screen.getByRole('button', { name: 'Transcript' }));
    expect(await screen.findByText('Verified transcript from Microsoft for this meeting.')).toBeVisible();
    expect(loadSavedCoachingEvidence).toHaveBeenCalledExactlyOnceWith(eventKey, expect.any(AbortSignal), reference, source === 'booking');
  });

  it.each([false, true])('links an Outlook meeting to a scheduled Aptem MCM with official appointment selected: %s', async asBooking => {
    const save = vi.spyOn(transport, 'coachFetch').mockResolvedValue(new Response('{}'));
    const onLinked = vi.fn();
    const reviewKey = 'imported-review:scheduled-mcm';
    fetchCoachCalendarEvents.mockResolvedValue({ events: [{ ...event('scheduled'), learnerId: '7',
      id: reviewKey, eventKey: reviewKey, reviewSource: 'aptem', calendarEventKey: null, bookingReserved: false }] });
    render(<LearnerReviewTimelineDialog learnerId="7" learnerName="Example Learner" initialCategory="mcr"
      initialEventId="" viewingAsCoach={false} onClose={vi.fn()} onEventUpdated={vi.fn()} onLinked={onLinked}
      outlookMeeting={{ id: 'existing-invite', reference: 'signed-occurrence', title: 'Existing Teams meeting', day: '2027-01-07',
        clock: '11:00', endDay: '2027-01-07', endClock: '12:00', allDay: false, cancelled: false,
        startsAt: '', endsAt: '', eventKey: null, category: 'MCM', organizerManaged: false, meetingLink: '' }} />);

    await userEvent.click(await screen.findByRole('button', { name: /Monthly Coaching Meeting,/i }));
    expect(screen.getByText(/Aptem lists this review/)).toHaveTextContent('11:00 UK time');
    const booking = screen.getByRole('checkbox', { name: 'Use as the official review appointment' });
    expect(booking).not.toBeChecked();
    if (asBooking) await userEvent.click(booking);
    await userEvent.click(screen.getByRole('button', { name: 'Link meeting to this review' }));
    await waitFor(() => expect(onLinked).toHaveBeenCalledWith(asBooking ? 'booking' : 'evidence'));
    expect(save).toHaveBeenCalledWith('/coach_api/coach/timetable/outlook/link', expect.objectContaining({
      method: 'POST', body: JSON.stringify({ reference: 'signed-occurrence', learnerId: 7, reviewKey,
        ...(asBooking ? {} : { purpose: 'evidence' }) }),
    }));
    expect(scheduleCoachCalendarEvent).not.toHaveBeenCalled();
  });

  it('omits the official appointment option for a review with an active LMS reservation', async () => {
    const reviewKey = 'imported-review:booked-mcm';
    fetchCoachCalendarEvents.mockResolvedValue({ events: [{ ...event('scheduled'), learnerId: '7',
      id: reviewKey, eventKey: reviewKey, reviewSource: 'aptem', calendarEventKey: reviewKey, bookingReserved: true }] });
    render(<LearnerReviewTimelineDialog learnerId="7" learnerName="Example Learner" initialCategory="mcr"
      initialEventId={reviewKey} viewingAsCoach={false} onClose={vi.fn()} onEventUpdated={vi.fn()}
      outlookMeeting={{ id: 'other-invite', reference: 'signed-occurrence', title: 'Other Teams meeting', day: '2027-01-07',
        clock: '11:00', endDay: '2027-01-07', endClock: '12:00', allDay: false, cancelled: false,
        startsAt: '', endsAt: '', eventKey: null, category: 'MCM', organizerManaged: false, meetingLink: '' }} />);

    expect(await screen.findByRole('button', { name: 'Link meeting to this review' })).toBeEnabled();
    expect(screen.queryByRole('checkbox', { name: 'Use as the official review appointment' })).toBeNull();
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
    expect(screen.getByText('LMS booked meeting · UK time')).toBeInTheDocument();
    expect(screen.getByText('7 Jan 2027 · 11:00 · 60 min')).toBeInTheDocument();
    expect(screen.getByText('Booked in January 2027; this review still belongs to the December 2026 plan.')).toBeInTheDocument();
    expect(screen.getByText('Meeting coach: Example Reviewer')).toBeInTheDocument();
    expect(screen.getByText('Meeting sync needs attention: Connection needs retry')).toBeInTheDocument();
    expect(fetchCoachCalendarEvents).toHaveBeenCalledTimes(1);

    await userEvent.click(screen.getByRole('button', { name: 'Refresh' }));
    await waitFor(() => expect(fetchCoachCalendarEvents).toHaveBeenCalledTimes(2));
    expect(await screen.findByRole('button', { name: /Monthly Coaching Meeting, 7 Jan 2027, Attended/ })).toBeInTheDocument();
    expect(screen.getByText('Some planned reviews could not be loaded for this learner. Available meetings are shown.')).toBeInTheDocument();
  });

  it('shows source, booking and completion details for each review category', async () => {
    const importedMcm = { ...event('completed'), id: 'imported-mcm', eventKey: 'imported-mcm',
      reviewSource: 'aptem', aptemReviewId: 'source-mcm', targetDate: '2026-10-29',
      scheduledDate: null, scheduledTime: null, reviewCompletedAt: '2026-11-11',
      reviewerName: 'Original Coach', ownerName: 'Current Coach', syncState: 'pending' };
    const nativeProgress = { ...event('completed'), id: 'native-progress', eventKey: 'native-progress',
      source: 'progress-review', targetDate: '2026-07-01',
      reviewCompletedAt: '2026-07-10T23:30:00Z', ownerName: 'Progress Coach' };
    const otherReview = { ...event('not-scheduled'), id: 'other-review', eventKey: 'other-review',
      source: 'review', title: 'Other Review', targetDate: '2026-12-01',
      scheduledDate: null, scheduledTime: null };
    fetchCoachCalendarEvents.mockResolvedValue({ events: [importedMcm, nativeProgress, otherReview] });
    render(<LearnerReviewTimelineDialog learnerId="learner-1" learnerName="Example Learner"
      initialCategory="mcr" initialEventId="imported-mcm" viewingAsCoach={false}
      onEventUpdated={() => undefined} onClose={() => undefined} />);

    const details = await screen.findByRole('region', { name: 'Selected review details' });
    expect(details).toHaveTextContent('Original target date');
    expect(details).toHaveTextContent('From Aptem');
    expect(details).toHaveTextContent('LMS booked meeting');
    expect(details).toHaveTextContent('No LMS booking recorded');
    expect(details).toHaveTextContent('Review completed');
    expect(details).toHaveTextContent('11 Nov 2026');
    expect(details).toHaveTextContent('Meeting coach: Original Coach');

    await userEvent.click(screen.getByRole('button', { name: /Progress reviews 1/ }));
    expect(details).toHaveTextContent('Planned date');
    expect(details).toHaveTextContent('From LMS');
    expect(details).toHaveTextContent('Review completed');
    expect(details).toHaveTextContent('11 Jul 2026');
    expect(details).toHaveTextContent('Meeting coach: Progress Coach');

    await userEvent.click(screen.getByRole('button', { name: /Other reviews 1/ }));
    expect(details).toHaveTextContent('From LMS');
    expect(details).not.toHaveTextContent('Review completed');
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
    const book = screen.getByRole('button', { name: 'Book review' });
    expect(book).toBeDisabled();
    expect(book).toHaveAccessibleDescription('Admin View as is read-only. The assigned coach can book this review from their own account.');
    await userEvent.click(book);
    expect(screen.queryByRole('dialog', { name: 'Schedule Monthly Coaching Meeting' })).not.toBeInTheDocument();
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

  it.each(['Personal Support Plan', 'Gateway Review'])('offers booking for %s and respects read-only view-as', async reviewType => {
    const supported = { ...event('not-scheduled'), id: 'supported-review', eventKey: undefined,
      source: 'progress-review', type: 'review', reviewSource: 'aptem', aptemReviewId: 'source-supported',
      title: reviewType, importedReviewType: reviewType,
      scheduledDate: '2027-01-29', scheduledTime: '09:00' };
    const unsupported = { ...supported, id: 'other-plan', aptemReviewId: 'source-other',
      title: 'Internal Review', importedReviewType: 'Internal Review' };
    fetchCoachCalendarEvents.mockResolvedValue({ events: [supported, unsupported] });
    const { rerender } = render(<LearnerReviewTimelineDialog learnerId="learner-1" learnerName="Example Learner"
      initialCategory="review" initialEventId="supported-review" viewingAsCoach={false}
      onEventUpdated={() => undefined} onClose={() => undefined} />);

    await screen.findByText('No LMS booking recorded');
    await userEvent.click(screen.getByRole('button', { name: 'Book review' }));
    expect(screen.getByRole('dialog', { name: 'Imported review booking' })).toHaveTextContent('supported-review');
    await userEvent.click(screen.getByRole('button', { name: /Internal Review/ }));
    expect(screen.queryByRole('button', { name: 'Book review' })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: new RegExp(reviewType) }));
    rerender(<LearnerReviewTimelineDialog learnerId="learner-1" learnerName="Example Learner"
      initialCategory="review" initialEventId="supported-review" viewingAsCoach={true}
      onEventUpdated={() => undefined} onClose={() => undefined} />);
    expect(screen.getByRole('button', { name: 'Book review' })).toBeDisabled();
  });

  it('offers the first booking for an in-progress imported Progress Review without an LMS meeting', async () => {
    const imported = { ...event('in-progress'), id: 'imported-review:active-pr',
      eventKey: 'imported-review:active-pr', source: 'progress-review' as const,
      type: 'review' as const, reviewSource: 'aptem' as const, aptemReviewId: 'active-pr',
      importedReviewType: 'Progress Review', scheduledDate: undefined, scheduledTime: undefined,
      meetingLink: undefined, graphWebLink: undefined };
    fetchCoachCalendarEvents.mockResolvedValue({ events: [imported] });
    render(<LearnerReviewTimelineDialog learnerId="learner-1" learnerName="Example Learner"
      initialCategory="progress-review" initialEventId={imported.id} viewingAsCoach={false}
      onEventUpdated={() => undefined} onClose={() => undefined} />);

    await screen.findByText('No LMS booking recorded');
    await userEvent.click(screen.getByRole('button', { name: 'Book review' }));
    expect(screen.getByRole('dialog', { name: 'Imported review booking' })).toHaveTextContent(imported.id);
  });

  it('shows an unlinked Aptem support plan as in progress and offers its first booking to the coach', async () => {
    const supportPlan = { ...event('in-progress'), id: 'imported-review:support',
      eventKey: 'imported-review:support', source: 'progress-review' as const, type: 'review' as const,
      reviewSource: 'aptem' as const, aptemReviewId: 'support', importedReviewType: 'Personal Support Plan',
      scheduledDate: undefined, scheduledTime: undefined, meetingLink: undefined, graphWebLink: undefined };
    fetchCoachCalendarEvents.mockResolvedValue({ events: [supportPlan] });
    const { rerender } = render(<LearnerReviewTimelineDialog learnerId="learner-1" learnerName="Example Learner"
      initialCategory="review" initialEventId={supportPlan.id} viewingAsCoach={false}
      onEventUpdated={() => undefined} onClose={() => undefined} />);

    expect(await screen.findByText('Imported from Aptem. No confirmed Teams meeting link is available for this Personal Support Plan.')).toBeInTheDocument();
    expect(screen.getByText('No LMS booking recorded')).toBeInTheDocument();
    expect(screen.getAllByText('In Progress').length).toBeGreaterThan(0);
    await userEvent.click(screen.getByRole('button', { name: 'Book review' }));
    expect(screen.getByRole('dialog', { name: 'Imported review booking' })).toHaveTextContent(supportPlan.id);

    rerender(<LearnerReviewTimelineDialog learnerId="learner-1" learnerName="Example Learner"
      initialCategory="review" initialEventId={supportPlan.id} viewingAsCoach={true}
      onEventUpdated={() => undefined} onClose={() => undefined} />);
    expect(screen.getByRole('button', { name: 'Book review' })).toBeDisabled();
  });

  it('does not offer another booking for an in-progress support plan with a Teams link', async () => {
    const supportPlan = { ...event('in-progress'), id: 'imported-review:support',
      eventKey: 'imported-review:support', source: 'progress-review' as const, type: 'review' as const,
      reviewSource: 'aptem' as const, aptemReviewId: 'support', importedReviewType: 'Personal Support Plan',
      meetingLink: 'https://example.invalid/meeting' };
    fetchCoachCalendarEvents.mockResolvedValue({ events: [supportPlan] });
    render(<LearnerReviewTimelineDialog learnerId="learner-1" learnerName="Example Learner"
      initialCategory="review" initialEventId={supportPlan.id} viewingAsCoach={false}
      onEventUpdated={() => undefined} onClose={() => undefined} />);

    await screen.findByRole('button', { name: 'View details' });
    expect(screen.queryByText('Imported from Aptem. No confirmed Teams meeting link is available for this Personal Support Plan.')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Book review' })).not.toBeInTheDocument();
  });

  it.each([
    ['mcr', 'mcr', '/coach/meetings'],
    ['progress-review', 'progress-review', '/coach/progress-reviews'],
    ['review', 'review', '/coach/reviews'],
  ] as const)('opens details and an existing form from the %s timeline', async (category, source, detailPath) => {
    const selected = { ...event('awaiting-signature'), id: 'selected-review', eventKey: 'selected-review',
      source, type: 'review', reviewInstanceId: 'saved-instance' };
    fetchCoachCalendarEvents.mockResolvedValue({ events: [selected] });
    render(<LearnerReviewTimelineDialog learnerId="learner-1" learnerName="Example Learner"
      initialCategory={category} initialEventId="selected-review" viewingAsCoach={false}
      onEventUpdated={() => undefined} onClose={() => undefined} />);

    await userEvent.click(await screen.findByRole('button', { name: 'View details' }));
    expect(navigate).toHaveBeenCalledWith(`${detailPath}/selected-review`, {
      state: { returnTo: '/coach/progress-reviews?filter=all' },
    });
    await userEvent.click(screen.getByRole('button', { name: 'View form' }));
    expect(navigate).toHaveBeenCalledWith('/coach/review-instances/saved-instance', {
      state: { event: { learner: null, programme: null }, returnTo: '/coach/progress-reviews?filter=all' },
    });
    expect(openReviewInstanceForEvent).not.toHaveBeenCalled();
  });

  it('opens an imported Personal Support Plan through review details even when its calendar source is progress-review', async () => {
    const supportPlan = { ...event('in-progress'), id: 'imported-review:support',
      eventKey: 'imported-review:support', source: 'progress-review' as const, type: 'review' as const,
      reviewSource: 'aptem' as const, aptemReviewId: 'support', importedReviewType: 'Personal Support Plan',
      scheduledDate: undefined, scheduledTime: undefined };
    fetchCoachCalendarEvents.mockResolvedValue({ events: [supportPlan] });
    render(<LearnerReviewTimelineDialog learnerId="learner-1" learnerName="Example Learner"
      initialCategory="review" initialEventId={supportPlan.id} viewingAsCoach={false}
      onEventUpdated={() => undefined} onClose={() => undefined} />);

    await userEvent.click(await screen.findByRole('button', { name: 'View details' }));
    expect(navigate).toHaveBeenCalledWith('/coach/reviews/imported-review%3Asupport', {
      state: { returnTo: '/coach/progress-reviews?filter=all' },
    });
  });

  it('opens the selected imported review form even while awaiting signatures', async () => {
    const imported = { ...event('awaiting-signature'), id: 'imported-review:source-2',
      eventKey: 'imported-review:source-2', formEventKey: 'imported-review:source-2',
      reviewSource: 'aptem' as const, aptemReviewId: 'source-2', source: 'progress-review' as const,
      reviewInstanceId: undefined, title: 'Progress Review' };
    fetchCoachCalendarEvents.mockResolvedValue({ events: [imported] });
    render(<LearnerReviewTimelineDialog learnerId="learner-1" learnerName="Example Learner"
      initialCategory="progress-review" initialEventId="imported-review:source-2" viewingAsCoach={false}
      onEventUpdated={() => undefined} onClose={() => undefined} />);

    await userEvent.click(await screen.findByRole('button', { name: 'View form' }));
    expect(navigate).toHaveBeenCalledWith('/coach/review-instances/imported-review%3Asource-2', expect.any(Object));
    expect(openReviewInstanceForEvent).not.toHaveBeenCalled();
  });

  it('resolves an eligible native form and reports a failure without leaving the timeline', async () => {
    const native = { ...event('scheduled'), id: 'native-pr', eventKey: 'native-pr',
      source: 'progress-review' as const, reviewTemplateId: 'template-1' };
    fetchCoachCalendarEvents.mockResolvedValue({ events: [native] });
    openReviewInstanceForEvent.mockRejectedValueOnce(new Error('Form temporarily unavailable'))
      .mockResolvedValueOnce({ instanceId: 'new-instance' });
    render(<LearnerReviewTimelineDialog learnerId="learner-1" learnerName="Example Learner"
      initialCategory="progress-review" initialEventId="native-pr" viewingAsCoach={false}
      onEventUpdated={() => undefined} onClose={() => undefined} />);

    await userEvent.click(await screen.findByRole('button', { name: 'View form' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Form temporarily unavailable');
    expect(navigate).not.toHaveBeenCalled();
    await userEvent.click(screen.getByRole('button', { name: 'View form' }));
    await waitFor(() => expect(navigate).toHaveBeenCalledWith('/coach/review-instances/new-instance', expect.any(Object)));
    expect(openReviewInstanceForEvent).toHaveBeenCalledTimes(2);
  });

  it.each(['mcr', 'progress-review', 'review'] as const)('joins the selected booked %s directly, including future bookings', async category => {
    const booked = { ...event('scheduled'), source: category, meetingLink: 'https://teams.microsoft.com/l/meetup-join/example',
      scheduledDate: '2099-01-07' };
    fetchCoachCalendarEvents.mockResolvedValue({ events: [booked] });
    render(<LearnerReviewTimelineDialog learnerId="learner-1" learnerName="Example Learner"
      initialCategory={category} initialEventId={booked.id} viewingAsCoach={false}
      onEventUpdated={() => undefined} onClose={() => undefined} />);

    await userEvent.click(await screen.findByRole('button', { name: 'Join Teams' }));
    expect(window.open).toHaveBeenCalledWith(booked.meetingLink, '_blank', 'noopener,noreferrer');
    expect(startMigratedReview).not.toHaveBeenCalled();
    expect(openReviewInstanceForEvent).not.toHaveBeenCalled();
    expect(navigate).not.toHaveBeenCalled();
    expect(screen.getByRole('dialog', { name: 'Review timeline for Example Learner' })).toBeInTheDocument();
  });

  it.each(['not-scheduled', 'completed', 'cancelled', 'awaiting-signature', 'missing-link'] as const)(
    'does not offer Join Teams for %s reviews', async state => {
      const review = { ...event(state === 'missing-link' ? 'scheduled' : state),
        meetingLink: state === 'missing-link' ? undefined : 'https://teams.microsoft.com/l/meetup-join/example' };
      fetchCoachCalendarEvents.mockResolvedValue({ events: [review] });
      render(<LearnerReviewTimelineDialog learnerId="learner-1" learnerName="Example Learner"
        initialCategory="mcr" initialEventId={review.id} viewingAsCoach={false}
        onEventUpdated={() => undefined} onClose={() => undefined} />);

      await screen.findByRole('region', { name: 'Selected review details' });
      expect(screen.queryByRole('button', { name: 'Join Teams' })).not.toBeInTheDocument();
      expect(window.open).not.toHaveBeenCalled();
    },
  );

  it('opens Teams immediately, reports a failed review start, and updates only the joined review on retry', async () => {
    const imported = { ...event('scheduled'), id: 'imported-review:example', eventKey: 'imported-review:example',
      calendarEventKey: 'calendar-example', reviewSource: 'aptem',
      meetingLink: 'https://teams.microsoft.com/l/meetup-join/example' };
    const other = { ...event('scheduled'), id: 'other-review', eventKey: 'other-review', title: 'Other meeting' };
    fetchCoachCalendarEvents.mockResolvedValue({ events: [imported, other] });
    let rejectStart!: (error: Error) => void;
    startMigratedReview.mockImplementationOnce(() => new Promise((_, reject) => { rejectStart = reject; }))
      .mockResolvedValueOnce({ localStatus: 'in-progress', instance: { status: 'in-progress' } });
    const onEventUpdated = vi.fn();
    render(<LearnerReviewTimelineDialog learnerId="learner-1" learnerName="Example Learner"
      initialCategory="mcr" initialEventId={imported.id} viewingAsCoach={false}
      onEventUpdated={onEventUpdated} onClose={() => undefined} />);

    await userEvent.click(await screen.findByRole('button', { name: 'Join Teams' }));
    expect(window.open).toHaveBeenCalledWith(imported.meetingLink, '_blank', 'noopener,noreferrer');
    expect(startMigratedReview).toHaveBeenCalledWith(imported.eventKey, {
      calendarEventKey: imported.calendarEventKey, meetingLink: imported.meetingLink,
      scheduledDate: imported.scheduledDate, scheduledTime: imported.scheduledTime,
    });
    expect(onEventUpdated).not.toHaveBeenCalled();
    rejectStart(new Error('Connection unavailable'));
    expect(await screen.findByRole('alert')).toHaveTextContent('Teams opened, but the Review could not be started. Connection unavailable');
    await userEvent.click(screen.getByRole('button', { name: 'Join Teams' }));
    await waitFor(() => expect(onEventUpdated).toHaveBeenCalledWith({ ...imported, status: 'in-progress' }));
    expect(screen.getByRole('region', { name: 'Selected review details' })).toHaveTextContent('In Progress');
    // The public family is the title; the genuine topic still identifies this other meeting.
    expect(screen.getByRole('button', { name: 'Monthly Coaching Meeting, Other meeting, 7 Jan 2027, Scheduled' })).toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('opens the existing link in admin view-as without starting the imported review', async () => {
    const imported = { ...event('scheduled'), id: 'imported-review:example', eventKey: 'imported-review:example',
      calendarEventKey: 'calendar-example', reviewSource: 'aptem',
      graphWebLink: 'https://teams.microsoft.com/l/meetup-join/example' };
    fetchCoachCalendarEvents.mockResolvedValue({ events: [imported] });
    const onEventUpdated = vi.fn();
    render(<LearnerReviewTimelineDialog learnerId="learner-1" learnerName="Example Learner"
      initialCategory="mcr" initialEventId={imported.id} viewingAsCoach
      onEventUpdated={onEventUpdated} onClose={() => undefined} />);

    await userEvent.click(await screen.findByRole('button', { name: 'Join Teams' }));
    expect(window.open).toHaveBeenCalledWith(imported.graphWebLink, '_blank', 'noopener,noreferrer');
    expect(startMigratedReview).not.toHaveBeenCalled();
    expect(onEventUpdated).not.toHaveBeenCalled();
    expect(screen.getByRole('alert')).toHaveTextContent('cannot be started while viewing as another Coach');
  });

  it('shows details but does not create a form during admin view-as', async () => {
    fetchCoachCalendarEvents.mockResolvedValue({ events: [event('scheduled')] });
    render(<LearnerReviewTimelineDialog learnerId="learner-1" learnerName="Example Learner"
      initialCategory="mcr" initialEventId="mcm-10" viewingAsCoach
      onEventUpdated={() => undefined} onClose={() => undefined} />);

    expect(await screen.findByRole('button', { name: 'View details' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'View form' })).not.toBeInTheDocument();
    expect(openReviewInstanceForEvent).not.toHaveBeenCalled();
  });

  it('opens an existing saved form during admin view-as', async () => {
    const saved = { ...event('awaiting-signature'), bookingOnly: true, reviewInstanceId: 'saved-instance' };
    fetchCoachCalendarEvents.mockResolvedValue({ events: [saved] });
    render(<LearnerReviewTimelineDialog learnerId="learner-1" learnerName="Example Learner"
      initialCategory="mcr" initialEventId="mcm-10" viewingAsCoach
      onEventUpdated={() => undefined} onClose={() => undefined} />);

    await userEvent.click(await screen.findByRole('button', { name: 'View form' }));
    expect(navigate).toHaveBeenCalledWith('/coach/review-instances/saved-instance', expect.any(Object));
    expect(openReviewInstanceForEvent).not.toHaveBeenCalled();
  });
});
