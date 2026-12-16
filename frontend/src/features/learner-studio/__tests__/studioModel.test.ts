import { describe, expect, it } from 'vitest';
import { studioWeekFromCanonical, publicAssetUrl } from '../studioModel';
import type { CanonicalSelectedWeek, CanonicalWeek } from '@/api/weeklyLearningContract';

const week: CanonicalWeek = { id: 'slot:M1:1', moduleId: 'M1', weekId: 'W1', weekNumber: 1, slotNumber: 1,
  kind: 'live-session', title: 'Synthetic week', startDate: '2026-12-07', endDate: '2026-12-13',
  status: 'current', progress: 25, completedActivities: 1, totalActivities: 4,
  attendance: 'unmarked', sessionState: 'upcoming', holidayNote: '', holidays: [] };
const detail: CanonicalSelectedWeek = { weekId: week.id, liveSession: null,
  summary: { ksbCount: 1, achievedKsbCount: 0, otjhHours: null, plannedOtjhHours: 2, untimedActivities: 0 },
  activities: ['reading', 'video', 'assignment', 'quiz'].map((type, index) => ({
    id: `A${index}`, title: `Synthetic ${type}`, type, isQuiz: type === 'quiz', quizId: type === 'quiz' ? 7 : null,
    status: index === 0 ? 'completed' : 'not-started', expectedHours: .5, actualHours: index === 0 ? .25 : null,
    durationMinutes: 30, quizDuration: null, quizTimeUnit: null, ksbCodes: ['K1'], contentAvailable: true,
  })) };

describe('Studio presentation projection', () => {
  it.each(['commercial', 'apprenticeship'] as const)('preserves %s activity identity, null hours and canonical progress', kind => {
    const before = structuredClone(detail);
    const result = studioWeekFromCanonical(week, detail, 'Synthetic module', kind, '17', {
      weeks: { W1: { moduleId: 'M1', points: [{ id: 'p1', title: 'One idea', componentIds: ['A0', 'A1', 'removed'] },
        { id: 'p2', title: 'Another idea', componentIds: ['A1', 'A2'] }] } },
    }, true);
    expect(result.points.flatMap(point => point.activities.map(activity => activity.id))).toEqual(['A0', 'A1', 'A2', 'A3']);
    expect(result.summary).toMatchObject({ progress: 25, completed: 1, total: 4, actualHours: null });
    expect(result.points[0].activities[0]).toMatchObject({ status: 'completed', actualHours: .25 });
    expect(result.points[0].activities[0].href).toContain(kind);
    expect(detail).toEqual(before);
  });
  it('rejects cross-module grouping and retains all activities without granting preview actions', () => {
    const result = studioWeekFromCanonical(week, detail, 'Module', 'commercial', '17', {
      weeks: { W1: { moduleId: 'OTHER', points: [{ id: 'p', title: 'Wrong module', componentIds: ['A0'] }] } },
    }, false);
    expect(result.points).toHaveLength(1);
    expect(result.points[0].activities).toHaveLength(4);
    expect(result.points[0].activities.every(activity => activity.href === null)).toBe(true);
  });
  it('rejects credential-bearing or executable media URLs', () => {
    expect(publicAssetUrl('javascript:alert(1)')).toBeNull();
    expect(publicAssetUrl('https://user:secret@example.test/a')).toBeNull();
    expect(publicAssetUrl('/assets/document.pdf')).toBe('https://kentbusinesscollege.com/assets/document.pdf');
  });
  it('keeps reflection review, recorded KSBs and unavailable content distinct', () => {
    const input = structuredClone(detail);
    input.activities[0].reflectionKsbs = [{ codes: ['S2'], status: 'submitted_for_tutor_review' }];
    input.activities[0].recordedKsbCodes = ['B3'];
    input.activities[0].contentAvailable = false;
    const activity = studioWeekFromCanonical(week, input, 'Module', 'commercial', '17', null, true).points[0].activities[0];
    expect(activity).toMatchObject({ href: null, status: 'completed', ksbCodes: ['K1'],
      reflectionKsbs: [{ codes: ['S2'], status: 'submitted_for_tutor_review' }], recordedKsbCodes: ['B3'] });
  });
});
