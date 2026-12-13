import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { useEffect, type ReactNode } from 'react';
import { MemoryRouter, Route, Routes, useNavigate, useLocation } from 'react-router-dom';
import StudioPointPage from './StudioPointPage';
import { StudioActivityNavigation, type StudioActivityNavigationData } from '../shared/StudioActivityNavigation';
import { pointResources, readingCompanions } from './workspace';
import type { CanonicalSelectedWeek, WeeklyLearningResponse } from '@/api/weeklyLearning';
import type { WebPointPlan } from '@/api/webWeekPoints';

const mocks = vi.hoisted(() => ({ state: {} as Record<string, unknown>, mounts: [] as string[], unmounts: [] as string[] }));
vi.mock('../home/useStudioHome', () => ({ useStudioHome: () => mocks.state }));
vi.mock('./PointOrientation', () => ({ PointOrientation: () => <p>Authored orientation</p> }));
function Engine({ componentId, resourceNavigation, navigation }: { componentId: string; resourceNavigation?: ReactNode; navigation: StudioActivityNavigationData }) {
  useEffect(() => { mocks.mounts.push(componentId); return () => { mocks.unmounts.push(componentId); }; }, [componentId]);
  return <><StudioActivityNavigation navigation={navigation} />{resourceNavigation}<div data-testid="engine">{componentId}</div></>;
}
vi.mock('../reading/StudioReadingRoom', () => ({ StudioReadingRoom: Engine }));
vi.mock('../media/StudioMediaRoom', () => ({ StudioMediaRoom: Engine }));
vi.mock('../assessment/StudioQuizRoom', () => ({ StudioQuizRoom: Engine }));
vi.mock('../assessment/StudioReflectionRoom', () => ({ StudioReflectionRoom: Engine }));

type Activity = CanonicalSelectedWeek['activities'][number];
const activity = (id: string, type = 'reading', extra = {}): Activity => ({ id, type, title: id, isQuiz: type === 'quiz', quizId: type === 'quiz' ? 7 : undefined,
  status: 'not-started', expectedHours: 1, actualHours: 0, durationMinutes: null, quizDuration: null, quizTimeUnit: null, ksbCodes: [], contentAvailable: true, ...extra });
const activities = [activity('GUIDE', 'reading', { pointNumber: 1, studio: { navigationOnly: true, guideTitle: 'Week 11 | 01 - Decision-focused reviews' } }), activity('READ1'), activity('READ2'), activity('VIDEO1', 'video'), activity('VIDEO2', 'video'), activity('AUDIO1', 'podcast'), activity('AUDIO2', 'podcast'), activity('AUDIO3', 'podcast'), activity('QUIZ', 'quiz')];
const week: WeeklyLearningResponse['weeks'][number] = { id: 'M1:13', moduleId: 'M1', weekId: 'W11', weekNumber: 13, slotNumber: 13, kind: 'live-session', title: 'Week 11', startDate: '2026-12-01', endDate: '2026-12-07', status: 'current', progress: 0, completedActivities: 0, totalActivities: 12, attendance: 'unmarked', sessionState: 'unscheduled', holidayNote: '', holidays: [] };
const plan: WeeklyLearningResponse = { modules: [{ id: 'M1', title: 'Risk Management' }], weeks: [week], selectedWeek: { weekId: week.id, summary: { ksbCount: 0, achievedKsbCount: 0, otjhHours: 0, plannedOtjhHours: 9, untimedActivities: 0 }, liveSession: null, activities: [...activities, activity('WEEKLY'), activity('CASE'), activity('OTHER')] } };
const points: WebPointPlan = { weeks: { W11: { moduleId: 'M1', points: [
  { id: 'LIVE', title: 'Live & Overview', componentIds: ['WEEKLY', 'READ1'] },
  { id: 'P1', title: 'Point 1', componentIds: activities.map(item => item.id) },
  { id: 'P2', title: 'An authored empty Point', componentIds: [] },
  { id: 'CASE', title: "Week's Case Study", componentIds: ['CASE'] },
  { id: 'OTHER', title: 'Other Assigned Activities', componentIds: ['OTHER'] },
] } } };
function state(kind = 'commercial') { return { identity: { kind, id: '125' }, weekly: { real: plan, loading: false, loadError: '', refresh: vi.fn() }, points: { data: points, loading: false, error: '', refresh: vi.fn() } }; }
const base = '/studio/week/M1/slot%3AM1%3A13/point/P1';
function Navigation() { const navigate = useNavigate(); return <><button onClick={() => navigate(-1)}>Browser back</button><output data-testid="location">{useLocation().pathname}{useLocation().search}</output></>; }
function view(path = base) { return render(<MemoryRouter initialEntries={[path]}><Routes><Route path="/studio/week/:moduleId/:weekId/point/:pointId" element={<StudioPointPage />} /><Route path="/studio/week/:moduleId/:weekId/point/:pointId/activity/:activityId" element={<StudioPointPage />} /></Routes><Navigation /></MemoryRouter>); }
beforeEach(() => { mocks.state = state(); mocks.mounts = []; mocks.unmounts = []; });
afterEach(() => { cleanup(); window.history.replaceState({}, '', '/'); });

