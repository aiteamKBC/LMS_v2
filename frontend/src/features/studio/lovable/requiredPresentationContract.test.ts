import { expect, it } from 'vitest';
import fixtures from '@/test/requiredPresentationFixtures.json';
import type { CanonicalSelectedWeek, CanonicalWeek } from '@/api/weeklyLearning';
import { partitionHomeResources } from '../home/weeklyResources';
import { requiredWeekProgress } from './requiredWeekProgress';
import { assignedWeeklyPoster } from '../home/weeklyPoster';

// Bound the test-table type rather than expanding every JSON row combination
// through Vitest's generic overloads.
const contracts: { name: string; moduleId: string; weekId: string; expected: string[];
  activities: { id: string; type: string; expectedHours: number; [key: string]: unknown }[];
  points: { id: string; title: string; componentIds: string[] }[] }[] = fixtures;

it.each(contracts)('keeps the existing Required Only classification: $name', fixture => {
  const week = { moduleId: fixture.moduleId, weekId: fixture.weekId } as CanonicalWeek;
  const selected = { activities: fixture.activities.map(row => ({
    title: row.id, isQuiz: row.type === 'quiz', status: 'not-started', actualHours: null,
    durationMinutes: null, quizDuration: null, quizTimeUnit: null, ksbCodes: [], ...row,
  })) } as CanonicalSelectedWeek;
  const plan = { weeks: { [fixture.weekId]: { moduleId: fixture.moduleId, points: fixture.points } } };
  const partition = partitionHomeResources(week, selected, plan);
  expect(requiredWeekProgress(selected, [...partition.groups, ...partition.caseStudies], assignedWeeklyPoster(selected)?.componentId).requiredIds).toEqual(new Set(fixture.expected));
});
