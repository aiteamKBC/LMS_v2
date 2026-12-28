import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import type { CanonicalSelectedWeek, CanonicalWeek } from '@/api/weeklyLearning';
import type { LearnerComponentEntry } from '@/api/learnerDetail';
import { partitionHomeResources } from '../home/weeklyResources';
import { studioActivityHref } from '../learning/model';
import { isStudioNavigationOnly, studioActionableCounts } from '../week/presentation';
import { referenceActivity, referencePoint } from './model';
import { StudioActivityHost } from './StudioActivityHost';
import { StudioGuidance, StudioGuidanceProvider } from './StudioGuidance';
import { navigationGuidanceHtml } from './navigationGuidance';

const mocks = vi.hoisted(() => ({ guidance: vi.fn(), detail: vi.fn(), engine: vi.fn(), identity: { kind: 'commercial', id: '42' } }));
vi.mock('@/api/learnerDetail', () => ({ fetchLearnerDetail: mocks.detail }));
vi.mock('./studioGuidanceRead', () => ({ readStudioGuidance: mocks.guidance }));
vi.mock('@/hooks/useAuth', () => ({ useAuth: () => ({ auth: { account: { role: 'learner', subjectId: '42', learnerType: mocks.identity.kind } } }) }));
vi.mock('./context', () => ({ useReferenceStudio: () => ({ identity: mocks.identity }) }));
vi.mock('./PointReadingRoom', () => ({ PointReadingRoom: () => { mocks.engine(); return <p>Reading engine</p>; } }));
vi.mock('../media/StudioMediaRoom', () => ({ StudioMediaRoom: () => { mocks.engine(); return <p>Media engine</p>; } }));
vi.mock('../assessment/StudioQuizRoom', () => ({ StudioQuizRoom: () => { mocks.engine(); return <p>Quiz engine</p>; } }));
const activity = (id: string, extra = {}) => ({ id, title: id, type: 'reading', isQuiz: false, status: 'not-started' as const, expectedHours: 0,
  actualHours: null, durationMinutes: null, quizDuration: null, quizTimeUnit: null, ksbCodes: [], contentAvailable: true, ...extra });
const guide = (id: string, extra = {}) => activity(id, { studio: { navigationOnly: true }, ...extra });
const week = { id: 'slot:M:1', moduleId: 'M', weekId: 'W', title: 'Week', progress: 50, completedActivities: 2, totalActivities: 4 } as CanonicalWeek;
const selected = (activities: CanonicalSelectedWeek['activities']): CanonicalSelectedWeek => ({ weekId: week.id, activities, liveSession: null,
  summary: { otjhHours: 3, plannedOtjhHours: 4, ksbCount: 7, achievedKsbCount: 2, untimedActivities: 0 } });
afterEach(() => { cleanup(); vi.clearAllMocks(); vi.unstubAllGlobals(); });

it.each([
  'MOD-20260912133526796221', 'MOD-20260916132543446957B40D238B7516',
  'MOD-20261001110237531696ACBE5C3BB08E', 'MOD-20261205191403789707342B16AD810F',
].flatMap(moduleId => ['commercial', 'apprenticeship'].map(kind => ({ moduleId, kind }))))(
  'hides weekly and Point guidance only in Risk ($moduleId, $kind)', async ({ moduleId, kind }) => {
    mocks.identity.kind = kind;
    const assigned = selected([guide('G1'), guide('G2'), activity('R')]);
    const before = JSON.stringify(assigned);
    mocks.guidance.mockResolvedValue({ resourceUrls: [], components: [
      { componentId: 'G1', contentHtml: '<p>Weekly instructions</p>' },
      { componentId: 'G2', contentHtml: '<p>Point instructions</p>' },
    ] });
    const content = (currentModuleId: string) => <StudioGuidanceProvider week={{ ...week, moduleId: currentModuleId }} selected={assigned}>
      <StudioGuidance ids={['G1']} title="Week" /><StudioGuidance ids={['G2']} title="Point" />
      <p>Assigned learning materials</p>
    </StudioGuidanceProvider>;
    const page = render(content(moduleId));
    expect(screen.queryByRole('region', { name: /Learning guidance/ })).toBeNull();
    expect(screen.queryByText('Learning guidance')).toBeNull();
    expect(screen.getByText('Assigned learning materials')).toBeVisible();
    expect(mocks.guidance).not.toHaveBeenCalled();
    expect(mocks.detail).not.toHaveBeenCalled();
    expect(JSON.stringify(assigned)).toBe(before);

    page.rerender(content('MOD-KBC-PMP-M01-SMR'));
    expect(await screen.findByText('Weekly instructions')).toBeVisible();
    expect(screen.getByText('Point instructions')).toBeVisible();
    page.rerender(content(moduleId));
    expect(screen.queryByRole('region', { name: /Learning guidance/ })).toBeNull();
    expect(mocks.guidance).toHaveBeenCalledTimes(2);
  },
);

