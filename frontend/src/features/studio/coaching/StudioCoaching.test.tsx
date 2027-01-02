import { invalidateLearnerCalendarReads } from '@/api/learnerRead';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { fetchLearnerCalendarEvents, fetchReviewSlots, bookLearnerCalendarSession, rescheduleLearnerCalendarSession } from '@/api/learnerCalendar';
import { fetchLearnerReviewSessions } from '@/api/reviewSessions';
import { StudioCoachingProvider } from './StudioCoachingProvider';
import { StudioCoachingSection } from './StudioCoachingSection';
import { StudioCoachingDropdown } from './StudioCoachingDropdown';
import { StudioWeeklyActions } from '../lovable/StudioWeeklyActions';
import { useStudioCoaching } from './context';
import { calendar, meeting } from '../reminders/fixtures';

const auth = vi.hoisted(() => ({ account: { id: 1, role: 'learner', subjectId: 125, learnerType: 'commercial' } }));
vi.mock('@/hooks/useAuth', () => ({ useAuth: () => ({ auth }) }));
vi.mock('@/api/learnerCalendar', async original => ({ ...await original<typeof import('@/api/learnerCalendar')>(),
  fetchLearnerCalendarEvents: vi.fn(), fetchReviewSlots: vi.fn(), bookLearnerCalendarSession: vi.fn(), rescheduleLearnerCalendarSession: vi.fn(),
  fetchCalendarConnections: vi.fn(async () => ({ connections: [] })),
}));
vi.mock('@/api/reviewSessions', () => ({ fetchLearnerReviewSessions: vi.fn() }));

const rules = { division: 'england-and-wales' as const, today: '2026-12-08', coveredYears: [2026, 2027], bankHolidays: [] };
beforeAll(async () => { await import('@/pages/learner/reviews/MeetingBookingDialog'); });
function data() { return { ...calendar(), bookingCalendar: rules, events: [meeting({ status: 'not-scheduled', scheduledDate: null, scheduledTime: null, coachEmail: 'coach@example.test' })] }; }
function Load() { const coaching = useStudioCoaching(); return <button onClick={coaching?.requestLoad}>Primary content settled</button>; }
function view(path = '/studio', dropdown = false, weeklyActions = false) { return render(<MemoryRouter initialEntries={[path]}><Routes><Route path="/studio/*" element={<StudioCoachingProvider><Load />{weeklyActions ? <StudioWeeklyActions /> : dropdown ? <StudioCoachingDropdown /> : <StudioCoachingSection />}</StudioCoachingProvider>} /><Route path="/studio/:kind/:learnerId/*" element={<StudioCoachingProvider><Load /><StudioCoachingSection /></StudioCoachingProvider>} /></Routes></MemoryRouter>); }
beforeEach(() => {
  vi.clearAllMocks(); vi.useFakeTimers({ toFake: ['Date'] }); vi.setSystemTime(new Date('2026-12-08T10:00:00Z'));
  auth.account = { id: 1, role: 'learner', subjectId: 125, learnerType: 'commercial' };
  vi.stubGlobal('fetch', vi.fn(() => { throw new Error('Unexpected network request'); }));
  vi.mocked(fetchLearnerCalendarEvents).mockResolvedValue(data());
  vi.mocked(fetchLearnerReviewSessions).mockResolvedValue({ ...data(), events: [meeting({ source: 'progress-review', id: 'pr', eventKey: 'pr', status: 'completed' })] });
  vi.mocked(fetchReviewSlots).mockResolvedValue(['11:00']);
  Object.defineProperties(HTMLDialogElement.prototype, {
    showModal: { configurable: true, value: function (this: HTMLDialogElement) { this.setAttribute('open', ''); } },
    close: { configurable: true, value: function (this: HTMLDialogElement) { this.removeAttribute('open'); } },
  });
});
afterEach(() => { cleanup(); vi.useRealTimers(); vi.unstubAllGlobals(); Reflect.deleteProperty(HTMLDialogElement.prototype, 'showModal'); Reflect.deleteProperty(HTMLDialogElement.prototype, 'close'); });

