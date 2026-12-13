import { cleanup, render, screen, within } from '@testing-library/react';
import { afterEach, expect, it } from 'vitest';
import { MemoryRouter } from 'react-router-dom';
import type { CanonicalSelectedWeek, CanonicalWeek } from '@/api/weeklyLearning';
import { StudioRequiredBadge } from './StudioRequiredBadge';
import { PointActivityCard } from '../point/PointActivityCard';
import { PointActivitySidebar } from '../point/PointActivitySidebar';
import { pointResources } from '../point/workspace';
import { StudioActivityList } from '../learning/StudioLearning';
import { StudioWeeklyResources } from './StudioWeeklyResources';
import { StudioAdjacentActivities } from './StudioActivityNavigation';
import { WeeklyRecordHours } from '../record/WeeklyRecordProgress';

afterEach(cleanup);
const activity: CanonicalSelectedWeek['activities'][number] = {
  id: 'REQUIRED', title: 'Required resource', type: 'video', isQuiz: false, status: 'completed',
  expectedHours: 1, actualHours: 0.5, durationMinutes: null, quizDuration: null, quizTimeUnit: null,
  ksbCodes: [], contentAvailable: true,
};
const optional = { ...activity, id: 'OPTIONAL', title: 'Optional resource', expectedHours: 0 };
const week: CanonicalWeek = { id: 'M1:1', moduleId: 'M1', slotNumber: 1, weekNumber: 1, kind: 'reading-week', title: 'Week 1',
  startDate: '', endDate: '', status: 'current', progress: 0, completedActivities: 0, totalActivities: 2,
  attendance: 'unmarked', sessionState: 'unscheduled', holidayNote: '', holidays: [] };

it.each([null, undefined, 0, -1, NaN, Infinity])('does not label unallocated or invalid hours (%s) as Required', hours => {
  const { container } = render(<StudioRequiredBadge hours={hours} />);
  expect(container).toBeEmptyDOMElement();
});
it.each([0.001, 1])('labels positive allocated hours (%s) without an interactive control', hours => {
  render(<StudioRequiredBadge hours={hours} />);
  expect(screen.getByText('Required')).toBeVisible();
  expect(screen.queryByRole('button')).toBeNull();
});
it.each(['not-started', 'in-progress', 'completed'] as const)('preserves Required for %s activities even when content is unavailable', status => {
  render(<MemoryRouter><PointActivityCard activity={{ ...activity, status, contentAvailable: false }} topic="" href="/activity" /></MemoryRouter>);
  expect(screen.getByText('Required')).toBeVisible();
  expect(screen.getByText('Content unavailable')).toBeVisible();
  expect(screen.queryByRole('link')).toBeNull();
});
it('uses the same allocation rule across cards, sidebar, week lists, related resources, record and adjacent navigation', () => {
  render(<MemoryRouter>
    <section aria-label="Cards"><PointActivityCard activity={activity} topic="" href="/required" /><PointActivityCard activity={optional} topic="" href="/optional" /></section>
    <PointActivitySidebar resources={pointResources([activity, optional])} activeId={activity.id} base="/point" topic="Topic" />
    <section aria-label="Week list"><StudioActivityList activities={[activity, optional]} identity={{ kind: 'commercial', id: '1' }} weekTitle="Week 1" /></section>
    <StudioWeeklyResources week={week} groups={[{ role: 'podcast', activities: [activity, optional] }]} />
    <WeeklyRecordHours week={{ weekId: week.id, liveSession: null, summary: { ksbCount: 0, achievedKsbCount: 0, otjhHours: 0, plannedOtjhHours: 1, untimedActivities: 1 }, activities: [activity, optional] }} />
    <StudioAdjacentActivities navigation={{ weekHref: '/week', pointHref: '/point', pointLabel: 'Topic', eyebrow: '', completionHref: null,
      previous: { href: '/required', title: activity.title, expectedHours: 1 }, next: { href: '/optional', title: optional.title, expectedHours: 0 } }} />
  </MemoryRouter>);
  expect(screen.getAllByText('Required')).toHaveLength(6);
  const sidebar = within(screen.getByRole('navigation', { name: 'Current Point activities' }));
  expect(sidebar.getByRole('link', { name: /Required resource/ })).toHaveAttribute('aria-current', 'page');
  expect(within(sidebar.getByRole('link', { name: /Optional resource/ })).queryByText('Required')).toBeNull();
  expect(screen.getByRole('link', { name: /Previous activity/ })).toHaveAttribute('href', '/required');
  expect(within(screen.getByRole('link', { name: /Next activity/ })).queryByText('Required')).toBeNull();
});
it('does not infer a requirement from quiz type, duration, completion, or time spent', () => {
  render(<MemoryRouter><PointActivityCard activity={{ ...optional, type: 'quiz', isQuiz: true, quizDuration: 30, actualHours: 2 }} topic="" href="/quiz" /></MemoryRouter>);
  expect(screen.queryByText('Required')).toBeNull();
  expect(screen.getByRole('link', { name: 'Start Quiz' })).toHaveAttribute('href', '/quiz');
});