it('requires the explicit boolean, independent of title, type, optional or required flags', () => {
  for (const value of [undefined, false, 'true', 1, null]) expect(isStudioNavigationOnly(activity('Week overview', { studio: { navigationOnly: value }, optional: true, required: false }))).toBe(false);
  for (const type of ['reading', 'audio', 'video', 'quiz', 'reflection']) expect(isStudioNavigationOnly(guide('No title clues', { type }))).toBe(true);
});

it('removes guides from all activities, standalone Points and counts while preserving original progress', () => {
  const original = selected([guide('overview', { sourceContentType: 'chapter_reading', status: 'completed' }), guide('section', { pointNumber: 1 }),
    guide('standalone'), activity('optional', { optional: true, required: false, pointNumber: 1, status: 'completed' }), activity('real', { title: 'Week overview' })]);
  const snapshot = JSON.stringify({ week, original });
  const result = partitionHomeResources(week, original, { weeks: { W: { moduleId: 'M', points: [
    { id: 'INTRO', title: 'Live & Overview', componentIds: ['overview'] },
    { id: 'POINT', title: 'Topic', componentIds: ['section', 'optional'] },
    { id: 'GUIDE', title: 'Navigation', componentIds: ['standalone'] },
  ] } } });
  expect(result.groups.map(group => group.point?.id)).toEqual(['POINT']);
  expect(result.groups[0].guidance?.map(item => item.id)).toEqual(['section']);
  expect(result.guidance.map(item => item.id)).toEqual(['overview', 'standalone']);
  expect(referencePoint(result.groups[0], 0).activities.map(item => item.id)).toEqual(['optional']);
  expect(referencePoint({ ...result.groups[0], activities: result.groups[0].activities.map(item => ({ ...item, pointNumber: undefined })) }, 0).number).toBe(1);
  expect(result.other.map(item => item.id)).toEqual(['real']);
  expect(Object.values(result.resources).flat()).toEqual([]);
  expect(studioActionableCounts(original.activities)).toEqual({ total: 2, completed: 1 });
  expect(JSON.stringify({ week, original })).toBe(snapshot);
  expect(studioActivityHref('commercial', '42', original.activities[0], 'Week')).toBeNull();
});

it('attaches an ungrouped numbered guide only to its unique canonical Point and preserves guidance without grouping', () => {
  const original = selected([guide('G', { pointNumber: 2 }), activity('R', { pointNumber: 2 })]);
  const points = { weeks: { W: { moduleId: 'M', points: [{ id: 'P', title: 'Topic', componentIds: ['R'] }] } } };
  expect(partitionHomeResources(week, original, points).groups[0].guidance?.map(item => item.id)).toEqual(['G']);
  const noPoints = partitionHomeResources(week, original, null);
  expect(noPoints.guidance.map(item => item.id)).toEqual(['G']);
  expect(noPoints.other.map(item => item.id)).toEqual(['R']);
  expect(partitionHomeResources({ ...week, moduleId: 'ANOTHER' }, original, points).groups).toEqual([]);
});

