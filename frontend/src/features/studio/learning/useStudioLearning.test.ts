import { describe, expect, it } from 'vitest';
import { studioLearnerIdentity } from './useStudioLearning';

describe('Studio learner identity', () => {
  it.each([
    ['commercial', 125],
    ['apprenticeship', 601],
  ] as const)('uses the authenticated %s learner subject', (learnerType, subjectId) => {
    expect(studioLearnerIdentity({ role: 'learner', learnerType, subjectId } as never))
      .toEqual({ kind: learnerType, id: String(subjectId) });
  });

  it('does not accept staff preview or incomplete learner identity', () => {
    expect(studioLearnerIdentity({ role: 'staff', learnerType: 'commercial', subjectId: 125 } as never)).toBeNull();
    expect(studioLearnerIdentity({ role: 'learner', learnerType: null, subjectId: 125 } as never)).toBeNull();
    expect(studioLearnerIdentity({ role: 'learner', learnerType: 'commercial', subjectId: 0 } as never)).toBeNull();
  });
});
