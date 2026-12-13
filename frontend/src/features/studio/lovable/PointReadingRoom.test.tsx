import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { PointReadingRoom } from './PointReadingRoom';
import { tutorConversationMapping } from './tutorConversationMapping';
import { StudioReadingListening, type ReadingCompanion, type TutorConversationPanel } from '../reading/StudioReadingListening';
import { isReadingRoomAudio, referenceActivity, type Activity } from './model';
import type { CanonicalWeek } from '@/api/weeklyLearning';
import type { ReadingListenControls } from '@/pages/learner/video-watch/page';

vi.mock('./context', () => ({ useReferenceStudio: () => ({ identity: { kind: 'commercial', id: '42' } }) }));
vi.mock('@/hooks/useAuth', () => ({ useAuth: () => ({ auth: { account: { id: 42 } } }) }));
vi.mock('../reading/StudioReadingRoom', () => ({ StudioReadingRoom: ({ componentId, resourceNavigation, companions, tutorConversation }: { componentId: string; resourceNavigation: React.ReactNode; companions: ReadingCompanion[]; tutorConversation: TutorConversationPanel }) =>
  <section aria-label="Reading engine"><p>{componentId}</p>{resourceNavigation}<StudioReadingListening key={componentId} kind="commercial" learnerId="42" companions={companions} conversation={tutorConversation} controls={{ stop: vi.fn(), onRead: vi.fn() } as unknown as ReadingListenControls} /></section>
}));
vi.mock('../media/StudioMediaRoom', () => ({ StudioMediaRoom: ({ componentId }: { componentId: string }) => <section aria-label="Audio engine">{componentId}</section> }));
const base = { type: 'reading', isQuiz: false, status: 'not-started' as const, expectedHours: 1, actualHours: 0, durationMinutes: 8, quizDuration: null, quizTimeUnit: null, ksbCodes: [], contentAvailable: true };
const reading = referenceActivity({ ...base, id: 'R1', title: 'A chapter' });
const reading2 = referenceActivity({ ...base, id: 'R2', title: 'Other reading' });
const emptyReading = referenceActivity({ ...base, id: 'R3', title: 'Week reading' });
const audio = referenceActivity({ ...base, id: 'A1', title: 'Different narration title', type: 'podcast', sourceReadingComponentIds: ['R1'] });
const audio2 = referenceActivity({ ...base, id: 'A3', title: 'Another verified conversation', type: 'audio', sourceReadingComponentIds: ['R2'] });
const unlinked = referenceActivity({ ...base, id: 'A2', title: 'A chapter', type: 'audio', sourceContentType: 'point_narrated' });
const week = { id: 'W1', moduleId: 'M1', weekNumber: 1, title: 'Week' } as CanonicalWeek;
const all = [reading, reading2, emptyReading, audio, audio2, unlinked];
const room = (active: Activity = reading, activities = all) => <PointReadingRoom activity={active} activities={activities} week={week} onClose={vi.fn()} onOpen={vi.fn()} />;

it('opens the resolved Stakeholder audiobook with its separate canonical listening identity', async () => {
  const r = referenceActivity({ ...base, id: 'COMP-M01-W02-P01-READING', title: 'Environmental factors assets and knowledge', sourceContentType: 'point_reading', status: 'completed' });
  const a = referenceActivity({ ...base, id: 'COMP-M01-W02-P01-AUDIOBOOK', title: 'Alice and George audiobook', type: 'podcast', sourceContentType: 'audiobook',
    sourceReadingComponentIds: [r.id], expectedHours: 0 });
  const original = JSON.stringify([r, a]);
  render(room(r, [r, a]));
  fireEvent.click(await screen.findByRole('tab', { name: 'Tutor conversation' }));
  expect(await screen.findByRole('region', { name: 'Audio engine' })).toHaveTextContent(a.id);
  expect(screen.getByRole('region', { name: 'Reading engine' })).toHaveTextContent(r.id);
  expect(screen.getAllByRole('region', { name: 'Audio engine' })).toHaveLength(1);
  expect(JSON.stringify([r, a])).toBe(original);
});
afterEach(cleanup);

