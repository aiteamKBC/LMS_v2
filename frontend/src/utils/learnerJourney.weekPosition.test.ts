import { describe, expect, it } from 'vitest';
import type { LearnerDetail } from '@/api/learnerDetail';
import { buildLearnerJourney, trainingPlanWeekPosition } from './learnerJourney';

function learner(startDate: string): LearnerDetail {
  return {
    programmeStartDate: startDate,
    modules: ['Module 1', 'Module 2'],
    week: [
      { module: 'Module 1', week: 'Week 1' },
      { module: 'Module 1', week: 'Week 2' },
      { module: 'Module 2', week: 'Week 1' },
      { module: 'Module 2', week: 'Week 2' },
    ],
    components: [],
    quizAttempts: [],
  } as unknown as LearnerDetail;
}

describe('trainingPlanWeekPosition', () => {
  it('uses the active curriculum window instead of programme elapsed week 39', () => {
    const real = learner('2026-03-25');
    real.modules = ['AI in Marketing'];
    real.week = Array.from({ length: 17 }, (_, index) => ({
      module: 'AI in Marketing', week: index === 0 ? 'Masterclass' : `Week ${index + 1}`,
      moduleId: 'M', weekId: `W${index + 1}`,
      startDate: index === 10 ? '2026-12-16' : null,
      endDate: index === 10 ? '2026-12-22' : null,
    }));
    expect(trainingPlanWeekPosition(real, new Date('2026-12-16T10:00:00Z')))
      .toEqual({ current: 11, total: 17, state: 'active' });
    real.week.unshift({ module: 'AI in Marketing', moduleId: 'M', week: 'Module assessments',
      weekId: 'quiz-module-assessments::M', startDate: null, endDate: null });
    expect(trainingPlanWeekPosition(real, new Date('2026-12-16T10:00:00Z')))
      .toEqual({ current: 11, total: 17, state: 'active' });
    expect(buildLearnerJourney(real)[0].weeks.some(week => week.week === 'Module assessments')).toBe(true);
    expect(trainingPlanWeekPosition(real, new Date('2026-12-23T10:00:00Z')))
      .toEqual({ current: null, total: 17, state: 'upcoming' });
  });

  it('keeps empty Reading Weeks and uses UK midnight across DST', () => {
    const real = learner('2026-01-01');
    real.week[2] = { ...real.week[2], week: 'Reading Week', startDate: '2026-08-18', endDate: '2026-08-24' };
    expect(trainingPlanWeekPosition(real, new Date('2026-08-17T23:30:00Z')))
      .toEqual({ current: 3, total: 4, state: 'active' });
  });

  it('counts the current week across all module weeks', () => {
    expect(trainingPlanWeekPosition(learner('2026-08-03'), new Date(2026, 7, 17))).toEqual({
      current: 3,
      total: 4,
      state: 'active',
    });
  });

  it('reports an upcoming plan before its start date', () => {
    expect(trainingPlanWeekPosition(learner('2026-08-03'), new Date(2026, 7, 1))).toEqual({
      current: null,
      total: 4,
      state: 'upcoming',
    });
  });

  it('caps the current week when the plan has finished', () => {
    expect(trainingPlanWeekPosition(learner('2026-08-03'), new Date(2026, 8, 1))).toEqual({
      current: 4,
      total: 4,
      state: 'complete',
    });
  });
});
