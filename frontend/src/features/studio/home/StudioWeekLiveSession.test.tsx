import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { CanonicalSelectedWeek, CanonicalWeek } from '@/api/weeklyLearning';
import { fetchAbsenceReports } from '@/api/absenceReports';
import { StudioWeekLiveSession } from './StudioWeekLiveSession';
import { LiveSessionSummary } from '@/pages/workspace/learner/WeeklyLearningPlan';
import { canonicalWeekRow } from '@/pages/workspace/learner/weeklyPlanPresentation';

const mocks = vi.hoisted(() => ({ account: { role: 'learner', subjectType: 'learner', subjectId: 125, learnerType: 'commercial' }, form: vi.fn() }));
vi.mock('@/hooks/useAuth', () => ({ useAuth: () => ({ auth: { account: mocks.account } }) }));
vi.mock('@/api/absenceReports', () => ({ fetchAbsenceReports: vi.fn() }));
vi.mock('@/pages/learner/attendance/components/AbsenceReportDialog', () => ({ default: ({ children, onClose, title }: { children: React.ReactNode; onClose: () => void; title?: string }) => <div role="dialog" aria-label={title}>{children}<button onClick={onClose}>Close</button></div> }));
vi.mock('@/pages/learner/attendance/components/AbsenceReportForm', () => ({ default: (props: unknown) => { mocks.form(props); return <div>Existing absence form</div>; } }));

const identity = { kind: 'commercial' as const, id: '125' };
const week: CanonicalWeek = { id: 'M:1', moduleId: 'M', weekId: 'W', weekNumber: 1, slotNumber: 1, kind: 'live-session', title: 'Week 1', startDate: '2026-12-04', endDate: '2026-12-10', status: 'current', progress: 0, completedActivities: 0, totalActivities: 2, attendance: 'upcoming', sessionState: 'upcoming', holidayNote: '', holidays: [] };
const session: NonNullable<CanonicalSelectedWeek['liveSession']> = { id: 'O1', title: 'Assigned risk session', date: '2026-12-09', startTime: '12:00', endTime: '13:00', start: '2026-12-09T12:00:00Z', durationMinutes: 60, status: 'scheduled', sessionState: 'upcoming', attendance: 'upcoming', joinUrl: 'https://teams.microsoft.com/example' };
const eligible = { id: 'teams:O1-2026-12-09', sessionId: 'teams:O1', dateIso: session.date, title: session.title, sessionType: 'lecture', startTime: '12:00', endTime: '13:00', coach: '', module: 'Risk' };
const view = (overrides: Partial<typeof session> = {}) => render(<StudioWeekLiveSession week={week} session={{ ...session, ...overrides }} identity={identity} />);

beforeEach(() => { vi.clearAllMocks(); mocks.account = { role: 'learner', subjectType: 'learner', subjectId: 125, learnerType: 'commercial' }; vi.useFakeTimers({ toFake: ['Date'] }); vi.setSystemTime(new Date('2026-12-09T10:00:00Z')); });
afterEach(() => { cleanup(); vi.useRealTimers(); });

