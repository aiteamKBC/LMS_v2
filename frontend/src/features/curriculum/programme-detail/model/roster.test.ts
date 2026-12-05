import { describe, expect, it } from 'vitest';
import type { CurriculumProgrammeAssignedLearner } from '@/lib/curriculumApi';
import { learnerOtjhProgress } from './roster';

describe('learner OTJH progress', () => {
  it('distinguishes missing completed hours from a measured zero', () => {
    const learner = { targetHours: 100, completedHours: null } as CurriculumProgrammeAssignedLearner;
    expect(learnerOtjhProgress(learner)).toBeNull();
    expect(learnerOtjhProgress({ ...learner, completedHours: 0 })).toEqual({ done: 0, target: 100, percent: 0 });
    expect(learnerOtjhProgress({ ...learner, completedHours: 25 })).toEqual({ done: 25, target: 100, percent: 25 });
  });
});