describe('Studio coaching integration', () => {
  it.each([
    ['mcr', 'commercial'], ['mcr', 'apprenticeship'],
    ['progress-review', 'commercial'], ['progress-review', 'apprenticeship'],
  ] as const)('reschedules an upcoming %s from its details for %s using the existing form', async (source, kind) => {
    auth.account.learnerType = kind;
    const original = meeting({ source, id: 'future', eventKey: 'imported-review:future',
      calendarEventKey: 'booked-future', reviewId: 'future', scheduledDate: '2026-12-09',
      coachEmail: 'coach@example.test', bookingNotes: 'Keep original notes' });
    const response = { ...data(), learner: { kind, id: 125 }, events: [original] };
    vi.mocked(fetchLearnerCalendarEvents).mockResolvedValue(response);
    vi.mocked(fetchLearnerReviewSessions).mockResolvedValue(source === 'progress-review' ? response : { ...response, events: [] });
    vi.mocked(rescheduleLearnerCalendarSession).mockResolvedValue({ event: original });
    view('/studio/calendar');
    fireEvent.click(await screen.findByRole('button', { name: 'View Booking' }));
    const details = await screen.findByRole('dialog', { name: original.title });
    fireEvent.click(within(details).getByRole('button', { name: 'Reschedule' }));
    let form = await screen.findByRole('dialog', { name: /^Reschedule / });
    await waitFor(() => expect(within(form).getByLabelText('Day')).toBeEnabled());
    expect(within(form).getByLabelText('Day')).toHaveValue('2026-12-09');
    expect(within(form).getByRole('textbox')).toHaveValue('Keep original notes');
    expect(rescheduleLearnerCalendarSession).not.toHaveBeenCalled();
    fireEvent.click(within(form).getByRole('button', { name: 'Cancel' }));
    expect(rescheduleLearnerCalendarSession).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Reschedule' }));
    form = await screen.findByRole('dialog', { name: /^Reschedule / });
    await waitFor(() => expect(within(form).getByLabelText('Day')).toBeEnabled());
    fireEvent.change(within(form).getByLabelText('Day'), { target: { value: '2026-12-10' } });
    await within(form).findByRole('option', { name: '11:00' });
    fireEvent.change(within(form).getByLabelText('Time'), { target: { value: '11:00' } });
    fireEvent.click(within(form).getByRole('button', { name: 'Save new time' }));
    await waitFor(() => expect(rescheduleLearnerCalendarSession).toHaveBeenCalledOnce());
    expect(rescheduleLearnerCalendarSession).toHaveBeenCalledWith(kind, '125', expect.objectContaining({
      eventKey: 'booked-future', scheduledDate: '2026-12-10', notes: 'Keep original notes',
      expectedBooking: expect.objectContaining({ scheduledDate: '2026-12-09' }),
    }));
    expect(bookLearnerCalendarSession).not.toHaveBeenCalled();
    expect(original.scheduledDate).toBe('2026-12-09');
  });

  it('keeps Join Meeting alongside Reschedule before a same-day meeting starts', async () => {
    vi.mocked(fetchLearnerCalendarEvents).mockResolvedValue({ ...calendar(), events: [meeting()] });
    view('/studio/calendar');
    expect(await screen.findByRole('link', { name: 'Join Meeting' })).toHaveAttribute('href', 'https://example.test/meeting');
    fireEvent.click(screen.getByRole('button', { name: 'Reschedule' }));
    expect(await screen.findByRole('dialog', { name: /^Reschedule / })).toBeVisible();
    expect(rescheduleLearnerCalendarSession).not.toHaveBeenCalled();
  });

  it.each(['commercial', 'apprenticeship'] as const)('opens the existing MCM booking form from the weekly shortcut (%s)', async kind => {
    auth.account.learnerType = kind;
    vi.mocked(fetchLearnerCalendarEvents).mockResolvedValue({ ...data(), learner: { kind, id: 125 } });
    vi.mocked(fetchLearnerReviewSessions).mockResolvedValue({ ...data(), learner: { kind, id: 125 }, events: [] });
    view('/studio', false, true);
    expect(fetchLearnerCalendarEvents).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Book MCM' }));
    const dialog = await screen.findByRole('dialog', { name: 'Book monthly coaching' });
    await within(dialog).findByRole('option', { name: '11:00' });
    // The provider loads the current meeting; the canonical form revalidates it.
    expect(fetchLearnerCalendarEvents).toHaveBeenCalledTimes(2);
    expect(bookLearnerCalendarSession).not.toHaveBeenCalled();
    expect(rescheduleLearnerCalendarSession).not.toHaveBeenCalled();
  });

  it('opens existing booking details when MCM is already scheduled', async () => {
    vi.mocked(fetchLearnerCalendarEvents).mockResolvedValue(calendar());
    view('/studio', false, true);
    fireEvent.click(screen.getByRole('button', { name: 'Book MCM' }));
    await screen.findByRole('dialog', { name: 'December coaching' });
    expect(screen.queryByRole('dialog', { name: 'Book monthly coaching' })).toBeNull();
    expect(bookLearnerCalendarSession).not.toHaveBeenCalled();
  });

  it('reports an empty MCM schedule without opening another meeting', async () => {
    vi.mocked(fetchLearnerCalendarEvents).mockResolvedValue({ ...data(), events: [] });
    view('/studio', false, true);
    fireEvent.click(screen.getByRole('button', { name: 'Book MCM' }));
    expect(await screen.findByRole('status')).toHaveTextContent('No assigned meeting');
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(screen.getByRole('button', { name: 'Book MCM' })).toBeEnabled();
  });

  it('offers the existing calendar recovery flow after a failed MCM read', async () => {
    vi.mocked(fetchLearnerCalendarEvents).mockRejectedValueOnce(new Error('Unavailable'));
    view('/studio', false, true);
    fireEvent.click(screen.getByRole('button', { name: 'Book MCM' }));
    expect(await screen.findByRole('status')).toHaveTextContent('Meeting information is unavailable');
    expect(screen.getByRole('link', { name: 'Open calendar to retry' })).toHaveAttribute('href', '/studio/calendar');
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(bookLearnerCalendarSession).not.toHaveBeenCalled();
  });

  it.each(['mcr', 'progress-review'] as const)('opens the canonical %s schedule and reschedule forms from the navbar without booking', async source => {
    for (const missed of [false, true]) {
      const response = { ...data(), events: [meeting({ source, id: source, eventKey: source, coachEmail: 'coach@example.test',
        status: missed ? 'scheduled' : 'not-scheduled', scheduledDate: missed ? '2026-12-07' : null,
        scheduledTime: missed ? '11:00' : null, reviewAttendance: missed ? 'missed' : null })] };
      vi.mocked(fetchLearnerCalendarEvents).mockResolvedValue(response);
      vi.mocked(fetchLearnerReviewSessions).mockResolvedValue(source === 'progress-review' ? response : { ...data(), events: [] });
      view('/studio', true);
      const trigger = screen.getByRole('button', { name: 'Coaching & Reviews' });
      fireEvent.click(trigger);
      const panel = screen.getByRole('dialog', { name: 'Coaching & Reviews' });
      fireEvent.click(await within(panel).findByRole('button', { name: missed ? 'Reschedule' : 'Schedule' }));
      const dialog = await screen.findByRole('dialog', { name: /^(Book|Reschedule) / });
      expect(screen.queryByRole('dialog', { name: 'Coaching & Reviews' })).toBeNull();
      await waitFor(() => expect(within(dialog).getByLabelText('Date')).toBeEnabled());
      fireEvent.change(within(dialog).getByLabelText('Date'), { target: { value: '2026-12-09' } });
      await within(dialog).findByRole('option', { name: '11:00' });
      expect(within(dialog).getByRole('link', { name: /Connect your personal calendar/ })).toHaveAttribute('href', '/studio/calendar?connect=calendar');
      expect(bookLearnerCalendarSession).not.toHaveBeenCalled(); expect(rescheduleLearnerCalendarSession).not.toHaveBeenCalled();
      cleanup();
    }
  });

  it('shares loaded meeting state across repeated dropdown openings', async () => {
    view('/studio', true);
    const trigger = screen.getByRole('button', { name: 'Coaching & Reviews' });
    expect(fetchLearnerCalendarEvents).not.toHaveBeenCalled();
    fireEvent.click(trigger); await screen.findByRole('button', { name: 'Schedule' });
    fireEvent.click(trigger); fireEvent.click(trigger); await screen.findByRole('button', { name: 'Schedule' });
    expect(fetchLearnerCalendarEvents).toHaveBeenCalledOnce(); expect(fetchLearnerReviewSessions).toHaveBeenCalledOnce();
  });

  it.each([
    ['mcr', false], ['mcr', true], ['progress-review', false], ['progress-review', true],
  ] as const)('submits the existing %s booking workflow (reschedule: %s) through mocked APIs', async (source, missed) => {
    const response = { ...data(), events: [meeting({ source, id: source, eventKey: source, coachEmail: 'coach@example.test',
      status: missed ? 'scheduled' : 'not-scheduled', scheduledDate: missed ? '2026-12-07' : null,
      scheduledTime: missed ? '11:00' : null, reviewAttendance: missed ? 'missed' : null })] };
    vi.mocked(fetchLearnerCalendarEvents).mockResolvedValue(response);
    vi.mocked(fetchLearnerReviewSessions).mockResolvedValue(source === 'progress-review' ? response : { ...data(), events: [] });
    vi.mocked(bookLearnerCalendarSession).mockResolvedValue({ event: meeting({ source }) });
    vi.mocked(rescheduleLearnerCalendarSession).mockResolvedValue({ event: meeting({ source }) });
    view('/studio', true); fireEvent.click(screen.getByRole('button', { name: 'Coaching & Reviews' }));
    fireEvent.click(await screen.findByRole('button', { name: missed ? 'Reschedule' : 'Schedule' }));
    const dialog = await screen.findByRole('dialog', { name: /^(Book|Reschedule) / });
    await waitFor(() => expect(within(dialog).getByLabelText('Day')).toBeEnabled());
    fireEvent.change(within(dialog).getByLabelText('Day'), { target: { value: '2026-12-09' } });
    await within(dialog).findByRole('option', { name: '11:00' });
    fireEvent.change(within(dialog).getByLabelText('Time'), { target: { value: '11:00' } });
    fireEvent.click(within(dialog).getByRole('button', { name: missed ? 'Save new time' : 'Book session' }));
    const called = missed ? rescheduleLearnerCalendarSession : bookLearnerCalendarSession;
    await waitFor(() => expect(called).toHaveBeenCalledOnce());
    expect(called).toHaveBeenCalledWith('commercial', '125', expect.objectContaining({ eventKey: source, scheduledDate: '2026-12-09', scheduledTime: '11:00' }));
    expect(missed ? bookLearnerCalendarSession : rescheduleLearnerCalendarSession).not.toHaveBeenCalled();
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
  });
  it.each(['/studio', '/studio/week/module/week', '/studio/assignments', '/studio/assignments/CURRENT', '/studio/commercial/125/assignments'])('defers optional reads until requested on %s', async path => {
    if (path.includes('/commercial/')) auth.account.role = 'staff';
    view(path); expect(fetchLearnerCalendarEvents).not.toHaveBeenCalled(); expect(fetchLearnerReviewSessions).not.toHaveBeenCalled();
    fireEvent.click(screen.getByText('Primary content settled'));
    if (auth.account.role === 'staff') await screen.findAllByText('Read-only learner preview');
    else await screen.findByRole('button', { name: 'Schedule' });
    expect(fetchLearnerCalendarEvents).toHaveBeenCalledTimes(1); expect(fetchLearnerReviewSessions).toHaveBeenCalledTimes(1);
    expect(screen.getByRole('heading', { name: 'BR · Progress Review' })).toBeVisible();
    if (auth.account.role === 'learner') expect(screen.getByRole('button', { name: 'Completed' })).toBeVisible();
  });
  it.each(['/studio/calendar', '/studio/reminders'])('loads immediately on %s', async path => {
    view(path); await screen.findByRole('button', { name: 'Schedule' }); expect(fetchLearnerCalendarEvents).toHaveBeenCalledTimes(1);
  });
  it('keeps the canonical modal in Studio, prevents double submission and refreshes after success', async () => {
    let finish!: (value: Awaited<ReturnType<typeof bookLearnerCalendarSession>>) => void;
    vi.mocked(bookLearnerCalendarSession).mockImplementation(() => new Promise(resolve => {
      finish = response => {
        // Match the real transport's targeted invalidation before resolving.
        invalidateLearnerCalendarReads('commercial', '125');
        resolve(response);
      };
    }));
    view('/studio/reminders'); fireEvent.click(await screen.findByRole('button', { name: 'Schedule' }));
    const dialog = await screen.findByRole('dialog', { name: 'Book monthly coaching' });
    await within(dialog).findByRole('option', { name: '11:00' });
    expect(within(dialog).getByText('Assigned coach: Coach')).toBeVisible();
    expect(within(dialog).getByRole('link', { name: /Connect your personal calendar/ })).toHaveAttribute('href', '/studio/calendar?connect=calendar');
    fireEvent.change(within(dialog).getByLabelText('Time'), { target: { value: '11:00' } });
    const submit = within(dialog).getByRole('button', { name: 'Book session' });
    fireEvent.click(submit); fireEvent.click(submit);
    expect(bookLearnerCalendarSession).toHaveBeenCalledTimes(1);
    expect(bookLearnerCalendarSession).toHaveBeenCalledWith('commercial', '125', expect.objectContaining({ eventKey: 'mcr:1' }));
    finish({ event: meeting() });
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(fetchLearnerCalendarEvents).toHaveBeenCalledTimes(3);
    expect(fetchLearnerReviewSessions).toHaveBeenCalledTimes(2);
  });
  it('uses reschedule with the same durable occurrence and preserves the original booking until confirmation', async () => {
    const source = { ...data(), events: [meeting({ scheduledDate: '2026-12-07', reviewAttendance: 'missed', coachEmail: 'coach@example.test' })] };
    vi.mocked(fetchLearnerCalendarEvents).mockResolvedValue(source);
    view('/studio/calendar'); fireEvent.click(await screen.findByRole('button', { name: 'Reschedule' }));
    const dialog = await screen.findByRole('dialog');
    await within(dialog).findByText(/Current booking:/);
    expect(within(dialog).getByRole('heading', { name: 'Reschedule monthly coaching' })).toBeVisible();
    expect(bookLearnerCalendarSession).not.toHaveBeenCalled(); expect(rescheduleLearnerCalendarSession).not.toHaveBeenCalled();
    expect(source.events[0].scheduledDate).toBe('2026-12-07');
  });
  it('fails closed for another learner response', async () => {
    vi.mocked(fetchLearnerCalendarEvents).mockResolvedValue({ ...data(), learner: { kind: 'commercial', id: 999 } });
    vi.mocked(fetchLearnerReviewSessions).mockResolvedValue({ ...data(), learner: { kind: 'commercial', id: 999 } });
    view('/studio/reminders'); await screen.findByRole('alert');
    expect(screen.queryByRole('button', { name: 'Schedule' })).not.toBeInTheDocument();
    expect(bookLearnerCalendarSession).not.toHaveBeenCalled();
  });
  it('shows authorization errors without exposing a booking action', async () => {
    vi.mocked(fetchLearnerCalendarEvents).mockRejectedValue(new Error('Forbidden'));
    view('/studio/calendar'); await screen.findByRole('alert'); expect(screen.queryByRole('button', { name: 'Schedule' })).not.toBeInTheDocument();
  });
  it('keeps staff preview read-only', async () => {
    auth.account.role = 'staff'; view('/studio/commercial/125/calendar');
    await screen.findAllByText('Read-only learner preview');
    expect(screen.queryByRole('button', { name: 'Schedule' })).not.toBeInTheDocument();
  });
  it('does not expose upcoming rescheduling in staff preview', async () => {
    auth.account.role = 'staff';
    vi.mocked(fetchLearnerCalendarEvents).mockResolvedValue({ ...calendar(), events: [meeting({ scheduledDate: '2026-12-09' })] });
    view('/studio/commercial/125/calendar');
    await screen.findAllByText('Read-only learner preview');
    expect(screen.queryByRole('button', { name: 'Reschedule' })).not.toBeInTheDocument();
    expect(rescheduleLearnerCalendarSession).not.toHaveBeenCalled();
  });
  it('shows empty-slot feedback without enabling booking', async () => {
    vi.mocked(fetchReviewSlots).mockResolvedValue([]);
    view('/studio/calendar'); fireEvent.click(await screen.findByRole('button', { name: 'Schedule' }));
    await screen.findByText(/No bookable times on/); expect(screen.getByRole('button', { name: 'Book session' })).toBeDisabled();
  });
});