it.each(['reading', 'audio', 'video', 'quiz', 'reflection'])('never mounts an activity engine for navigation-only %s', type => {
  render(<StudioActivityHost activity={referenceActivity(guide('G', { type, isQuiz: type === 'quiz', sourceReadingComponentIds: ['R'] }))}
    week={week} readings={[]} onClose={vi.fn()} onOpen={vi.fn()} />);
  expect(mocks.engine).not.toHaveBeenCalled();
  expect(document.body.textContent).toBe('');
});

it('preserves authored text and unique attachments, deduplicates exact links and blocks guide activity links', () => {
  const component = { component: 'Guide', module: 'M', week: 'W', expectedOtjh: 0,
    contentHtml: '<p>Read carefully and compare both sources.</p><ul><li><a href="/same.pdf">Repeated file</a></li><li><a href="/unique.pdf">Useful appendix</a></li></ul><p>Use <a href="/unique.pdf">the appendix</a> to check assumptions.</p><a href="/studio/week/M/W?activity=G">Guide activity</a><iframe title="Educational recording" src="https://example.test/media"></iframe>',
    files: [{ url: '/extra.pdf', fileName: 'Extra notes', size: 0, contentType: 'application/pdf' }] } as LearnerComponentEntry;
  const seen = new Set([new URL('/same.pdf', window.location.origin).href]);
  const html = navigationGuidanceHtml(component, seen, new Set(['G']));
  const page = render(<div dangerouslySetInnerHTML={{ __html: html }} />);
  expect(screen.getByText('Read carefully and compare both sources.')).toBeVisible();
  expect(screen.queryByRole('link', { name: 'Repeated file' })).toBeNull();
  expect(screen.getByRole('link', { name: 'Useful appendix' })).toHaveAttribute('href', '/unique.pdf');
  expect(screen.getByText('Use the appendix to check assumptions.')).toBeVisible();
  expect(screen.queryByRole('link', { name: 'Guide activity' })).toBeNull();
  expect(screen.getByRole('link', { name: 'Extra notes' })).toBeVisible();
  expect(screen.getByRole('link', { name: 'Educational recording' })).toBeVisible();
  expect(page.container.querySelector('iframe,audio,video')).toBeNull();
});

it.each(['commercial', 'apprenticeship'])('loads scoped %s guidance read-only and keeps multiple unique guide resources', async kind => {
  mocks.identity.kind = kind;
  const components = [
    { componentId: 'G1', moduleId: 'M', weekId: 'W', contentHtml: '<p>Weekly instructions</p><a href="/real.pdf">Already assigned</a><a href="/unique.pdf">Unique guide link</a>' },
    { componentId: 'G2', moduleId: 'M', weekId: 'W', contentHtml: '<p>Point instructions</p><a href="/unique.pdf">Repeated guide link</a><a href="/other.pdf">Other resource</a>' },
    { componentId: 'R', moduleId: 'M', weekId: 'W', resourceUrl: '/real.pdf' },
    { componentId: 'FOREIGN', moduleId: 'OTHER', weekId: 'W', resourceUrl: '/other.pdf' },
  ];
  mocks.guidance.mockImplementation((_kind, _id, _module, _week, ids: string[]) => Promise.resolve({
    components: components.filter(component => ids.includes(component.componentId)), resourceUrls: ['/real.pdf'],
  }));
  render(<StudioGuidanceProvider week={week} selected={selected([guide('G1'), guide('G2'), activity('R')])}>
    <StudioGuidance ids={['G1']} title="Week" /><StudioGuidance ids={['G2']} title="Point" />
  </StudioGuidanceProvider>);
  expect(await screen.findByText('Weekly instructions')).toBeVisible();
  expect(screen.getByText('Point instructions')).toBeVisible();
  expect(screen.getAllByRole('link').map(link => link.getAttribute('href'))).toEqual(['/unique.pdf', '/other.pdf']);
  expect(mocks.guidance.mock.calls).toEqual([[kind, '42', 'M', 'W', ['G1'], false], [kind, '42', 'M', 'W', ['G2'], false]]);
  expect(mocks.detail).not.toHaveBeenCalled();
  expect(mocks.engine).not.toHaveBeenCalled();
});

