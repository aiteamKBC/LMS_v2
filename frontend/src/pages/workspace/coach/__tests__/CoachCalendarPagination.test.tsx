import { StrictMode, useState } from 'react';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { CoachDirectoryPicker } from '../CoachDirectoryPicker';
import { AllCoachesCalendar } from '../AllCoachesCalendar';
import type { DirectoryCoach } from '@/api/coachDirectory';

const { directory, calendar } = vi.hoisted(() => ({ directory: vi.fn(), calendar: vi.fn() }));
vi.mock('@/api/coachDirectory', () => ({ fetchCoachDirectory: directory }));
vi.mock('@/pages/coach/shared/calendarEvents', async importOriginal => ({
  ...await importOriginal<typeof import('@/pages/coach/shared/calendarEvents')>(),
  fetchAllCoachesCalendarEvents: calendar,
}));

const COACHES: DirectoryCoach[] = Array.from({ length: 22 }, (_, index) => ({
  id: index + 1, name: `Coach ${String(index + 1).padStart(2, '0')}`,
  email: `coach${index + 1}@example.test`, caseloadCount: 1, activeLearnerCount: 1,
}));
const emails = (start: number, end: number) => COACHES.slice(start, end).map(coach => coach.email);
const roster = { coaches: COACHES, caseloadCountsAvailable: true, performanceAvailable: true };

function Dashboard() {
  const [visible, setVisible] = useState<DirectoryCoach[]>([]);
  return <>
    <CoachDirectoryPicker onSelect={vi.fn()} onVisibleCoachesChange={setVisible} />
    <AllCoachesCalendar coaches={visible} onOpenCoach={vi.fn()} />
  </>;
}

describe('Calendar follows the coach directory page', () => {
  beforeEach(() => {
    directory.mockReset().mockResolvedValue(roster);
    calendar.mockReset().mockResolvedValue({ calendars: [], missingCoaches: [] });
  });

  it('loads only 10, 10, then 2 coaches using the existing pager, including StrictMode', async () => {
    render(<StrictMode><Dashboard /></StrictMode>);
    await waitFor(() => expect(calendar).toHaveBeenCalledTimes(1));
    expect(directory).toHaveBeenCalledTimes(1);
    expect(calendar.mock.calls[0][1].coachEmails).toEqual(emails(0, 10));
    await userEvent.click(screen.getByRole('button', { name: 'Next page' }));
    await waitFor(() => expect(calendar).toHaveBeenCalledTimes(2));
    expect(calendar.mock.calls[1][1].coachEmails).toEqual(emails(10, 20));
    expect(screen.queryByRole('button', { name: 'Open Coach 01 workspace' })).toBeNull();
    await userEvent.click(screen.getByRole('button', { name: 'Next page' }));
    await waitFor(() => expect(calendar).toHaveBeenCalledTimes(3));
    expect(calendar.mock.calls[2][1].coachEmails).toEqual(emails(20, 22));
    expect(within(screen.getByRole('combobox', { name: 'Filter calendar by coach' })).getAllByRole('option')).toHaveLength(3);
    expect(screen.getByRole('button', { name: 'Next page' })).toBeDisabled();
  });

  it('resets to the first matching page on search or coach selection without an intermediate page request', async () => {
    render(<Dashboard />);
    await waitFor(() => expect(calendar).toHaveBeenCalledTimes(1));
    await userEvent.click(screen.getByRole('button', { name: 'Next page' }));
    await waitFor(() => expect(calendar).toHaveBeenCalledTimes(2));
    fireEvent.change(screen.getByPlaceholderText('Search associate or coach'), { target: { value: 'Coach 0' } });
    await waitFor(() => expect(calendar).toHaveBeenCalledTimes(3));
    expect(calendar.mock.calls[2][1].coachEmails).toEqual(emails(0, 9));
    fireEvent.change(screen.getByPlaceholderText('Search associate or coach'), { target: { value: '' } });
    await waitFor(() => expect(calendar).toHaveBeenCalledTimes(4));
    expect(calendar.mock.calls[3][1].coachEmails).toEqual(emails(0, 10));
    await userEvent.click(screen.getByRole('button', { name: 'Coach 22' }));
    await waitFor(() => expect(calendar).toHaveBeenCalledTimes(5));
    expect(calendar.mock.calls[4][1].coachEmails).toEqual(emails(21, 22));
  });

  it('makes no unbounded request for no matches and resumes on clearing search', async () => {
    render(<Dashboard />);
    await waitFor(() => expect(calendar).toHaveBeenCalledTimes(1));
    fireEvent.change(screen.getByPlaceholderText('Search associate or coach'), { target: { value: 'missing coach' } });
    expect(await screen.findByText('No coaches to display')).toBeInTheDocument();
    expect(calendar).toHaveBeenCalledTimes(1);
    fireEvent.change(screen.getByPlaceholderText('Search associate or coach'), { target: { value: '' } });
    await waitFor(() => expect(calendar).toHaveBeenCalledTimes(2));
    expect(calendar.mock.calls[1][1].coachEmails).toEqual(emails(0, 10));
  });

  it('keeps the current coach page when moving to another week', async () => {
    render(<Dashboard />);
    await waitFor(() => expect(calendar).toHaveBeenCalledTimes(1));
    await userEvent.click(screen.getByRole('button', { name: 'Next page' }));
    await waitFor(() => expect(calendar).toHaveBeenCalledTimes(2));
    await userEvent.click(screen.getByRole('button', { name: 'Next week' }));
    await waitFor(() => expect(calendar).toHaveBeenCalledTimes(3));
    expect(calendar.mock.calls[2][1].coachEmails).toEqual(emails(10, 20));
    expect(calendar.mock.calls[2][1].start).not.toBe(calendar.mock.calls[1][1].start);
  });

  it('does not reload calendars as independent performance sections finish', async () => {
    let finish!: (value: unknown) => void;
    const pending = new Promise(resolve => { finish = resolve; });
    directory.mockImplementation((_signal, options) => options.includePerformance === false
      ? Promise.resolve({ ...roster, performanceAvailable: false }) : pending);
    render(<Dashboard />);
    await waitFor(() => expect(directory).toHaveBeenCalledTimes(4));
    await waitFor(() => expect(calendar).toHaveBeenCalledTimes(1));
    await act(async () => finish({ ...roster, coaches: COACHES.map(coach => ({ ...coach, performance: {
      available: true, attendanceRate: 75, progressReviewRate: 80, pendingMarking: 2, completedReviews: 3,
      otjh: { onTrack: 1, needAttention: 0, atRisk: 0 },
      progressReviews: { required: 1, completed: 1, overdue: 0 },
      monthlyCoaching: { required: 1, completed: 1, overdue: 0 },
    } })) }));
    await waitFor(() => expect(screen.getByRole('button', { name: 'Refresh performance' })).toBeEnabled());
    expect(calendar).toHaveBeenCalledTimes(1);
  });
});
