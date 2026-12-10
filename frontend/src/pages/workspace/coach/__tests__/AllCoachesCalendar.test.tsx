import { beforeEach, describe, expect, it, vi } from 'vitest';
import { act, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AllCoachesCalendar } from '../AllCoachesCalendar';
import type { DirectoryCoach } from '@/api/coachDirectory';

const { read } = vi.hoisted(() => ({ read: vi.fn() }));
vi.mock('@/pages/coach/shared/calendarEvents', async importOriginal => ({
  ...await importOriginal<typeof import('@/pages/coach/shared/calendarEvents')>(),
  fetchAllCoachesCalendarEvents: read,
}));

const COACHES: DirectoryCoach[] = [
  { id: 1, name: 'Synthetic Coach', email: 'coach@example.test', caseloadCount: 2, activeLearnerCount: 2 },
];

function monday() {
  const day = new Date();
  day.setDate(day.getDate() + (day.getDay() === 0 ? -6 : 1 - day.getDay()));
  return `${day.getFullYear()}-${String(day.getMonth() + 1).padStart(2, '0')}-${String(day.getDate()).padStart(2, '0')}`;
}

const loaded = () => ({ calendars: [{ email: COACHES[0].email, events: [{
  eventKey: 'booking-synthetic', title: 'Synthetic review', learner: 'Synthetic Learner',
  source: 'progress-review', status: 'scheduled', scheduledDate: monday(), date: monday(),
  scheduledTime: '10:00', durationMinutes: 30,
}] }], missingCoaches: [] });