it('groups additional Point recordings separately in the existing dropdown with one canonical player', async () => {
  const extra = { ...unlinked, canonical: { ...unlinked.canonical, sourceReadingComponentIds: [], additionalPointReadingRoomIds: [reading.id] } };
  const extra2 = { ...extra, id: 'A4', title: 'Second Point recording', canonical: { ...extra.canonical, id: 'A4' } };
  const assigned = [reading, audio, extra, extra2]; const before = JSON.stringify(assigned);
  render(room(reading, assigned));
  fireEvent.click(await screen.findByRole('tab', { name: 'Tutor conversation' }));
  const selector = screen.getByRole('combobox', { name: 'Tutor recording' });
  expect(within(selector).getByRole('group', { name: 'Linked to this reading' })).toHaveTextContent(audio.title);
  expect(within(selector).getByRole('group', { name: 'Additional Point Recordings' })).toHaveTextContent(extra2.title);
  expect(screen.getByText(/they are not linked to the selected reading/)).toBeVisible();
  for (const id of [extra.id, extra2.id, audio.id]) {
    fireEvent.change(selector, { target: { value: id } });
    expect(await screen.findByRole('region', { name: 'Audio engine' })).toHaveTextContent(id);
    expect(screen.getAllByRole('region', { name: 'Audio engine' })).toHaveLength(1);
  }
  expect(JSON.stringify(assigned)).toBe(before);
});

it('opens an additional recording deep link through its authorized Point destination', async () => {
  const extra = { ...unlinked, canonical: { ...unlinked.canonical, additionalPointReadingRoomIds: [reading.id] } };
  render(room(extra, [reading, extra]));
  expect(await screen.findByRole('region', { name: 'Reading engine' })).toHaveTextContent(reading.id);
  expect(await screen.findByRole('region', { name: 'Audio engine' })).toHaveTextContent(extra.id);
  expect(screen.getByText('Additional Point Recording', { exact: true })).toBeVisible();
});

