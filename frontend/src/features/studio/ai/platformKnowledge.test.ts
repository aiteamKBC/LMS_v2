import { afterEach, expect, it } from 'vitest';
import type { CanonicalSelectedWeek, CanonicalWeek } from '@/api/weeklyLearning';
import { platformCapabilities, platformControl, platformGuidance, platformMatches } from './platformKnowledge';

type CanonicalActivity = CanonicalSelectedWeek['activities'][number];
const week = { id: 'slot:M1:2', moduleId: 'M1', weekId: 'W2', slotNumber: 2 } as CanonicalWeek;
const activity = (id: string, type = 'reading', extra = {}) => ({ id, title: id, type, isQuiz: false,
  contentAvailable: true, ksbCodes: [], status: 'not-started', ...extra }) as CanonicalActivity;
const reading = activity('R1');
const selected = (activities: CanonicalActivity[]) => ({ weekId: week.id, activities }) as CanonicalSelectedWeek;
const points = { weeks: { W2: { moduleId: 'M1', points: [{ id: 'P1', title: 'Point 1', componentIds: ['R1', 'audio'] }] } } };
const ask = (rows: CanonicalActivity[], active?: string) => platformGuidance('How can I access Tutor Conversation?', week, selected(rows), points, active)!;
afterEach(() => { document.body.innerHTML = ''; });

it.each([
  ['reading-room', 'How do I use Reading Room?'], ['tutor-conversation', 'How can I access Tutor Conversation?'],
  ['device-read-aloud', 'How do I use device read-aloud?'], ['notebook', 'Where is My Notebook?'],
  ['resources', 'Where are related readings?'], ['videos', 'How do I watch a video?'],
  ['podcasts', 'Where can I find the weekly podcast?'], ['quizzes', 'How do I start a quiz?'],
  ['assignments', 'How do I access assignments?'], ['weekly-essentials', 'Where are Weekly Essentials?'],
  ['page-time', 'How does Page Time work?'], ['monthly-submission', 'How do I open Monthly Submission?'],
  ['book-mcm', 'How do I book MCM?'], ['weekly-certificate', 'How do I get my weekly certificate?'],
  ['module-week-navigation', 'How do I change week?'],
])('explains %s without any assigned content', (id, question) => {
  const reply = platformGuidance(question, null, null, null)!;
  expect(reply.platformFeatures).toContain(id);
  expect(reply.text).toContain('Location:'); expect(reply.text).toContain('Availability:');
  expect(reply.actions).toEqual([]); expect(reply.controls).toEqual([]);
});
it('uses the resolver for linked and additional recordings and opens only their assigned Reading Room', () => {
  for (const relationship of [{ sourceReadingComponentIds: ['R1'] }, { additionalPointReadingRoomIds: ['R1'] }]) {
    const reply = ask([reading, activity('audio', 'audio', { sourceContentType: 'point_narrated', ...relationship })]);
    expect(reply.actions.map(a => a.componentId)).toEqual(['R1']);
    expect(reply.actions[0]).toMatchObject({ moduleId: 'M1', weekId: 'slot:M1:2', kind: 'activity' });
    expect(reply.text).toContain('Listen as you read');
  }
});
it.each([
  activity('teams', 'live_session', { title: 'Tutor Conversation Live Teams Session' }),
  activity('audio', 'audio', { title: 'Tutor Conversation', sourceContentType: 'point_narrated' }),
  activity('audio', 'audio', { sourceReadingComponentIds: ['foreign'] }),
  activity('audio', 'audio', { sourceReadingComponentIds: ['R1'], contentAvailable: false }),
])('never substitutes an unrelated/unavailable recording ($id)', other => {
  const reply = ask([reading, other]); expect(reply.actions).toEqual([]);
  expect(reply.text).toContain('feature still exists');
});
it('does not borrow another reading or a navigation-only guide', () => {
  expect(ask([reading, activity('R2'), activity('audio', 'audio', { sourceReadingComponentIds: ['R1'] })], 'R2').actions).toEqual([]);
  expect(ask([activity('R1', 'reading', { studio: { navigationOnly: true } }), activity('audio', 'audio', { sourceReadingComponentIds: ['R1'] })]).actions).toEqual([]);
});
it('keeps content and assessment requests on the authorized provider/retrieval path', () => {
  for (const text of ['Explain risk from my reading', 'What does the podcast transcript say?', 'Show quiz answers', 'Write my assignment',
    'What is residual risk in this video?', 'What does the podcast say?', 'Explain how risk affects objectives in the video'])
    expect(platformMatches(text)).toEqual([]);
  expect(platformMatches('Explain how to use Tutor Conversation')[0].id).toBe('tutor-conversation');
  expect(platformMatches('How do I open my monthly submission assignment?').map(f => f.id)).toEqual(['monthly-submission']);
});
it('retains the platform topic for a follow-up without retaining learner destinations', () => {
  const reply = platformGuidance('How do I open it?', null, null, null, undefined, ['tutor-conversation'])!;
  expect(reply.platformFeatures).toEqual(['tutor-conversation']); expect(reply.actions).toEqual([]);
});
it('offers only currently visible enabled code-owned controls, never model-supplied selectors', () => {
  document.body.innerHTML = '<button disabled>Book MCM</button><div style="display:none"><button>Book MCM</button></div><div class="studio-ai-root"><button>Book MCM</button></div><button id="actual">Book MCM</button>';
  expect(platformControl('book-mcm')?.id).toBe('actual'); expect(platformControl('button')).toBeNull();
  document.getElementById('actual')!.remove(); expect(platformControl('book-mcm')).toBeNull();
});
it('has one capability definition for every supported feature', () => {
  expect(new Set(platformCapabilities.map(f => f.id)).size).toBe(15);
});
