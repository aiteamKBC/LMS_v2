import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { StrictMode, type ReactNode } from 'react';
import type { CoachingCalendar, CoachingMeeting } from '@/api/coachingRecordings';
import { loadCoachingCalendar, CoachingCoachNotFoundError } from '@/api/coachingRecordings';
import Page from './page';

vi.mock('@/api/coachingRecordings', () => ({
  COACHING_CALENDAR_REQUEST_TIMEOUT: 90_000,
  CoachingCoachNotFoundError: class extends Error {},
  loadCoachingCalendar: vi.fn(), loadLinkedCoachingMeeting: vi.fn(),
}));
vi.mock('@/components/feature/WorkspaceShell', () => ({ WorkspaceShell: ({ children }: { children: ReactNode }) => <>{children}</> }));
vi.mock('@/pages/curriculum/recordings/help/RecordingsPageHelp', () => ({ RecordingsPageHelp: () => null }));
vi.mock('@/components/feature/DatePickerField', () => ({ DatePickerField: () => null }));
vi.mock('./RecordingSelect', () => ({ default: ({ ariaLabel, value, onChange, options }: {
  ariaLabel: string; value: string; onChange: (value: string) => void;
  options: { value: string; label: string; disabled?: boolean }[];
}) => <select aria-label={ariaLabel} value={value} onChange={event => onChange(event.target.value)}>
  {options.map(option => <option key={option.value} value={option.value} disabled={option.disabled}>{option.label}</option>)}
</select> }));
vi.mock('./CoachMiniCalendar', () => ({ default: () => null }));
vi.mock('./CoachingCalendarSkeleton', () => ({ default: () => null }));
vi.mock('./CoachLearnersDialog', () => ({ default: () => null }));
vi.mock('./QAWorkCalendar', () => ({ default: () => null }));
vi.mock('./MeetingDetailsDrawer', () => ({ default: () => null }));
vi.mock('./MeetingCalendar', () => ({ default: ({ meetings }: { meetings: CoachingMeeting[] }) =>
  <section aria-label="Visible meetings">{meetings.map(row => <p key={row.calendarEventId}>{row.title}</p>)}</section> }));

const coach = 'coach@example.test';
const now = Date.parse('2026-12-02T12:00:00Z');
const meeting = (id: string, start: string, end: string, recordings: number, patch: Partial<CoachingMeeting> = {}): CoachingMeeting => ({
  calendarEventId: id, eventKey: id, candidateEventKeys: [], coachEmail: coach,
  learnerIds: ['1'], family: 'MCM', title: id, startsAt: `2026-12-02T${start}:00Z`, endsAt: `2026-12-02T${end}:00Z`,
  phase: 'ended', match: 'matched', readyToAction: true,
  media: { state: recordings ? 'ready' : 'pending', readyCount: recordings, recordings: recordings ? [{ id, state: 'ready' }] : [] },
  ...patch,
});
const data: CoachingCalendar = {
  start: '2026-12-02', end: '2026-12-02', timeZone: 'Europe/London', scope: 'all',
  coaches: [{ email: coach, name: 'Alex Coach' }],
  learners: [{ id: '1', name: 'Sam Learner', coachEmail: coach, learnerType: 'apprentice' }],
  meetings: [
    meeting('Recorded review', '08:00', '09:00', 1),
    meeting('Pending review', '09:00', '10:00', 0, { family: 'PR', match: 'external' }),
    meeting('Upcoming review', '16:00', '17:00', 1),
    meeting('Live recording', '11:00', '13:00', 1),
    meeting('Cancelled review', '10:00', '11:00', 1, { phase: 'cancelled' }),
    meeting('Other learner', '08:00', '09:00', 1, { learnerIds: ['2'] }),
    meeting('Other coach', '08:00', '09:00', 1, { coachEmail: 'other@example.test' }),
  ],
  lmsOnly: [], cancelledBookings: [], errors: [], partial: false,
  coverage: { checkedCoachEmails: [coach], totalCoaches: 1, nextOffset: null },
};
function Location() { return <output aria-label="Current URL">{useLocation().search}</output>; }
function mount(query = `coach=${coach}&learner=1&status=ready`, workspace: 'curriculum' | 'coach' = 'curriculum') {
  return render(<MemoryRouter initialEntries={[`/?date=2026-12-02&zone=Europe%2FLondon&${query}`]}>
    <Page workspace={workspace} /><Location />
  </MemoryRouter>);
}
const summary = () => within(screen.getByRole('group', { name: 'Meeting summary' }));
const button = (name: string) => summary().getByRole('button', { name: new RegExp(name) });