describe('All coaches calendar loading', () => {
  beforeEach(() => read.mockReset());

  it('distinguishes a failed request from an empty week and recovers on explicit retry', async () => {
    read.mockRejectedValueOnce(new Error('Unable to load the all-coaches calendar.')).mockResolvedValueOnce(loaded());
    render(<AllCoachesCalendar coaches={COACHES} onOpenCoach={vi.fn()} />);
    expect(await screen.findByText('Calendar could not be loaded')).toBeInTheDocument();
    expect(screen.queryByText('No calendar activity this week')).toBeNull();
    await userEvent.click(screen.getByRole('button', { name: 'Retry calendar' }));
    expect(await screen.findByText('Synthetic Learner')).toBeInTheDocument();
    expect(screen.queryByRole('alert')).toBeNull();
    expect(read).toHaveBeenCalledTimes(2);
  });

  it('shows a known empty calendar without a failure warning', async () => {
    read.mockResolvedValue({ calendars: [{ email: COACHES[0].email, events: [] }], missingCoaches: [] });
    const open = vi.fn();
    const { rerender } = render(<AllCoachesCalendar coaches={COACHES} onOpenCoach={open} />);
    expect(await screen.findByText('No calendar activity this week')).toBeInTheDocument();
    expect(screen.queryByRole('alert')).toBeNull();
    rerender(<AllCoachesCalendar coaches={COACHES} onOpenCoach={open} />);
    expect(read).toHaveBeenCalledTimes(1);
  });

  it('does not present missing calendars as zero sessions', async () => {
    read.mockResolvedValue({ calendars: [], missingCoaches: [COACHES[0].email] });
    render(<AllCoachesCalendar coaches={COACHES} onOpenCoach={vi.fn()} />);
    expect(await screen.findByText('Calendar data is unavailable')).toBeInTheDocument();
    expect(screen.queryByText('No calendar activity this week')).toBeNull();
    expect(screen.getByRole('button', { name: 'Retry calendar' })).toBeInTheDocument();
  });

  it('retains event details and opens the selected coach timetable', async () => {
    read.mockResolvedValue(loaded());
    const open = vi.fn();
    render(<AllCoachesCalendar coaches={COACHES} onOpenCoach={open} />);
    await userEvent.click(await screen.findByText('Synthetic Learner'));
    expect(screen.getByRole('dialog')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Open coach timetable' }));
    expect(open).toHaveBeenCalledWith(COACHES[0], expect.objectContaining({ eventKey: 'booking-synthetic' }));
  });

  it('shows recovered bookings while keeping an incomplete calendar warning', async () => {
    read.mockResolvedValue({ ...loaded(), missingCoaches: [COACHES[0].email] });
    render(<AllCoachesCalendar coaches={COACHES} onOpenCoach={vi.fn()} />);
    expect(await screen.findByText('Synthetic Learner')).toBeInTheDocument();
    expect(screen.getByText(/Calendar data is incomplete for:/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Retry calendar' })).toBeInTheDocument();
    expect(screen.getByText(/^scheduled$/).querySelector('strong')).toHaveTextContent('—');
  });

  it('ignores an old page response and clears its coach filter on navigation', async () => {
    let finishOld!: (value: unknown) => void;
    read.mockReturnValueOnce(new Promise(resolve => { finishOld = resolve; }))
      .mockResolvedValueOnce({ calendars: [], missingCoaches: [] });
    const open = vi.fn();
    const { rerender } = render(<AllCoachesCalendar coaches={COACHES} onOpenCoach={open} />);
    await waitFor(() => expect(read).toHaveBeenCalledTimes(1));
    await userEvent.selectOptions(screen.getByRole('combobox'), COACHES[0].email);
    const nextPage = [{ ...COACHES[0], id: 2, name: 'Another Coach', email: 'another@example.test' }];
    rerender(<AllCoachesCalendar coaches={nextPage} onOpenCoach={open} />);
    expect(await screen.findByText('No calendar activity this week')).toBeInTheDocument();
    expect(read.mock.calls[0][0].aborted).toBe(true);
    expect(read.mock.calls[1][1].coachEmails).toEqual(['another@example.test']);
    await act(async () => finishOld(loaded()));
    expect(screen.queryByText('Synthetic Learner')).toBeNull();
    expect(screen.getByRole('combobox')).toHaveValue('all');
  });

  it('closes event details when changing page and never requests all coaches for an empty page', async () => {
    read.mockResolvedValue(loaded());
    const open = vi.fn();
    const { rerender } = render(<AllCoachesCalendar coaches={COACHES} onOpenCoach={open} />);
    await userEvent.click(await screen.findByText('Synthetic Learner'));
    expect(screen.getByRole('dialog')).toBeInTheDocument();
    rerender(<AllCoachesCalendar coaches={[]} onOpenCoach={open} />);
    expect(await screen.findByText('No coaches to display')).toBeInTheDocument();
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(read).toHaveBeenCalledTimes(1);
  });

  it('renders hourly columns with overlapping appointments side by side, keeping the same data request', async () => {
    const first = loaded().calendars[0].events[0];
    read.mockResolvedValue({ calendars: [{ email: COACHES[0].email, events: [
      { ...first, durationMinutes: 60 },
      { ...first, eventKey: 'overlap', learner: 'Overlapping Learner', scheduledTime: '10:30', durationMinutes: 60 },
    ] }], missingCoaches: [] });
    render(<AllCoachesCalendar coaches={COACHES} onOpenCoach={vi.fn()} />);
    const region = await screen.findByRole('region', { name: 'Weekly coach calendar' });
    expect(region).toHaveAttribute('tabindex', '0');
    expect(screen.getByText('Monday')).toBeInTheDocument();
    expect(screen.getByText('10:00')).toBeInTheDocument();
    const firstCard = screen.getByRole('button', { name: /Synthetic Learner · 10:00/ });
    const secondCard = screen.getByRole('button', { name: /Overlapping Learner · 10:30/ });
    expect(firstCard.style.top).toBe('176px');
    expect(secondCard.style.top).toBe('220px');
    expect(firstCard.style.height).toBe('86px');
    expect(firstCard.style.left).not.toBe(secondCard.style.left);
    expect(read).toHaveBeenCalledTimes(1);
  });

  it('keeps every untimed review accessible through the overflow list and original event details', async () => {
    const first = loaded().calendars[0].events[0];
    read.mockResolvedValue({ calendars: [{ email: COACHES[0].email, events: [1, 2, 3].map(number => ({
      ...first, eventKey: `unbooked-${number}`, learner: `Unbooked Learner ${number}`,
      status: 'not-scheduled', scheduledTime: null, startHour: 9, isTimeEstimated: true,
    })) }], missingCoaches: [] });
    const open = vi.fn();
    render(<AllCoachesCalendar coaches={COACHES} onOpenCoach={open} />);
    const more = await screen.findByRole('button', { name: 'Show all 3 events without a time for Monday' });
    expect(screen.queryByText('Unbooked Learner 3')).toBeNull();
    await userEvent.click(more);
    await userEvent.click(screen.getByRole('button', { name: /Unbooked Learner 3/ }));
    expect(screen.getAllByRole('dialog')).toHaveLength(1);
    await userEvent.click(screen.getByRole('button', { name: 'Open coach timetable' }));
    expect(open).toHaveBeenCalledWith(COACHES[0], expect.objectContaining({ eventKey: 'unbooked-3' }));
    expect(read).toHaveBeenCalledTimes(1);
  });

  it('keeps an appointment just before midnight visible at the end of the day', async () => {
    const first = loaded().calendars[0].events[0];
    read.mockResolvedValue({ calendars: [{ email: COACHES[0].email, events: [
      { ...first, scheduledTime: '23:59', durationMinutes: 30 },
    ] }], missingCoaches: [] });
    render(<AllCoachesCalendar coaches={COACHES} onOpenCoach={vi.fn()} />);
    const late = await screen.findByRole('button', { name: /Synthetic Learner · 23:59/ });
    expect(Number.parseFloat(late.style.height)).toBeGreaterThan(0);
    expect(screen.getByText('23:00')).toBeInTheDocument();
    await userEvent.click(late);
    expect(screen.getByRole('dialog')).toHaveTextContent('23:59 - 30 min');
  });
});
