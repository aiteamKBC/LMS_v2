import { afterEach, describe, expect, it } from 'vitest';
import type { CanonicalSelectedWeek, CanonicalWeek } from '@/api/weeklyLearning';
import { studentWeekId } from '@/api/weeklyLearning';
import { referenceActivity, isReadingRoomAudio } from '../lovable/model';
import { partitionHomeResources } from '../home/weeklyResources';
import { aiDestination } from './navigation';
import type { AIAction } from './api';

const modules = [
  ['Risk Management', 'MOD-20260912133526796221'],
  ['Stakeholder Management', 'MOD-KBC-PMP-M01-SMR'],
];
const row = (id: string, type = 'reading', extra = {}) => ({ id, title: id, type, isQuiz: type === 'quiz',
  status: 'not-started' as const, expectedHours: 1, actualHours: 0, durationMinutes: null,
  quizDuration: null, quizTimeUnit: null, ksbCodes: [], contentAvailable: true, ...extra });
const weekFor = (moduleId: string): CanonicalWeek => ({ id: 'slot', moduleId, weekId: 'physical-week',
  kind: 'live-session', slotNumber: 3, weekNumber: 3, title: 'Selected week', startDate: '', endDate: '',
  status: 'current', progress: 20, completedActivities: 1, totalActivities: 5, attendance: 'unmarked',
  sessionState: 'unmarked', holidayNote: '', holidays: [] });
const select = (activities: CanonicalSelectedWeek['activities']): CanonicalSelectedWeek => ({ weekId: 'slot',
  liveSession: null, activities, summary: { ksbCount: 0, achievedKsbCount: 0, otjhHours: 0, plannedOtjhHours: 5, untimedActivities: 0 } });
const actionFor = (week: CanonicalWeek, componentId: string): AIAction => ({ kind: 'activity', moduleId: week.moduleId,
  weekId: studentWeekId(week), componentId, label: 'Server-provided action label' });
afterEach(() => window.history.replaceState({}, '', '/'));

describe.each(modules)('%s recommendation navigation', (_name, moduleId) => {
  const week = weekFor(moduleId);
  it('rejects poster/overview/guidance actions even with a stale Reading Room label', () => {
    const rows = [row('poster', 'reading', { studio: { weeklyRole: 'poster' } }),
      row('legacy-poster', 'reading', { studio: { poster: { url: '/curriculum_api/curriculum/uploads/assigned.pdf' } } }),
      row('source-poster', 'reading', { sourceContentType: 'poster' }),
      row('guide', 'reading', { studio: { navigationOnly: true } }),
      row('overview', 'reading', { studio: { weeklyRole: 'chapter_overview' } })];
    const selected = select(rows);
    for (const activity of rows) {
      expect(aiDestination({ ...actionFor(week, activity.id), label: 'Open Reading Room' }, week, selected, null)).toBeNull();
    }
  });

  it.each(['reading', 'video', 'podcast', 'powerpoint', 'quiz', 'reflection'])(
    'uses the assigned %s identity and existing Studio activity host', type => {
      const activity = row('physical/id:1', type), selected = select([activity]);
      const before = JSON.stringify(selected);
      expect(aiDestination(actionFor(week, activity.id), week, selected, null))
        .toBe(`/studio/week/${moduleId}/${encodeURIComponent(studentWeekId(week))}?activity=physical%2Fid%3A1`);
      const rendered = referenceActivity(activity);
      expect(rendered.type).toBe(type === 'powerpoint' ? 'slides' : type);
      expect(JSON.stringify(selected)).toBe(before);
    },
  );

  it('keeps Tutor Conversation on its verified recording and reading relationship', () => {
    const reading = row('reading');
    const audio = row('audio', 'podcast', { sourceContentType: 'point_narrated', sourceReadingComponentIds: ['reading'] });
    expect(isReadingRoomAudio(referenceActivity(audio))).toBe(true);
    expect(aiDestination(actionFor(week, audio.id), week, select([reading, audio]), null)).toContain('?activity=audio');
  });

  it('uses the rendered Point membership and preserves staff preview scope', () => {
    window.history.replaceState({}, '', '/studio/apprenticeship/456/calendar');
    const reading = row('reading', 'reading', { studio: { sectionId: '3343', sectionKind: 'point', sectionTitle: 'Risk and objectives' } });
    const selected = select([reading]);
    const points = { weeks: { 'physical-week': { moduleId, points: [{ id: 'authored-point', title: 'Verified Point', componentIds: ['reading'] }] } } };
    const group = partitionHomeResources(week, selected, points).groups[0];
    expect(aiDestination({ ...actionFor(week, 'reading'), kind: 'point' }, week, selected, points))
      .toBe(`/studio/apprenticeship/456/week/${moduleId}/${encodeURIComponent(studentWeekId(week))}#${group.point!.id}`);
    expect(aiDestination({ ...actionFor(week, 'reading'), moduleId: 'OTHER' }, week, selected, points)).toBeNull();
    expect(aiDestination(actionFor(week, 'foreign'), week, selected, points)).toBeNull();
    expect(aiDestination(actionFor(week, 'reading'), week, select([{ ...reading, contentAvailable: false }]), points)).toBeNull();
  });
});