it('shows only reading activities in navigation and one explicitly mapped conversation in its existing tab', async () => {
  const page = render(room());
  const nav = await screen.findByRole('navigation', { name: 'Learning Point readings' });
  expect(within(nav).getAllByRole('button').map(b => b.textContent)).toEqual(['A chapter','Other reading','Week reading']);
  expect(screen.queryByText('Audio for this reading')).toBeNull();
  expect(screen.queryByText('Learning Point audio')).toBeNull();
  expect(screen.queryByText('Listen to this reading')).toBeNull();
  expect(screen.queryByRole('region', { name: 'Audio engine' })).toBeNull();
  fireEvent.click(screen.getByRole('tab', { name: 'Tutor conversation' }));
  expect(await screen.findByRole('region', { name: 'Audio engine' })).toHaveTextContent('A1');
  expect(screen.getByText('Unmatched assigned conversations (1)')).toBeInTheDocument();
  page.rerender(room(reading2));
  expect(await screen.findByRole('region', { name: 'Audio engine' })).toHaveTextContent('A3');
  expect(screen.getAllByRole('region', { name: 'Audio engine' })).toHaveLength(1);
  page.rerender(room(emptyReading));
  expect(await screen.findByText(/No verified tutor conversation/)).toBeVisible();
  expect(screen.queryByRole('region', { name: 'Audio engine' })).toBeNull();
});
it('retains all explicit recordings without selecting one by order', async () => {
  const second = { ...audio2, canonical: { ...audio2.canonical, sourceReadingComponentIds: ['R1'] } };
  render(room(reading,[reading,audio,second]));
  fireEvent.click(await screen.findByRole('tab', { name: 'Tutor conversation' }));
  expect(screen.queryByRole('region', { name: 'Audio engine' })).toBeNull();
  fireEvent.change(screen.getByRole('combobox', { name: 'Tutor recording' }),{ target: { value: 'A3' } });
  expect(await screen.findByRole('region', { name: 'Audio engine' })).toHaveTextContent('A3');
  fireEvent.change(screen.getByRole('combobox', { name: 'Tutor recording' }),{ target: { value: 'A1' } });
  expect(screen.getAllByRole('region', { name: 'Audio engine' })).toHaveLength(1);
  expect(screen.getByRole('region', { name: 'Audio engine' })).toHaveTextContent('A1');
});
it('opens a direct audio link only alongside its explicitly linked reading', async () => {
  render(room(audio));
  expect(await screen.findByRole('region', { name: 'Reading engine' })).toHaveTextContent('R1');
  expect(await screen.findByRole('region', { name: 'Audio engine' })).toHaveTextContent('A1');
});
it('reports an unlinked audio without choosing a reading by its matching title', async () => {
  const page = render(room(unlinked));
  expect(await screen.findByText(/no verified reading link in this Point/)).toBeVisible();
  expect(screen.queryByRole('region', { name: 'Audio engine' })).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Open assigned recording' }));
  expect(await screen.findByRole('region', { name: 'Audio engine' })).toHaveTextContent('A2');
  expect(screen.queryByRole('region', { name: 'Reading engine' })).toBeNull();
  page.rerender(room({ ...unlinked, canonical: { ...unlinked.canonical, contentAvailable: false } }));
  expect(screen.queryByRole('region', { name: 'Audio engine' })).toBeNull();
  expect(screen.getByRole('button', { name: 'Content unavailable' })).toBeDisabled();
});
it('does not pick the first reading for a direct recording shared by multiple readings', async () => {
  render(room({ ...audio, canonical: { ...audio.canonical, sourceReadingComponentIds: ['R1','R2'] } }));
  expect(await screen.findByText(/explicitly references multiple readings/)).toBeVisible();
  expect(screen.queryByRole('region', { name: 'Audio engine' })).toBeNull();
});
it('retains unavailable explicit mappings but excludes absent readings and other Points', () => {
  const unavailable = { ...audio, canonical: { ...audio.canonical, contentAvailable: false } };
  expect(tutorConversationMapping([reading,unavailable,audio2],reading.id).linked.map(a => a.id)).toEqual(['A1']);
  expect(tutorConversationMapping([reading,audio2],reading.id).unresolved.map(a => a.id)).toEqual(['A3']);
  expect(tutorConversationMapping(all,'NOT-ASSIGNED').linked).toEqual([]);
});
it('does not guess narration from titles or move genuine weekly podcasts', () => {
  expect(isReadingRoomAudio(referenceActivity({ ...base, id: 'P', title: 'Narrated book section', type: 'podcast', sourceContentType: 'podcast' }))).toBe(false);
  expect(isReadingRoomAudio(referenceActivity({ ...base, id: 'V', title: 'Narration', type: 'video', sourceReadingComponentIds: ['R1'] }))).toBe(false);
  expect(isReadingRoomAudio(audio)).toBe(true);
});

it('excludes navigation-only resources and recordings even when explicitly linked', async () => {
  const guide = { ...reading2, canonical: { ...reading2.canonical, studio: { navigationOnly: true } } };
  const guideAudio = { ...audio, canonical: { ...audio.canonical, studio: { navigationOnly: true } } };
  const mapped = tutorConversationMapping([reading, guide, guideAudio, audio2], reading.id);
  expect(mapped.readings.map(a => a.id)).toEqual(['R1']);
  expect(mapped.linked).toEqual([]);
  const page = render(room(reading, [reading, guide, guideAudio]));
  const nav = await screen.findByRole('navigation', { name: 'Learning Point readings' });
  expect(within(nav).getAllByRole('button').map(button => button.textContent)).toEqual(['A chapter']);
  page.rerender(room(guide, [reading, guide, guideAudio]));
  expect(screen.queryByRole('region', { name: 'Reading engine' })).toBeNull();
  expect(screen.queryByRole('region', { name: 'Audio engine' })).toBeNull();
});
