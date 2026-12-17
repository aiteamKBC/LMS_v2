import { describe, expect, it } from 'vitest';
import type { CanonicalSelectedWeek, CanonicalWeek } from '@/api/weeklyLearning';
import { partitionHomeResources } from './weeklyResources';
import { assignedWeeklyPoster } from './weeklyPoster';
import { referenceActivity } from '../lovable/model';
import { tutorConversationMapping } from '../lovable/tutorConversationMapping';

const modules = ['MOD-20260912133526796221', 'MOD-20260916132543446957B40D238B7516', 'MOD-20261001110237531696ACBE5C3BB08E', 'MOD-20261205191403789707342B16AD810F'];
const activity = (id: string, type = 'reading', extra = {}) => ({ id, title: id, type, isQuiz: false, status: 'not-started' as const,
  expectedHours: 0.5, actualHours: 0, durationMinutes: null, quizDuration: null, quizTimeUnit: null, ksbCodes: [], contentAvailable: true, ...extra });
const section = { sectionId: '3343', sectionTitle: 'Week 01 | 01 - Risk and objectives', sectionKind: 'point' };
const weekFor = (moduleId: string, number = 1): CanonicalWeek => ({ id: 'SLOT', weekId: 'W', moduleId, weekNumber: number + 1, slotNumber: number + 1,
  title: 'Assigned risk week', kind: 'live-session', startDate: '', endDate: '', status: 'current', progress: 20, completedActivities: 1, totalActivities: 10,
  attendance: 'unmarked', sessionState: 'unmarked', holidayNote: '', holidays: [] });
const selection = (activities: CanonicalSelectedWeek['activities']): CanonicalSelectedWeek => ({ weekId: 'SLOT', activities, liveSession: null,
  summary: { ksbCount: 0, achievedKsbCount: 0, otjhHours: 0, plannedOtjhHours: 0, untimedActivities: 0 } });

describe('Risk assigned editorial resources', () => {
  it.each(modules.flatMap(module => Array.from({ length: 14 }, (_, i) => [module, i + 1] as const)))('preserves exact coverage for %s teaching week %s', (module, number) => {
    const roles = ['song', 'podcast', 'chapter_reading', 'teaching_slides'] as const;
    const weekly = roles.map(role => activity(role, role === 'teaching_slides' ? 'powerpoint' : 'reading', { studio: { weeklyRole: role } }));
    const poster = activity('POSTER', 'reading', { studio: { weeklyRole: 'poster', poster: { url: '/curriculum_api/curriculum/uploads/poster.pdf' } } });
    const rows = [...weekly, poster, activity('READ', 'reading', { studio: section }),
      activity('POINT-SLIDES', 'powerpoint', { title: 'P9 inconsistent title', studio: section }),
      activity('AUDIO', 'podcast', { sourceReadingComponentIds: ['READ'] }),
      activity('GUIDE', 'reading', { studio: { ...section, navigationOnly: true }, pointNumber: 1 }),
      activity('UNMATCHED-SLIDES', 'powerpoint'), activity('LIVE', 'live_session')];
    const selected = selection(rows), week = weekFor(module, number), original = JSON.stringify(selected);
    const result = partitionHomeResources(week, selected, null);
    expect(result.editorial).toBe(true);
    expect(result.resources.teaching_slides.map(a => a.id)).toEqual(['teaching_slides']);
    expect(result.groups).toHaveLength(1);
    expect(result.groups[0].activities.map(a => a.id)).toEqual(['READ', 'POINT-SLIDES', 'AUDIO']);
    expect(result.groups[0].guidance?.map(a => a.id)).toEqual(['GUIDE']);
    expect(result.other.map(a => a.id)).toEqual(['UNMATCHED-SLIDES']);
    expect(result.live.map(a => a.id)).toEqual(['LIVE']);
    const ids = [assignedWeeklyPoster(selected)!.componentId, ...Object.values(result.resources).flat().map(a => a.id),
      ...result.live.map(a => a.id), ...result.other.map(a => a.id), ...result.groups.flatMap(g => [...g.activities, ...g.guidance ?? []].map(a => a.id))];
    expect(ids.sort()).toEqual(rows.map(a => a.id).sort());
    expect(new Set(ids).size).toBe(ids.length);
    expect(JSON.stringify(selected)).toBe(original);
    expect(tutorConversationMapping(rows.map(referenceActivity), 'READ').linked.map(a => a.id)).toEqual(['AUDIO']);
  });

  it('extends actual source membership and keeps ambiguous or unknown activities accessible', () => {
    const week = weekFor(modules[0]);
    const selected = selection([activity('READ', 'reading', { studio: section }), activity('SLIDES', 'powerpoint', { studio: section }),
      activity('NUMBER-ONLY', 'powerpoint', { pointNumber: 1 }), activity('LIVE-SLIDES', 'powerpoint', { title: 'Lec - Full PPT' })]);
    const plan = { weeks: { W: { moduleId: week.moduleId, points: [{ id: 'AUTHORED', title: 'Point 1', componentIds: ['READ'] }] } } };
    const snapshot = JSON.stringify(plan);
    const result = partitionHomeResources(week, selected, plan);
    expect(result.groups[0].point?.id).toBe('AUTHORED');
    expect(result.groups[0].activities.map(a => a.id)).toEqual(['READ', 'SLIDES']);
    expect(result.other.map(a => a.id)).toEqual(['NUMBER-ONLY', 'LIVE-SLIDES']);
    expect(result.resources.teaching_slides).toEqual([]);
    expect(JSON.stringify(plan)).toBe(snapshot);
  });

  it('does not fabricate Risk groups in other modules or promote section slides', () => {
    const rows = selection([activity('SLIDES', 'powerpoint', { studio: section })]);
    expect(partitionHomeResources(weekFor('OTHER'), rows, null).groups).toEqual([]);
    const risk = partitionHomeResources(weekFor(modules[0]), rows, null);
    expect(risk.resources.teaching_slides).toEqual([]);
    expect(risk.groups[0].activities[0].id).toBe('SLIDES');
  });

  it('does not attach an unverified guide by matching a Point number alone', () => {
    const selected = selection([activity('READ', 'reading', { studio: section, pointNumber: 1 }),
      activity('UNKNOWN-GUIDE', 'reading', { studio: { navigationOnly: true }, pointNumber: 1 })]);
    const result = partitionHomeResources(weekFor(modules[0]), selected, null);
    expect(result.groups[0].guidance).toEqual([]);
    expect(result.guidance.map(a => a.id)).toEqual(['UNKNOWN-GUIDE']);
  });
});