beforeEach(() => {
  vi.spyOn(Date, 'now').mockReturnValue(now);
  window.localStorage.clear();
  vi.mocked(loadCoachingCalendar).mockImplementation(async (_query, _signal, options) =>
    options?.directoryOnly ? { ...data, meetings: [], coverage: { ...data.coverage, checkedCoachEmails: [] } } : data);
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.clearAllMocks(); });

describe('Meeting summary actions', () => {
  it('keeps another account\'s remembered coach out of the initial request', async () => {
    window.localStorage.setItem('kbc_auth_email', 'viewer@example.test');
    window.localStorage.setItem('coaching-calendar:coach:other@example.test', coach);
    mount('');
    await waitFor(() => expect(loadCoachingCalendar).toHaveBeenCalledTimes(1));
    expect(vi.mocked(loadCoachingCalendar).mock.calls[0]?.[2]?.directoryOnly).toBe(true);
    expect(screen.getByLabelText('Current URL')).not.toHaveTextContent('coach=');
  });

  it('uses an explicit coach in the URL ahead of the saved preference', async () => {
    window.localStorage.setItem('kbc_auth_email', 'viewer@example.test');
    window.localStorage.setItem('coaching-calendar:coach:viewer@example.test', 'other@example.test');
    mount();
    await waitFor(() => expect(button('Meetings in this period')).toBeEnabled());
    expect(loadCoachingCalendar).toHaveBeenCalledTimes(1);
    expect(vi.mocked(loadCoachingCalendar).mock.calls[0]?.[0].coachEmail).toBe(coach);
  });

  it('loads a remembered coach directly, including an effect remount', async () => {
    window.localStorage.setItem('kbc_auth_email', 'viewer@example.test');
    window.localStorage.setItem('coaching-calendar:coach:viewer@example.test', coach);
    render(<StrictMode><MemoryRouter initialEntries={['/?date=2026-12-02&zone=Europe%2FLondon']}>
      <Page /><Location />
    </MemoryRouter></StrictMode>);
    await waitFor(() => expect(button('Meetings in this period')).toBeEnabled());
    expect(loadCoachingCalendar).toHaveBeenCalledTimes(1);
    expect(vi.mocked(loadCoachingCalendar).mock.calls[0]?.[0].coachEmail).toBe(coach);
    expect(vi.mocked(loadCoachingCalendar).mock.calls[0]?.[2]?.background).toBe(true);
    expect(screen.getByLabelText('Current URL')).toHaveTextContent(`coach=${encodeURIComponent(coach)}`);
  });

  it('returns to the current directory when a remembered coach is no longer available', async () => {
    window.localStorage.setItem('kbc_auth_email', 'viewer@example.test');
    window.localStorage.setItem('coaching-calendar:coach:viewer@example.test', 'removed@example.test');
    vi.mocked(loadCoachingCalendar).mockImplementation(async (_query, _signal, options) => {
      if (!options?.directoryOnly) throw new CoachingCoachNotFoundError('Unavailable coach');
      return { ...data, meetings: [], coverage: { ...data.coverage, checkedCoachEmails: [] } };
    });
    mount('');
    await waitFor(() => expect(loadCoachingCalendar).toHaveBeenCalledTimes(2));
    expect(vi.mocked(loadCoachingCalendar).mock.calls[1]?.[2]?.directoryOnly).toBe(true);
    expect(screen.getByLabelText('Current URL')).not.toHaveTextContent('coach=');
    expect(screen.getByLabelText('Coach')).toHaveTextContent('Alex Coach');
    expect(button('Meetings in this period')).toBeDisabled();
  });

  it('keeps revoked access visible without retrying the directory for a remembered coach', async () => {
    window.localStorage.setItem('kbc_auth_email', 'viewer@example.test');
    window.localStorage.setItem('coaching-calendar:coach:viewer@example.test', coach);
    vi.mocked(loadCoachingCalendar).mockRejectedValue(new Error('You do not have access to this coaching calendar.'));
    mount('');
    await screen.findByText('You do not have access to this coaching calendar.');
    expect(loadCoachingCalendar).toHaveBeenCalledTimes(1);
    expect(button('Meetings in this period')).toBeDisabled();
  });

  it.each(['curriculum', 'coach'] as const)('shows unavailable totals and no selection before loading a coach in %s', async workspace => {
    mount('', workspace);
    await waitFor(() => expect(screen.queryByText('Loading coach list…')).not.toBeInTheDocument());
    expect(summary().getAllByRole('button')).toHaveLength(4);
    for (const item of summary().getAllByRole('button')) {
      expect(item).toBeDisabled();
      expect(item).toHaveTextContent('—');
      expect(item).not.toHaveAttribute('aria-pressed', 'true');
    }
    expect(vi.mocked(loadCoachingCalendar).mock.calls.every(call => call[2]?.directoryOnly)).toBe(true);
  });

  it.each(['curriculum', 'coach'] as const)('filters the meetings and updates the selected action and status in %s', async workspace => {
    mount(undefined, workspace);
    await waitFor(() => expect(button('Meetings in this period')).toBeEnabled());
    expect(button('Meetings in this period')).toHaveTextContent('5');
    expect(button('Meetings with recordings')).toHaveTextContent('2');
    expect(button('Upcoming meetings')).toHaveTextContent('1');
    expect(button('Meetings in this period')).toHaveAttribute('aria-pressed', 'false');

    fireEvent.click(button('Meetings with recordings'));
    expect(button('Meetings with recordings')).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByLabelText('Meeting status')).toHaveValue('recordings');
    const list = screen.getByRole('region', { name: 'Visible meetings' });
    expect(list).toHaveTextContent('Recorded review');
    expect(list).toHaveTextContent('Live recording');
    expect(list).not.toHaveTextContent('Upcoming review');
    expect(list).not.toHaveTextContent('Pending review');
    expect(list).not.toHaveTextContent('Cancelled review');
    expect(list).not.toHaveTextContent('Other learner');
    expect(list).not.toHaveTextContent('Other coach');
    expect(screen.getByLabelText('Current URL')).toHaveTextContent('status=recordings');
    expect(screen.getByLabelText('Current URL')).toHaveTextContent('learner=1');

    fireEvent.click(button('Upcoming meetings'));
    expect(button('Upcoming meetings')).toHaveAttribute('aria-pressed', 'true');
    expect(list).toHaveTextContent('Upcoming review');
    expect(list).not.toHaveTextContent('Recorded review');
    fireEvent.click(button('Meetings in this period'));
    expect(button('Meetings in this period')).toHaveAttribute('aria-pressed', 'true');
    expect(within(list).getAllByRole('paragraph')).toHaveLength(5);
    expect(loadCoachingCalendar).toHaveBeenCalledTimes(1);
  });

  it('keeps type and match filters aligned with counts and clears the selection for other statuses', async () => {
    mount(`coach=${coach}&learner=1&type=PR`);
    await waitFor(() => expect(button('Meetings in this period')).toBeEnabled());
    expect(button('Meetings in this period')).toHaveTextContent('1');
    expect(button('Meetings with recordings')).toHaveTextContent('0');
    fireEvent.click(button('Meetings in this period'));
    expect(screen.getByRole('region', { name: 'Visible meetings' })).toHaveTextContent('Pending review');
    fireEvent.change(screen.getByLabelText('LMS match'), { target: { value: 'matched' } });
    expect(button('Meetings in this period')).toHaveTextContent('0');
    expect(screen.getByRole('region', { name: 'Visible meetings' })).toBeEmptyDOMElement();
    fireEvent.change(screen.getByLabelText('Meeting status'), { target: { value: 'ended' } });
    expect(summary().getAllByRole('button').every(item => item.getAttribute('aria-pressed') !== 'true')).toBe(true);
  });

  it('restores the recordings filter from the URL and opens calendar check details', async () => {
    mount(`coach=${coach}&learner=1&status=recordings`);
    await waitFor(() => expect(button('Meetings with recordings')).toHaveAttribute('aria-pressed', 'true'));
    fireEvent.click(button('Coach calendars checked'));
    expect(screen.getByRole('dialog', { name: 'Sync & booking details' })).toBeInTheDocument();
    expect(button('Coach calendars checked')).toHaveAttribute('aria-expanded', 'true');
    fireEvent.click(screen.getByRole('button', { name: 'Close sync details' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(button('Meetings with recordings')).toHaveAttribute('aria-pressed', 'true');
  });
});
