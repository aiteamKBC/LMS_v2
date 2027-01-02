import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { PointSection, type ActivityHandlers } from './PointSection';
import { referenceActivity, type Point } from './model';

vi.mock('./PointGuidance', () => ({ PointGuidance: () => <p>Authored guidance</p> }));
vi.mock('./QuizCard', () => ({ QuizCard: ({ activity }: { activity: { id: string; title: string } }) => <article data-component-id={activity.id}>{activity.title}</article> }));
const handlers: ActivityHandlers = { onVideo: vi.fn(), onAudio: vi.fn(), onOther: vi.fn(), onReading: vi.fn(), onQuiz: vi.fn(), onReflection: vi.fn() };
function point(statuses: ('completed' | 'not-started' | 'in-progress')[]): Point {
  return { id: 'P1', number: 1, title: 'Decision-focused reviews', group: { point: { id: 'P1', title: 'Point 1', componentIds: [] }, activities: [] },
    activities: statuses.map((status, index) => referenceActivity({ id: `R${index}`, title: `Reading ${index}`, type: 'reading', isQuiz: false, status,
      expectedHours: null, actualHours: null, durationMinutes: null, quizDuration: null, quizTimeUnit: null, ksbCodes: [], contentAvailable: true })) };
}
afterEach(cleanup);

