import { describe, expect, it } from 'vitest';
import type { CanonicalSelectedWeek, CanonicalWeek } from '@/api/weeklyLearning';
import { partitionHomeResources } from './weeklyResources';
import { assignedWeeklyPoster } from './weeklyPoster';

const modules = ['MOD-KBC-PMP-M01-SMR', 'MOD-202610042359447369635E44A6808359', 'MOD-202612032207125533093DC31D46D67A'];
const roles = ['poster', 'song', 'podcast', 'chapter_reading', 'teaching_slides', 'chapter_overview'] as const;
const activity = (id: string, type = 'video') => ({ id, title: `Assigned ${id}`, type, isQuiz: false, status: 'not-started' as const,
  expectedHours: 0, actualHours: 0, durationMinutes: null, quizDuration: null, quizTimeUnit: null, ksbCodes: [], contentAvailable: true });

describe('Stakeholder weekly editorial partition', () => {
  it.each(modules.flatMap(moduleId => Array.from({ length: 14 }, (_, index) => [moduleId, index + 1] as const)))('keeps all assigned identities once for %s teaching week %s', (moduleId, number) => {
    const week: CanonicalWeek = { id: `${moduleId}:slot:${number + 1}`, moduleId, weekId: `${moduleId}:physical:${number}`, weekNumber: number + 1, slotNumber: number + 1,
      title: 'Authored teaching week', kind: 'live-session', startDate: '', endDate: '', status: 'current', progress: 0, completedActivities: 0, totalActivities: 10,
      attendance: 'unmarked', sessionState: 'unmarked', holidayNote: '', holidays: [] };
    const weekly = roles.map(role => ({ ...activity(`${moduleId}:${number}:${role}`, role === 'teaching_slides' ? 'powerpoint' : ['poster', 'chapter_reading'].includes(role) ? 'reading' : 'video'),
      sourceContentType: role, studio: { weeklyRole: role, ...(role === 'poster' ? { poster: { url: '/curriculum_api/curriculum/uploads/assigned-poster.pdf', version: null } } : {}) } }));
    const narrated = { ...activity('NARRATED', 'podcast'), sourceContentType: 'point_narrated', pointNumber: 1, sourceReadingComponentIds: ['POINT-READING'] };
    const pointReading = { ...activity('POINT-READING', 'reading'), pointNumber: 1, sourceContentType: 'point_reading' };
    const caseStudy = { ...activity('CASE', 'reading'), sourceContentType: 'case_reading' };
    const live = activity('LIVE', 'live_session');
    const extra = activity('WEEKLY-PRACTICE', 'reflection');
    const selected: CanonicalSelectedWeek = { weekId: week.id, activities: [...weekly, narrated, pointReading, caseStudy, live, extra], liveSession: null,
      summary: { ksbCount: 0, achievedKsbCount: 0, otjhHours: 0, plannedOtjhHours: 0, untimedActivities: 0 } };
    const points = { weeks: { [week.weekId!]: { moduleId, points: [
      { id: 'OVERVIEW', title: 'Live & Week Overview', componentIds: [...weekly.map(a => a.id), live.id, extra.id] },
      { id: 'P1', title: 'Point 1: Assigned topic', componentIds: [pointReading.id, narrated.id, weekly[1].id] },
      { id: 'CS', title: 'Week’s Case Study: Assigned case', componentIds: [caseStudy.id] },
    ] } } };
    const original = JSON.stringify({ selected, points });
    const result = partitionHomeResources(week, selected, points);
    expect(result.groups.map(g => g.point?.id)).toEqual(['P1']);
    expect(result.groups[0].activities.map(a => a.id)).toEqual([narrated.id, pointReading.id]);
    expect(result.caseStudies.map(g => g.point?.id)).toEqual(['CS']);
    expect(result.resources.song.map(a => a.id)).toEqual([weekly[1].id]);
    expect(result.resources.podcast.map(a => a.id)).toEqual([weekly[2].id]);
    expect(result.resources.chapter_reading.map(a => a.id)).toEqual([weekly[3].id]);
    expect(result.resources.teaching_slides.map(a => a.id)).toEqual([weekly[4].id]);
    expect(result.overview.map(a => a.id)).toEqual([weekly[5].id]);
    expect(result.live.map(a => a.id)).toEqual([live.id]);
    expect(result.other.map(a => a.id)).toEqual([extra.id]);
    const displayed = [assignedWeeklyPoster(selected)!.componentId, ...Object.values(result.resources).flat().map(a => a.id),
      ...result.overview.map(a => a.id), ...result.live.map(a => a.id), ...result.other.map(a => a.id),
      ...[...result.groups, ...result.caseStudies].flatMap(g => g.activities.map(a => a.id))];
    expect(displayed.sort()).toEqual(selected.activities.map(a => a.id).sort());
    expect(new Set(displayed).size).toBe(displayed.length);
    expect(JSON.stringify({ selected, points })).toBe(original);
    const withoutSavedPoints = partitionHomeResources(week, selected, null);
    expect(Object.values(withoutSavedPoints.resources).flat().map(a => a.id)).toEqual(weekly.slice(1, 5).map(a => a.id));
    expect(withoutSavedPoints.groups).toEqual([]);
    expect(withoutSavedPoints.other.map(a => a.id)).toEqual([narrated.id, pointReading.id, extra.id]);
  });

  it('keeps unrelated module grouping unchanged without scoped Studio metadata', () => {
    const week = { id: 'W', weekId: 'W', moduleId: 'OTHER' } as CanonicalWeek;
    const selected = { weekId: 'W', activities: [{ ...activity('SONG'), sourceContentType: 'song' }] } as CanonicalSelectedWeek;
    const result = partitionHomeResources(week, selected, { weeks: { W: { moduleId: 'OTHER', points: [{ id: 'P', title: 'Live & Week Overview', componentIds: ['SONG'] }] } } });
    expect(result.groups.map(g => g.point?.id)).toEqual(['P']);
    expect(result.resources.song).toEqual([]);
    expect(result.editorial).toBe(false);
  });

  it('does not infer Stakeholder weekly roles from media types, titles or unverified source roles', () => {
    const week = { id: 'W', weekId: 'W', moduleId: modules[0] } as CanonicalWeek;
    const activities = [activity('PowerPoint of the Week', 'powerpoint'), { ...activity('Unverified song'), sourceContentType: 'song' },
      { ...activity('Point podcast', 'podcast'), sourceContentType: 'point_narrated', pointNumber: 1 }];
    const selected = { weekId: 'W', activities } as CanonicalSelectedWeek;
    const result = partitionHomeResources(week, selected, null);
    expect(Object.values(result.resources).flat()).toEqual([]);
    expect(result.other.map(a => a.id)).toEqual(activities.map(a => a.id));
  });
});
