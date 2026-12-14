import { describe, expect, it } from 'vitest';
import type { CanonicalSelectedWeek, CanonicalWeek } from '@/api/weeklyLearning';
import {
  adjacentStudioPoints,
  adjacentStudioWeeks,
  formatStudioWeekRange,
  studioActivityHref,
  studioActivityStudioHref,
  studioPointHref,
  studioWeekGroups,
  studioWeekHref,
} from './model';

const week = (slotNumber: number, changes: Partial<CanonicalWeek> = {}): CanonicalWeek => ({
  id: `M1:${slotNumber}`,
  moduleId: 'M1',
  weekId: `W${slotNumber}`,
  weekNumber: slotNumber,
  slotNumber,
  kind: 'live-session',
  title: `Week ${slotNumber}`,
  startDate: `2026-12-${String(slotNumber).padStart(2, '0')}`,
  endDate: `2026-12-${String(slotNumber + 6).padStart(2, '0')}`,
  status: 'current',
  progress: 0,
  completedActivities: 0,
  totalActivities: 0,
  attendance: 'unmarked',
  sessionState: 'unscheduled',
  holidayNote: '',
  holidays: [],
  ...changes,
});

const activity = (id: string, changes: Partial<CanonicalSelectedWeek['activities'][number]> = {}) => ({
  id,
  title: id,
  type: 'reading',
  isQuiz: false,
  status: 'not-started' as const,
  expectedHours: null,
  actualHours: null,
  durationMinutes: null,
  quizDuration: null,
  quizTimeUnit: null,
  ksbCodes: [],
  contentAvailable: true,
  ...changes,
});

const selected: CanonicalSelectedWeek = {
  weekId: 'M1:2',
  summary: { ksbCount: 0, achievedKsbCount: 0, otjhHours: 0, plannedOtjhHours: 0, untimedActivities: 0 },
  liveSession: null,
  activities: [activity('A'), activity('B'), activity('C')],
};

describe('Studio learning model', () => {
  it('preserves Point order and keeps unmatched assigned activities available', () => {
    const groups = studioWeekGroups(week(2), selected, { weeks: {
      W2: { moduleId: 'M1', points: [
        { id: 'P2', title: 'Second Point', componentIds: ['B'] },
        { id: 'P1', title: 'First Point', componentIds: ['A'] },
      ] },
    } });
    expect(groups.map(group => group.point?.id ?? null)).toEqual(['P2', 'P1', null]);
    expect(groups.map(group => group.activities.map(item => item.id))).toEqual([['B'], ['A'], ['C']]);
  });

  it('shows all activities as ungrouped when no Point configuration exists', () => {
    const groups = studioWeekGroups(week(2), selected, null);
    expect(groups).toHaveLength(1);
    expect(groups[0].point).toBeNull();
    expect(groups[0].activities.map(item => item.id)).toEqual(['A', 'B', 'C']);
  });

  it('scopes authored Points to the selected canonical week', () => {
    const groups = studioWeekGroups(week(2), selected, { weeks: {
      W1: { moduleId: 'M1', points: [{ id: 'OTHER_WEEK', title: 'Other week', componentIds: [] }] },
      W2: { moduleId: 'M1', points: [{ id: 'CURRENT', title: 'Current week', componentIds: ['A'] }] },
    } });
    expect(groups.map(group => group.point?.id ?? null)).toEqual(['CURRENT', null]);
  });

  it('preserves authored empty Points and navigates only across configured Points', () => {
    const groups = studioWeekGroups(week(2), selected, { weeks: {
      W2: { moduleId: 'M1', points: [
        { id: 'EMPTY', title: 'Empty Point', componentIds: [] },
        { id: 'P1', title: 'First Point', componentIds: ['A'] },
      ] },
    } });
    expect(groups.map(group => group.point?.id ?? null)).toEqual(['EMPTY', 'P1', null]);
    expect(groups[0].activities).toEqual([]);
    expect(adjacentStudioPoints(groups, 'EMPTY')).toEqual({ previous: null, next: groups[1] });
    expect(adjacentStudioPoints(groups, 'P1')).toEqual({ previous: groups[0], next: null });
    expect(studioPointHref(week(2), 'Point / 1')).toBe('/studio/week/M1/slot%3AM1%3A2/point/Point%20%2F%201');
  });

  it('keeps navigation inside the canonical module spine', () => {
    const weeks = [week(1), week(2), week(1, { moduleId: 'M2', id: 'M2:1', weekId: 'M2W1' }), week(3)];
    expect(adjacentStudioWeeks(weeks, 'M1', 'slot:M1:2')).toEqual({ previous: weeks[0], next: weeks[3] });
    expect(studioWeekHref(weeks[1])).toBe('/studio/week/M1/slot%3AM1%3A2');
  });

  it('uses established authorized learner destinations and blocks unavailable content', () => {
    expect(studioActivityHref('commercial', '125', activity('READ'), 'Week 2'))
      .toBe('/learner/component/commercial/125/READ?week=Week%202');
    expect(studioActivityHref('apprenticeship', '42', activity('VID', { type: 'video', videoUrl: 'https://video.test' }), 'Week 2'))
      .toBe('/learner/video/apprenticeship/42/VID?week=Week%202');
    expect(studioActivityHref('commercial', '125', activity('QUIZ', { isQuiz: true, quizId: 9 }), 'Week 2'))
      .toBe('/learner/quiz/commercial/125/9?week=Week%202');
    expect(studioActivityHref('commercial', '125', activity('PRIVATE', { contentAvailable: false }), 'Week 2')).toBeNull();
  });

  it('builds Studio activity routes without inventing a Point for ungrouped work', () => {
    expect(studioActivityStudioHref(week(2), 'READ', 'P1'))
      .toBe('/studio/week/M1/slot%3AM1%3A2/point/P1/activity/READ');
    expect(studioActivityStudioHref(week(2), 'OTHER'))
      .toBe('/studio/week/M1/slot%3AM1%3A2/activity/OTHER');
  });

  it('formats canonical week dates without using the machine timezone', () => {
    expect(formatStudioWeekRange('2026-12-02', '2026-12-08')).toBe('2 Dec – 8 Dec 2026');
  });
});
