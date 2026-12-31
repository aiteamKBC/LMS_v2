import { describe, expect, it } from 'vitest';
import type { CanonicalSelectedWeek, CanonicalWeek } from '@/api/weeklyLearning';
import { formatStudioUpcomingDate, studioContinueState, studioHomeResources, studioUpcomingType } from './model';

const week = (completedActivities: number, totalActivities: number, progress = 0) => ({
  id: 'M1:2', moduleId: 'M1', weekId: 'W2', weekNumber: 2, slotNumber: 2,
  kind: 'live-session', title: 'Week 2', startDate: '2026-12-02', endDate: '2026-12-08',
  status: 'current', progress, completedActivities, totalActivities,
  attendance: 'unmarked', sessionState: 'unscheduled', holidayNote: '', holidays: [],
}) as CanonicalWeek;

const selected = (activities: CanonicalSelectedWeek['activities']): CanonicalSelectedWeek => ({
  weekId: 'M1:2', summary: { ksbCount: 0, achievedKsbCount: 0, otjhHours: 0, plannedOtjhHours: 0, untimedActivities: 0 },
  liveSession: null, activities,
});

const activity = (id: string, type: string, contentAvailable = true) => ({
  id, title: id, type, isQuiz: false, status: 'not-started', expectedHours: null, actualHours: null,
  durationMinutes: null, quizDuration: null, quizTimeUnit: null, ksbCodes: [], contentAvailable,
}) as CanonicalSelectedWeek['activities'][number];

describe('Studio Home presentation selectors', () => {
  it.each([
    [week(0, 3), 'Start learning'],
    [week(1, 3, 33), 'Continue learning'],
    [week(3, 3, 100), 'Review completed week'],
    [week(0, 0), 'Open week overview'],
  ])('uses canonical completion counts without choosing a resume activity', (input, label) => {
    expect(studioContinueState(input).label).toBe(label);
  });

  it('keeps only available, explicitly typed reading and audio resources', () => {
    expect(studioHomeResources(selected([
      activity('Reading', 'reading'), activity('Podcast', 'podcast'), activity('Audio', 'audio'),
      activity('Video', 'video'), activity('Unavailable', 'reading', false),
    ])).map(item => [item.title, item.typeLabel])).toEqual([
      ['Reading', 'Reading'], ['Podcast', 'Podcast'], ['Audio', 'Audio'],
    ]);
  });

  it('formats existing upcoming types and UK dates without adding policy', () => {
    expect(studioUpcomingType({ id: '1', type: 'session', title: 'Live', date: '2026-12-08T10:00:00Z' })).toBe('Learning session');
    expect(studioUpcomingType({ id: '2', type: 'review', title: 'Review', date: '2026-12-09', booked: false })).toBe('Review to be booked');
    expect(formatStudioUpcomingDate('2026-12-08')).toBe('8 Dec');
  });
});