it.each([true, false])('keeps additional Point recordings accessible when Reading Room availability is %s', available => {
  const p = point(['completed']);
  p.activities[0].canonical.contentAvailable = available;
  const audio = referenceActivity({ ...p.activities[0].canonical, id: 'EXTRA', title: 'Source examples', type: 'podcast',
    sourceReadingComponentIds: [], additionalPointReadingRoomIds: ['R0'], contentAvailable: true, status: 'not-started' });
  p.activities.push(audio);
  const before = JSON.stringify(p);
  const page = render(<PointSection point={p} handlers={handlers} />);
  expect(screen.queryByRole('heading', { name: /^Audio/ })).toBeNull();
  expect(screen.getByText('1/2')).toBeVisible();
  expect(screen.getByText('50%')).toBeVisible();
  if (available) {
    expect(page.container.querySelector('[data-component-id="EXTRA"]')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Read' }));
    expect(handlers.onReading).toHaveBeenCalledWith(p.activities[0], p.id);
  } else {
    fireEvent.click(screen.getByText('Unmatched assigned conversations (1)'));
    fireEvent.click(screen.getByRole('button', { name: 'Source examples' }));
    expect(handlers.onAudio).toHaveBeenCalledWith(audio);
  }
  expect(JSON.stringify(p)).toBe(before);
});

it('removes a resolved Stakeholder audiobook card and empty Audio heading without changing Point progress', () => {
  const p = point(['completed']);
  p.activities[0] = referenceActivity({ ...p.activities[0].canonical, id: 'COMP-M01-W02-P01-READING', sourceContentType: 'point_reading' });
  p.activities.push(referenceActivity({ ...p.activities[0].canonical, id: 'COMP-M01-W02-P01-AUDIOBOOK', type: 'podcast',
    title: 'Alice and George audiobook', sourceContentType: 'audiobook', sourceReadingComponentIds: ['COMP-M01-W02-P01-READING'],
    expectedHours: 0, status: 'not-started' }));
  const before = JSON.stringify(p);
  const page = render(<PointSection point={p} handlers={handlers} />);
  expect(page.container.querySelector('[data-component-id="COMP-M01-W02-P01-AUDIOBOOK"]')).toBeNull();
  expect(screen.queryByRole('heading', { name: /^Audio/ })).toBeNull();
  expect(screen.getByText('1/2')).toBeVisible();
  expect(screen.getByText('50%')).toBeVisible();
  expect(JSON.stringify(p)).toBe(before);
});

it('starts a fully completed Point collapsed and permits manually reopening it', () => {
  const page = render(<PointSection point={point(['completed', 'completed'])} handlers={handlers} />);
  expect(screen.getByRole('button', { name: 'Expand Decision-focused reviews' })).toHaveAttribute('aria-expanded', 'false');
  expect(screen.getByText('100%')).toBeVisible();
  expect(screen.getByText('2/2')).toBeVisible();
  expect(screen.queryByText('Authored guidance')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Expand Decision-focused reviews' }));
  expect(screen.getByText('Authored guidance')).toBeVisible();
  // A background progress refresh must not undo the learner's manual choice.
  page.rerender(<PointSection point={point(['completed', 'completed'])} handlers={handlers} />);
  expect(screen.getByRole('button', { name: 'Collapse Decision-focused reviews' })).toHaveAttribute('aria-expanded', 'true');
});

it.each([[], ['not-started'], ['completed', 'in-progress'], ['completed', 'not-started', 'not-started', 'not-started']] as ('completed' | 'not-started' | 'in-progress')[][])('keeps incomplete or empty Points expanded: %j', (...statuses) => {
    render(<PointSection point={point(statuses)} handlers={handlers} />);
    expect(screen.getByRole('button', { name: 'Collapse Decision-focused reviews' })).toHaveAttribute('aria-expanded', 'true');
  });

it('does not collapse work mid-session when its completion refresh arrives', () => {
  const page = render(<PointSection point={point(['in-progress'])} handlers={handlers} />);
  page.rerender(<PointSection point={point(['completed'])} handlers={handlers} />);
  expect(screen.getByRole('button', { name: 'Collapse Decision-focused reviews' })).toHaveAttribute('aria-expanded', 'true');
});

it('preserves the default for other assigned sections using the shared component', () => {
  render(<PointSection point={point(['completed'])} handlers={handlers} label="Assigned resources" />);
  expect(screen.getByRole('button', { name: 'Collapse Decision-focused reviews' })).toHaveAttribute('aria-expanded', 'true');
});

it('groups Point categories in first-seen order with quizzes after materials and stable order within each category', () => {
  const p = point(['not-started']);
  const types = ['powerpoint', 'reading', 'quiz', 'podcast', 'video', 'powerpoint', 'reading'];
  p.activities = types.map((type, index) => referenceActivity({ ...p.activities[0].canonical, id: `C${index}`, title: `Material ${index}`, type }));
  const page = render(<PointSection point={p} handlers={handlers} />);
  expect([...page.container.querySelectorAll('[data-component-id]')].map(node => node.getAttribute('data-component-id'))).toEqual(['C0', 'C5', 'C1', 'C6', 'C3', 'C4', 'C2']);
  expect(screen.getAllByRole('heading', { level: 3 }).map(node => node.textContent)).toEqual(['PowerPoint presentations2', 'Readings2', 'Audio1', 'Videos1', 'Quizzes1']);
  expect(screen.getAllByText('PowerPoint presentation')).toHaveLength(2);
  fireEvent.click(screen.getAllByRole('button', { name: 'View slides' })[0]);
  expect(handlers.onOther).toHaveBeenCalledWith(p.activities[0]);
});

it('keeps a late Topic Explainer in the same Videos section without changing canonical values or filtered progress', () => {
  const p = point(['completed']);
  const rows = [
    ['narrated-video', 'Narrated PowerPoint Video', 'video'],
    ['pram', 'PRAM Reading', 'reading'],
    ['book', 'KBC Book Reading', 'reading'],
    ['quiz', 'Quiz', 'quiz'],
    ['explainer', 'Topic Explainer Video', 'video'],
  ]; // Stored display orders: 14, 15, 16, 19, 20. No database changes.
  p.activities = rows.map(([id, title, type], index) => referenceActivity({ ...p.activities[0].canonical,
    id, title, type, pointNumber: 1, status: index === 0 ? 'completed' : 'not-started', expectedHours: .5, actualHours: index === 0 ? .5 : 0 }));
  const before = JSON.stringify(p);
  const page = render(<PointSection point={p} handlers={handlers} />);
  const ids = () => [...page.container.querySelectorAll('[data-component-id]')].map(node => node.getAttribute('data-component-id'));
  expect(ids()).toEqual(['narrated-video', 'explainer', 'pram', 'book', 'quiz']);
  expect(screen.getAllByRole('heading', { level: 3 }).map(node => node.textContent)).toEqual(['Videos2', 'Readings2', 'Quizzes1']);
  fireEvent.click(screen.getByRole('button', { name: 'Watch Topic Explainer Video' }));
  expect(handlers.onVideo).toHaveBeenCalledWith(p.activities[4]);
  fireEvent.click(screen.getAllByRole('button', { name: /^Read$/ })[1]);
  expect(handlers.onReading).toHaveBeenCalledWith(p.activities[2], p.id);
  page.rerender(<PointSection point={p} handlers={handlers} visibleActivityIds={new Set(['explainer', 'quiz'])} />);
  expect(ids()).toEqual(['explainer', 'quiz']);
  expect(screen.queryByRole('heading', { name: /^Readings/ })).toBeNull();
  expect(screen.getByText('1/5')).toBeVisible();
  expect(screen.getByText('20%')).toBeVisible();
  expect(JSON.stringify(p)).toBe(before);
});

it('keeps unmatched narration reachable without creating a standalone audio card or hiding it', () => {
  const p = point(['not-started']);
  const linked = referenceActivity({ ...p.activities[0].canonical, id: 'LINKED', title: 'Linked recording', type: 'podcast', sourceReadingComponentIds: ['R0'] });
  const unmatched = referenceActivity({ ...linked.canonical, id: 'UNMATCHED', title: 'Unmatched recording', sourceReadingComponentIds: ['OTHER-WEEK'] });
  p.activities.push(linked, unmatched);
  const page = render(<PointSection point={p} handlers={handlers} />);
  expect(screen.queryByRole('button', { name: 'Listen to Linked recording' })).toBeNull();
  expect(screen.queryByRole('button', { name: 'Listen to Unmatched recording' })).toBeNull();
  fireEvent.click(screen.getByText('Unmatched assigned conversations (1)'));
  fireEvent.click(screen.getByRole('button', { name: 'Unmatched recording' }));
  expect(handlers.onAudio).toHaveBeenCalledWith(unmatched);
  expect(page.container.querySelectorAll('[data-component-id="UNMATCHED"]')).toHaveLength(1);
});
