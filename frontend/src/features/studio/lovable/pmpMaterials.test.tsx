import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import type { CanonicalSelectedWeek, CanonicalWeek } from '@/api/weeklyLearning';
import { partitionHomeResources } from '../home/weeklyResources';
import { referencePoint, referenceActivity } from './model';
import { PointSection, type ActivityHandlers } from './PointSection';

vi.mock('./PointGuidance', () => ({ PointGuidance: () => null }));
vi.mock('./QuizCard', () => ({ QuizCard: ({ activity }: { activity: { id: string; canonical: { contentAvailable: boolean } } }) =>
  <article data-component-id={activity.id}><button disabled={!activity.canonical.contentAvailable}>Open quiz</button></article> }));
const handlers: ActivityHandlers = { onVideo: vi.fn(), onAudio: vi.fn(), onOther: vi.fn(), onReading: vi.fn(), onQuiz: vi.fn(), onReflection: vi.fn() };
const week = { id: 'slot:M:24', moduleId: 'M', weekId: 'W', title: 'Session 24' } as CanonicalWeek;
// The verified authoring shape: 3 x (deck, reading, quiz, podcast, uploaded
// video, embedded video). Synthetic IDs and availability; no learner progress.
const materials = Array.from({ length: 3 }, (_, point) => ['powerpoint', 'reading', 'quiz', 'podcast', 'video', 'video'].map((type, i) => ({
  id: `P${point + 1}-${i}`, title: `P${point + 1} material ${i}`, type, isQuiz: type === 'quiz',
  status: 'not-started' as const, expectedHours: null, actualHours: null, durationMinutes: null,
  quizDuration: null, quizTimeUnit: null, ksbCodes: [], contentAvailable: type !== 'quiz',
}))).flat();
const selected: CanonicalSelectedWeek = { weekId: week.id, activities: materials, liveSession: null,
  summary: { ksbCount: 0, achievedKsbCount: 0, otjhHours: null, plannedOtjhHours: 0, untimedActivities: 0 } };
afterEach(cleanup);

it.each([false, true])('renders all 18 in order without Point metadata and preserves canonical quiz availability (%s)', available => {
  const result = partitionHomeResources(week, { ...selected, activities: materials.map(a => a.type === 'quiz' ? { ...a, contentAvailable: available } : a) }, null);
  expect(result.groups).toEqual([]);
  expect(Object.values(result.resources).flat()).toEqual([]);
  const page = render(<PointSection point={{ id: 'other', number: null, title: 'Assigned activities', activities: result.other.map(referenceActivity), group: { point: null, activities: result.other } }} handlers={handlers} />);
  expect([...page.container.querySelectorAll('[data-component-id]')].map(el => el.getAttribute('data-component-id'))).toEqual(materials.map(a => a.id));
  expect(screen.getAllByRole('button', { name: 'Open quiz' })).toHaveLength(3);
  screen.getAllByRole('button', { name: 'Open quiz' }).forEach(button => available ? expect(button).toBeEnabled() : expect(button).toBeDisabled());
  expect(screen.getAllByText('Assigned reading')).toHaveLength(3);
  expect(screen.getAllByText('PowerPoint presentation')).toHaveLength(3);
});

it.each([['M', 'W'], ['ANOTHER-MODULE', 'ANOTHER-WEEK']])('groups categories inside each verified Point for %s/%s without changing membership', (moduleId, weekId) => {
  const points = [1, 2, 3].map((n, i) => ({ id: `point-${n}`, title: `Topic ${n}`, componentIds: materials.slice(i * 6, i * 6 + 6).map(a => a.id) }));
  const before = JSON.stringify(selected);
  const result = partitionHomeResources({ ...week, moduleId, weekId }, selected, { weeks: { [weekId]: { moduleId, points } } });
  expect(result.groups.map(g => g.activities.length)).toEqual([6, 6, 6]);
  expect(result.other).toEqual([]);
  const page = render(<>{result.groups.map((g, i) => <PointSection key={g.point?.id} point={referencePoint(g, i)} handlers={handlers} />)}</>);
  for (const n of [1, 2, 3]) {
    const section = page.container.querySelector(`[data-point-id="point-${n}"]`)!;
    expect([...section.querySelectorAll('[data-component-id]')].map(el => el.getAttribute('data-component-id')))
      .toEqual([0, 1, 3, 4, 5, 2].map(i => `P${n}-${i}`));
  }
  const renderedIds = [...page.container.querySelectorAll('[data-component-id]')].map(el => el.getAttribute('data-component-id'));
  expect([...renderedIds].sort()).toEqual(materials.map(a => a.id).sort());
  expect(new Set(renderedIds).size).toBe(materials.length);
  expect(JSON.stringify(selected)).toBe(before);
  expect(page.container.querySelectorAll('[data-point-id]')).toHaveLength(3);
});