describe('Studio weekly live session', () => {
  it.each(['2026-12-09T10:59:59Z', '2026-12-09T11:00:00Z', '2026-12-09T12:30:00Z', '2026-12-09T13:00:00Z'])('matches Tab View joining at %s', instant => {
    vi.setSystemTime(new Date(instant));
    view();
    const row = canonicalWeekRow(week, session);
    if (row.kind !== 'session') throw new Error('Expected session');
    render(<LiveSessionSummary week={row} now={Date.now()} headingId="tab-live" canJoinSession />);
    const studioLink = screen.queryByRole('link', { name: 'Attend' });
    const tabLink = screen.queryByRole('link', { name: 'Join session' });
    expect(Boolean(studioLink)).toBe(Boolean(tabLink));
    if (studioLink) expect(studioLink).toHaveAttribute('href', session.joinUrl);
    else expect(screen.getByRole('button', { name: 'Attend' })).toBeDisabled();
    expect(fetchAbsenceReports).not.toHaveBeenCalled();
  });

  it('opens exactly one hour before and disables at the end without reloading', () => {
    vi.useFakeTimers(); vi.setSystemTime(new Date('2026-12-09T10:59:59Z'));
    view(); expect(screen.getByRole('button', { name: 'Attend' })).toBeDisabled();
    act(() => { vi.advanceTimersByTime(1000); });
    expect(screen.getByRole('link', { name: 'Attend' })).toBeVisible();
    act(() => { vi.advanceTimersByTime(2 * 60 * 60 * 1000); });
    expect(screen.getByRole('button', { name: 'Attend' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Book Catchup Session' })).toBeEnabled();
    expect(screen.queryByRole('button', { name: 'Authorised absence' })).toBeNull();
  });

  it('opens the canonical catch-up recovery form for the exact ended occurrence', async () => {
    vi.setSystemTime(new Date('2026-12-09T13:00:00Z'));
    vi.mocked(fetchAbsenceReports).mockResolvedValue({ count: 0, results: [], missedSessions: [eligible] });
    view({ joinUrl: null });
    expect(fetchAbsenceReports).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Book Catchup Session' }));
    expect(screen.getByRole('dialog', { name: 'Book Catchup Session' })).toBeVisible();
    await screen.findByText('Existing absence form');
    expect(mocks.form).toHaveBeenCalledWith(expect.objectContaining({ initialRecoveryMethod: 'catch-up',
      preselectMatch: { id: eligible.id, dateIso: session.date, title: session.title }, showHistory: false }));
  });

  it.each([{ role: 'staff' }, { role: 'admin' }, { subjectId: 999 }])('keeps ended-session catch-up read-only for %j', override => {
    vi.setSystemTime(new Date('2026-12-09T13:00:00Z'));
    Object.assign(mocks.account, override); view();
    expect(screen.getByRole('button', { name: 'Book Catchup Session' })).toBeDisabled();
    expect(fetchAbsenceReports).not.toHaveBeenCalled();
  });

  it('does not offer catch-up or absence reporting for verified attendance', () => {
    vi.setSystemTime(new Date('2026-12-09T13:00:00Z'));
    view({ attendance: 'present' });
    expect(screen.queryByRole('button', { name: 'Book Catchup Session' })).toBeNull();
    expect(screen.getByRole('button', { name: 'Authorised absence' })).toBeDisabled();
    expect(fetchAbsenceReports).not.toHaveBeenCalled();
  });

  it.each([{ joinUrl: null }, { sessionState: 'cancelled' as const }, { start: 'invalid' }])('does not join unavailable/cancelled/undated sessions: %j', override => {
    vi.setSystemTime(new Date('2026-12-09T12:00:00Z')); view(override);
    expect(screen.getByRole('button', { name: 'Attend' })).toBeDisabled();
    expect(screen.queryByRole('link', { name: 'Attend' })).toBeNull();
  });

  it.each([{ role: 'staff' }, { role: 'admin' }, { subjectId: 999 }, { learnerType: 'apprenticeship' }])('keeps preview and other identities read-only: %j', override => {
    Object.assign(mocks.account, override); view();
    expect(screen.getByRole('button', { name: 'Attend' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Authorised absence' })).toBeDisabled();
    expect(fetchAbsenceReports).not.toHaveBeenCalled();
  });

  it('uses exact eligible occurrence/date and the existing form only on demand', async () => {
    vi.mocked(fetchAbsenceReports).mockResolvedValue({ count: 0, results: [], missedSessions: [{ ...eligible, id: 'other', sessionId: 'teams:O2' }, eligible] });
    view(); expect(fetchAbsenceReports).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Authorised absence' }));
    await screen.findByText('Existing absence form');
    expect(fetchAbsenceReports).toHaveBeenCalledWith('commercial', '125');
    expect(mocks.form).toHaveBeenCalledWith(expect.objectContaining({ preselectMatch: { id: eligible.id, dateIso: session.date, title: session.title }, compact: true, showHistory: true }));
    fireEvent.click(screen.getByRole('button', { name: 'Close' }));
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  it('fails closed instead of selecting another occurrence by title', async () => {
    vi.mocked(fetchAbsenceReports).mockResolvedValue({ count: 0, results: [], missedSessions: [{ ...eligible, sessionId: 'teams:O2' }] });
    view(); fireEvent.click(screen.getByRole('button', { name: 'Authorised absence' }));
    await screen.findByText('This session is not currently available for an absence report.');
    expect(mocks.form).not.toHaveBeenCalled();
  });

  it('shows read errors and retries without submitting a report', async () => {
    vi.mocked(fetchAbsenceReports).mockRejectedValueOnce(new Error('Unavailable')).mockResolvedValueOnce({ count: 0, results: [], missedSessions: [eligible] });
    view(); fireEvent.click(screen.getByRole('button', { name: 'Authorised absence' }));
    await screen.findByRole('alert'); fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    await waitFor(() => expect(mocks.form).toHaveBeenCalled());
  });

  it('does not invent a session for a reading week or absent schedule', () => {
    const { rerender } = render(<StudioWeekLiveSession week={week} session={null} identity={identity} />);
    expect(screen.queryByRole('region')).toBeNull();
    rerender(<StudioWeekLiveSession week={{ ...week, kind: 'reading-week' }} session={session} identity={identity} />);
    expect(screen.queryByRole('region')).toBeNull();
  });
});
