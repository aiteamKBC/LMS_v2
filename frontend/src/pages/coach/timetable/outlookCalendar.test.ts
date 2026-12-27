import { expect, it } from 'vitest';
import type { TimetableEvent } from './page';
import { calendarCardKey, isUnlinkedOutlookMeeting, mergeOutlookCalendar, type OutlookMeeting } from './outlookCalendar';
import { buildCoachSourceOptions } from './sourceFilters';

const day = '2026-12-16';
const meeting: OutlookMeeting = {
  id: 'occurrence', title: 'Progress review - Jamie H (Test)', day, endDay: day, clock: '16:00', endClock: '17:00',
  startsAt: day + 'T16:00:00Z', endsAt: day + 'T17:00:00Z', allDay: false, cancelled: false, category: 'PR',
  eventKey: null, organizerManaged: false, reference: 'signed-meeting', meetingLink: 'https://teams.microsoft.com/example',
};
const booked: TimetableEvent = {
  id: 'review', eventKey: 'pr-2', title: 'Progress Review 2', date: day, year: 2026, month: 11, dayOfMonth: 16,
  dayOfWeek: 2, startHour: 16, endHour: 17, priority: 'normal', type: 'review', source: 'progress-review', status: 'scheduled',
};

it('shows the Outlook appointment without the unlinked LMS review at the same time', () => {
  const local = { ...booked, learner: 'Jamie H (Test)', learnerId: '1' };
  const rows = mergeOutlookCalendar([local], [meeting], day, day);
  expect(rows).toHaveLength(1);
  expect(rows[0].title).toBe(meeting.title);
  expect(isUnlinkedOutlookMeeting(rows[0])).toBe(true);
  expect(rows[0].learnerId).toBeUndefined();
  const options = buildCoachSourceOptions(rows, rows);
  expect(options.find(chip => chip.value === 'all')?.count).toBe(1);
  expect(options.find(chip => chip.label === 'Progress Review')?.count).toBe(1);
  expect(options.some(chip => chip.label === 'Outlook meetings')).toBe(false);
});

it('keeps separate Outlook invitations at the same time and collapses copies of the same occurrence', () => {
  const first = { ...meeting, eventKey: booked.eventKey ?? null };
  const second = { ...first, id: 'second-occurrence' };
  const rows = mergeOutlookCalendar([booked], [first, second, first], day, day);
  expect(rows.map(row => row.outlook.id)).toEqual([first.id, second.id]);
  expect(new Set(rows.map(calendarCardKey)).size).toBe(2);
  expect(rows.every(row => row.eventKey === booked.eventKey)).toBe(true);
});

it('renders the linked occurrence once at its Outlook time with its LMS review identity', () => {
  const review = { ...booked, reviewTypeId: 'REVT-PROGRESS_REVIEW', reviewTypeName: 'Progress Review' };
  const rows = mergeOutlookCalendar([review], [{ ...meeting, clock: '15:00', category: 'MCM', eventKey: 'pr-2' }], day, day);
  expect(rows).toMatchObject([{ id: 'review', source: 'progress-review', startHour: 15, eventKey: 'pr-2' }]);
  const reviewFilters = buildCoachSourceOptions(rows, rows).filter(option => option.value.startsWith('review:'));
  expect(reviewFilters).toMatchObject([{ label: 'Progress Review', count: 1 }]);
});

it('shows an all-day occurrence once per applicable day, including a week boundary', () => {
  const rows = mergeOutlookCalendar([], [{ ...meeting, day: '2026-12-15', endDay: '2026-12-18',
    clock: '00:00', endClock: '00:00', allDay: true }], day, '2026-12-18');
  expect(rows.map(row => [row.date, row.startHour, row.endHour])).toEqual([[day, 0, 24], ['2026-12-17', 0, 24]]);
});