it('rejects foreign module guidance and drops stale content when the selected week changes', async () => {
  mocks.guidance.mockResolvedValue({ resourceUrls: [], components: [{ componentId: 'G', moduleId: 'M', weekId: 'W', contentHtml: '<p>Own instructions</p>' }] });
  const page = render(<StudioGuidanceProvider week={week} selected={selected([guide('G')])}><StudioGuidance ids={['G']} title="Week" /></StudioGuidanceProvider>);
  expect(await screen.findByText('Own instructions')).toBeVisible();
  mocks.guidance.mockRejectedValue(new Error('The assigned guidance could not be loaded or verified.'));
  page.rerender(<StudioGuidanceProvider week={{ ...week, moduleId: 'OTHER' }} selected={selected([guide('G')])}><StudioGuidance ids={['G']} title="Week" /></StudioGuidanceProvider>);
  expect(screen.queryByText('Own instructions')).toBeNull();
  expect(await screen.findByRole('alert')).toHaveTextContent('could not be loaded or verified');
  expect(within(screen.getByRole('alert')).getByRole('button', { name: 'Retry guidance' })).toBeVisible();
});

it('does not request hidden Point guidance or any learner detail, and retries only the visible guide', async () => {
  const observers: { callback: (entries: IntersectionObserverEntry[]) => void; target?: Element }[] = [];
  vi.stubGlobal('IntersectionObserver', class {
    item: typeof observers[number];
    constructor(callback: (entries: IntersectionObserverEntry[]) => void) { this.item = { callback }; observers.push(this.item); }
    observe(target: Element) { this.item.target = target; }
    disconnect() {}
  });
  mocks.guidance.mockRejectedValueOnce(new Error('Guidance unavailable')).mockResolvedValue({ resourceUrls: [],
    components: [{ componentId: 'G1', moduleId: 'M', weekId: 'W', contentHtml: '<p>Visible instructions</p>' }] });
  render(<StudioGuidanceProvider week={week} selected={selected([guide('G1'), guide('G2')])}>
    <StudioGuidance ids={['G1']} title="Week" /><StudioGuidance ids={['G2']} title="Hidden Point" />
  </StudioGuidanceProvider>);
  expect(mocks.guidance).not.toHaveBeenCalled();
  const top = observers.find(item => item.target?.getAttribute('aria-label') === 'Learning guidance: Week')!;
  act(() => top.callback([{ isIntersecting: true } as IntersectionObserverEntry]));
  expect(await screen.findByRole('alert')).toHaveTextContent('Guidance unavailable');
  fireEvent.click(screen.getByRole('button', { name: 'Retry guidance' }));
  expect(await screen.findByText('Visible instructions')).toBeVisible();
  await waitFor(() => expect(mocks.guidance).toHaveBeenCalledTimes(2));
  expect(mocks.guidance.mock.calls.map(call => [call[4], call[5]])).toEqual([[['G1'], false], [['G1'], true]]);
  expect(mocks.detail).not.toHaveBeenCalled();
  expect(mocks.engine).not.toHaveBeenCalled();
});

it('starts observing guidance when Point membership arrives after the page', async () => {
  mocks.guidance.mockResolvedValue({ resourceUrls: [], components: [
    { componentId: 'G', moduleId: 'M', weekId: 'W', contentHtml: '<p>Late Point instructions</p>' },
  ] });
  const content = (ids: string[]) => <StudioGuidanceProvider week={week} selected={selected([guide('G')])}>
    <StudioGuidance ids={ids} title="Point" />
  </StudioGuidanceProvider>;
  const page = render(content([]));
  expect(mocks.guidance).not.toHaveBeenCalled();
  page.rerender(content(['G']));
  expect(await screen.findByText('Late Point instructions')).toBeVisible();
  expect(mocks.guidance).toHaveBeenCalledTimes(1);
});