describe('Studio Point workspace', () => {
  it('uses explicit reading links within the supplied assigned Point without title/type guessing', () => {
    const items = [activity('MATCH', 'podcast', { sourceReadingComponentIds: ['READ1'] }),
      activity('OTHER_READING', 'audio', { sourceReadingComponentIds: ['READ2'] }),
      activity('SAME_TITLE', 'podcast'), activity('UNAVAILABLE', 'audio', { sourceReadingComponentIds: ['READ1'], contentAvailable: false }),
      activity('VIDEO', 'video', { sourceReadingComponentIds: ['READ1'] })];
    expect(readingCompanions(items, 'READ1').map(item => item.id)).toEqual(['MATCH']);
    expect(readingCompanions([], 'READ1')).toEqual([]);
  });
  it.each(['READ1', 'VIDEO1', 'AUDIO1', 'QUIZ'])('places one navigation row above the Point header for %s', id => {
    view(`${base}?tab=${id === 'READ1' ? 'reading' : 'activities'}&resource=${id}`);
    const row = screen.getByRole('navigation', { name: 'Studio activity navigation' });
    expect(row.compareDocumentPosition(screen.getByRole('heading', { level: 1 })) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(within(row).getAllByRole('link')).toHaveLength(3);
    expect(within(row).getByRole('link', { name: 'All Point activities' })).toHaveAttribute('href', `${base}?tab=activities`);
    expect(within(row).getByRole('link', { name: 'Point Overview' })).toHaveAttribute('href', base);
    expect(within(row).getByRole('link', { name: 'Week Overview' })).toHaveAttribute('href', '/studio/week/M1/slot%3AM1%3A13');
    expect(screen.getByTestId('engine')).toHaveTextContent(id);
  });
  it.each(['commercial', 'apprenticeship'])('defaults to Overview with canonical title and eight actionable activities for %s', kind => {
    mocks.state = state(kind); view();
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Decision-focused reviews');
    expect(screen.getByLabelText('Point 1')).toHaveTextContent('01');
    expect(screen.getByRole('tab', { name: 'Overview' })).toHaveAttribute('aria-selected', 'true');
    expect(screen.getByText('0 of 8 activities complete')).toBeVisible();
    expect(screen.getByText('Authored orientation')).toBeVisible();
    expect(screen.queryByRole('link', { name: 'Read the original Section Guide' })).toBeNull();
    expect(screen.queryByText('VIDEO1')).toBeNull();
    expect(screen.queryByRole('link', { name: /Learning Record|Tab View/ })).toBeNull();
    expect(screen.queryByTestId('engine')).toBeNull();
  });
  it('preserves all eight actionable IDs once and excludes the guide from Reading Room', () => {
    view(); fireEvent.click(screen.getByRole('tab', { name: 'Reading Room' }));
    expect(screen.getByTestId('engine')).toHaveTextContent('READ1');
    const readings = within(screen.getByRole('navigation', { name: 'Point reading resources' })).getAllByRole('link');
    const readingIds = readings.map(link => link.closest('[data-component-id]')?.getAttribute('data-component-id'));
    expect(readings.map(link => link.textContent)).toEqual(['READ1Required', 'READ2Required']);
    fireEvent.click(screen.getByRole('tab', { name: 'Activities' }));
    expect(screen.getByRole('region', { name: 'Videos' })).toBeVisible();
    expect(screen.getByRole('region', { name: 'Podcasts and audio' })).toBeVisible();
    expect(screen.getByRole('region', { name: 'Knowledge checks and quizzes' })).toBeVisible();
    const cards = [...document.querySelectorAll('[data-component-id]')].map(item => item.getAttribute('data-component-id'));
    expect([...readingIds, ...cards]).toEqual(activities.filter(item => item.id !== 'GUIDE').map(item => item.id));
    expect(screen.queryByText('CASE')).toBeNull(); expect(screen.queryByText('WEEKLY')).toBeNull();
  });
  it.each([`${base}?tab=reading&resource=GUIDE`, `${base}/activity/GUIDE`])('does not mount an activity engine for a navigation-only direct link: %s', path => {
    view(path);
    expect(screen.queryByTestId('engine')).toBeNull();
    expect(mocks.mounts).toEqual([]);
  });
  it('leaves the Week destination to the shared activity row while a resource is open', () => {
    view();
    expect(screen.getByRole('link', { name: 'Back to Week Overview' })).toBeVisible();
    fireEvent.click(screen.getByRole('tab', { name: 'Reading Room' }));
    expect(screen.queryByRole('link', { name: 'Back to Week Overview' })).toBeNull();
    fireEvent.click(screen.getByRole('tab', { name: 'Activities' }));
    expect(screen.getByRole('link', { name: 'Back to Week Overview' })).toBeVisible();
    fireEvent.click(screen.getByRole('link', { name: 'Start Quiz' }));
    expect(screen.queryByRole('link', { name: 'Back to Week Overview' })).toBeNull();
    expect(screen.getByRole('tablist', { name: 'Point workspace' })).toBeVisible();
  });
  it('switches exactly one resource engine and retains it during week revalidation', () => {
    const rendered = view(`${base}?tab=reading&resource=READ1`);
    expect(mocks.mounts).toEqual(['READ1']);
    const current = state(); mocks.state = { ...current, weekly: { ...current.weekly, real: null, loading: true } };
    rendered.rerender(<MemoryRouter initialEntries={[`${base}?tab=reading&resource=READ1`]}><Routes><Route path="/studio/week/:moduleId/:weekId/point/:pointId" element={<StudioPointPage />} /></Routes><Navigation /></MemoryRouter>);
    expect(mocks.mounts).toEqual(['READ1']); expect(mocks.unmounts).toEqual([]);
    mocks.state = state();
    fireEvent.click(screen.getByRole('tab', { name: 'Activities' }));
    expect(screen.queryByTestId('engine')).toBeNull(); expect(mocks.unmounts).toEqual(['READ1']);
  });
  it('preserves direct resource URLs, tab history and browser back', () => {
    view(`${base}?tab=reading&resource=READ2`);
    expect(screen.getByTestId('engine')).toHaveTextContent('READ2');
    fireEvent.click(screen.getByRole('tab', { name: 'Activities' }));
    fireEvent.click(screen.getByRole('button', { name: 'Browser back' }));
    expect(screen.getByTestId('engine')).toHaveTextContent('READ2');
    expect(screen.getByTestId('location')).toHaveTextContent('tab=reading&resource=READ2');
  });
  it.each(['READ1', 'QUIZ', 'VIDEO1'])('retains old assigned activity deep links inside the workspace: %s', id => {
    view(`${base}/activity/${id}`); expect(screen.getByTestId('engine')).toHaveTextContent(id);
    expect(screen.getByRole('tablist', { name: 'Point workspace' })).toBeVisible();
  });
  it.each([`${base}?tab=reading&resource=CASE`, `${base}/activity/OTHER`, base.replace('P1', 'LIVE'), base.replace('P1', 'CASE')])('rejects a foreign resource/container: %s', path => {
    view(path); expect(screen.queryByTestId('engine')).toBeNull(); expect(screen.queryByText('Authored orientation')).toBeNull();
  });
  it('navigates only teaching Points and preserves an empty authored Point', () => {
    view(); expect(screen.queryByRole('link', { name: /Previous point/ })).toBeNull();
    fireEvent.click(screen.getByRole('link', { name: 'Next point: An authored empty Point' }));
    expect(screen.getByRole('heading', { name: 'An authored empty Point' })).toBeVisible();
    expect(screen.getByText('No activities are assigned to this Point')).toBeVisible();
    expect(screen.queryByRole('link', { name: /Next point/ })).toBeNull();
  });
  it('supports keyboard tab selection', () => {
    view(); screen.getByRole('tab', { name: 'Overview' }).focus();
    fireEvent.keyDown(screen.getByRole('tablist'), { key: 'End' });
    expect(screen.getByRole('tab', { name: 'Activities' })).toHaveAttribute('aria-selected', 'true');
  });
  it('does not infer specialized media roles from titles or reading links', () => {
    const groups = pointResources([activity('Narrated lesson', 'video'), activity('Narrated book', 'podcast', { sourceReadingComponentIds: ['READ1'] }), activity('explicit', 'podcast', { sourceContentType: 'point_narrated' })]).groups;
    expect(groups.map(item => item.title)).toEqual(['Videos', 'Podcasts and audio', 'Narrated lessons']);
  });
  it.each(['commercial', 'apprenticeship'].flatMap(kind => ['VIDEO1', 'AUDIO1'].map(id => ({ kind, id }))))('shows only non-reading Point activities beside $id for $kind', ({ kind, id }) => {
    mocks.state = state(kind);
    view(`${base}?tab=activities&resource=${id}`);
    const sidebar = screen.getByRole('complementary', { name: 'Point activities' });
    const links = within(sidebar);
    expect(links.getAllByRole('heading', { level: 3 }).map(heading => heading.textContent)).toEqual([
      'Videos2', 'Podcasts and audio3', 'Knowledge checks and quizzes1',
    ]);
    expect([...sidebar.querySelectorAll('[data-component-id]')].map(item => item.getAttribute('data-component-id'))).toEqual(activities.filter(item => item.type !== 'reading').map(item => item.id));
    expect(links.getByRole('link', { name: new RegExp(id) })).toHaveAttribute('aria-current', 'page');
    expect(links.queryByRole('region', { name: 'Reading Room' })).toBeNull();
    expect(links.queryByRole('link', { name: /READ1|READ2|Section guide/ })).toBeNull();
    expect(links.getByRole('link', { name: /QUIZ/ })).toHaveAttribute('href', `${base}?tab=activities&resource=QUIZ`);
    expect(links.queryByText('CASE')).toBeNull();
    expect(links.queryByText('WEEKLY')).toBeNull();
    expect(links.queryByText('OTHER')).toBeNull();
  });
  it('navigates from a video deep link using the sidebar and preserves browser back', () => {
    view(`${base}/activity/VIDEO1`);
    fireEvent.click(within(screen.getByRole('navigation', { name: 'Current Point activities' })).getByRole('link', { name: /VIDEO2/ }));
    expect(screen.getByTestId('engine')).toHaveTextContent('VIDEO2');
    expect(mocks.mounts).toEqual(['VIDEO1', 'VIDEO2']);
    expect(mocks.unmounts).toEqual(['VIDEO1']);
    expect(screen.getByRole('link', { name: /VIDEO2/ })).toHaveAttribute('aria-current', 'page');
    fireEvent.click(screen.getByRole('button', { name: 'Browser back' }));
    expect(screen.getByTestId('engine')).toHaveTextContent('VIDEO1');
    fireEvent.click(screen.getByRole('tab', { name: 'Reading Room' }));
    expect(screen.getByTestId('engine')).toHaveTextContent('READ1');
    expect(screen.queryByRole('complementary', { name: 'Point activities' })).toBeNull();
  });
  it('shows completion and unavailable content without creating an unavailable link', () => {
    const current = state();
    mocks.state = { ...current, weekly: { ...current.weekly, real: { ...plan, selectedWeek: { ...plan.selectedWeek,
      activities: plan.selectedWeek?.activities.map(item => item.id === 'VIDEO2' ? { ...item, status: 'completed' } : item.id === 'AUDIO1' ? { ...item, contentAvailable: false } : item),
    } } } };
    view(`${base}?tab=activities&resource=VIDEO1`);
    const sidebar = within(screen.getByRole('complementary', { name: 'Point activities' }));
    expect(sidebar.getByRole('link', { name: /VIDEO2/ })).toHaveTextContent('Completed');
    expect(sidebar.queryByRole('link', { name: /AUDIO1/ })).toBeNull();
    expect(sidebar.getByText('Content unavailable').closest('[aria-disabled]')).toHaveTextContent('AUDIO1');
  });
  it.each(['VIDEO1', 'AUDIO1'])('retains %s and its sidebar during plan revalidation without starting a second engine', id => {
    const rendered = view(`${base}?tab=activities&resource=${id}`);
    const current = state();
    mocks.state = { ...current, weekly: { ...current.weekly, real: null, loading: true } };
    rendered.rerender(<MemoryRouter initialEntries={[`${base}?tab=activities&resource=${id}`]}><Routes><Route path="/studio/week/:moduleId/:weekId/point/:pointId" element={<StudioPointPage />} /></Routes><Navigation /></MemoryRouter>);
    expect(screen.getByRole('complementary', { name: 'Point activities' })).toBeVisible();
    expect(screen.getByTestId('engine')).toHaveTextContent(id);
    expect(mocks.mounts).toEqual([id]);
    expect(mocks.unmounts).toEqual([]);
  });
  it('keeps the grouped sidebar when switching from video to an audio deep link and another recording', () => {
    view(`${base}/activity/VIDEO1`);
    fireEvent.click(screen.getByRole('link', { name: /AUDIO1/ }));
    expect(screen.getByTestId('engine')).toHaveTextContent('AUDIO1');
    expect(screen.getByRole('link', { name: /AUDIO1/ })).toHaveAttribute('aria-current', 'page');
    fireEvent.click(screen.getByRole('link', { name: /AUDIO2/ }));
    expect(screen.getByTestId('engine')).toHaveTextContent('AUDIO2');
    expect(mocks.mounts).toEqual(['VIDEO1', 'AUDIO1', 'AUDIO2']);
    expect(mocks.unmounts).toEqual(['VIDEO1', 'AUDIO1']);
    expect(screen.getAllByTestId('engine')).toHaveLength(1);
  });
});
