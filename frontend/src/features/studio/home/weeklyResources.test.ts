import { describe, expect, it } from 'vitest';
import type { CanonicalSelectedWeek, CanonicalWeek } from '@/api/weeklyLearning';
import { partitionHomeResources } from './weeklyResources';

const week: CanonicalWeek = { id: 'M:2', moduleId: 'M', weekId: 'W', slotNumber: 2, weekNumber: 1,
  kind: 'live-session', title: 'Week', startDate: '', endDate: '', status: 'current', progress: 0,
  completedActivities: 0, totalActivities: 0, attendance: 'unmarked', sessionState: 'unmarked', holidayNote: '', holidays: [] };
function activity(id: string, extra: Partial<CanonicalSelectedWeek['activities'][number]> = {}): CanonicalSelectedWeek['activities'][number] {
  return { id, title: id, type: 'video', isQuiz: false, status: 'not-started', expectedHours: null, actualHours: null,
    durationMinutes: null, quizDuration: null, quizTimeUnit: null, ksbCodes: [], contentAvailable: true, ...extra };
}
function selected(activities: CanonicalSelectedWeek['activities']): CanonicalSelectedWeek {
  return { weekId: 'M:2', activities, liveSession: null, summary: { ksbCount: 0, achievedKsbCount: 0,
    otjhHours: null, plannedOtjhHours: 0, untimedActivities: 0 } };
}

describe('weekly editorial roles', () => {
  it('uses explicit roles independently of media format and never guesses from titles', () => {
    const result = partitionHomeResources(week, selected([
      activity('song', { sourceContentType: 'song' }), activity('podcast', { sourceContentType: 'podcast' }),
      activity('chapter', { sourceContentType: 'chapter_reading', type: 'reading' }),
      activity('Song of the Week', { type: 'podcast' }),
    ]), null);
    expect(result.resources.song.map(row => row.id)).toEqual(['song']);
    expect(result.resources.podcast.map(row => row.id)).toEqual(['podcast']);
    expect(result.resources.chapter_reading.map(row => row.id)).toEqual(['chapter']);
    expect(result.other.map(row => row.id)).toEqual(['Song of the Week']);
  });

  it('excludes Point membership, pointNumber, point roles and linked reading chains', () => {
    const result = partitionHomeResources(week, selected([
      activity('member', { sourceContentType: 'song' }),
      activity('numbered', { sourceContentType: 'podcast', pointNumber: 1 }),
      activity('narrated', { sourceContentType: 'point_narrated', sourceReadingComponentIds: ['reading'] }),
      activity('reading', { sourceContentType: 'chapter_reading' }),
      activity('linked', { sourceContentType: 'song', sourceReadingComponentIds: ['reading'] }),
    ]), { weeks: { W: { moduleId: 'M', points: [{ id: 'P', title: 'Point 1', componentIds: ['member'] }] } } });
    expect(Object.values(result.resources).flat()).toEqual([]);
    expect(result.groups).toHaveLength(1);
  });

  it('treats Live & Overview as a weekly container and removes only displayed resources from extras', () => {
    const result = partitionHomeResources(week, selected([
      activity('song', { sourceContentType: 'song' }), activity('live'), activity('point'),
    ]), { weeks: { W: { moduleId: 'M', points: [
      { id: 'O', title: 'Live & Overview', componentIds: ['song', 'live'] },
      { id: 'P', title: 'Point 1', componentIds: ['point'] },
    ] } } });
    expect(result.resources.song.map(row => row.id)).toEqual(['song']);
    expect(result.groups.map(row => row.point?.id)).toEqual(['P']);
    expect(result.other.map(row => row.id)).toEqual(['live']);
  });

  it('does not import resources or groups from another physical module/week copy', () => {
    const result = partitionHomeResources(week, selected([activity('own', { sourceContentType: 'song' })]), {
      weeks: { W: { moduleId: 'OTHER_COPY', points: [{ id: 'P', title: 'Other Point', componentIds: ['own', 'foreign'] }] } },
    });
    expect(result.resources.song.map(row => row.id)).toEqual(['own']);
    expect(result.groups).toEqual([]);
  });

  it('does not promote a Point member claimed first by an overlapping overview group', () => {
    const result = partitionHomeResources(week, selected([activity('shared', { sourceContentType: 'song' })]), {
      weeks: { W: { moduleId: 'M', points: [
        { id: 'O', title: 'Live & Overview', componentIds: ['shared'] },
        { id: 'P', title: 'Point 1', componentIds: ['shared'] },
      ] } },
    });
    expect(result.resources.song).toEqual([]);
    // Unified week ownership: the actual teaching Point wins an overlap with
    // the overview container; the activity stays accessible exactly once.
    expect(result.groups.flatMap(group => group.activities.map(row => row.id))).toEqual(['shared']);
    expect(result.other).toEqual([]);
  });
});
