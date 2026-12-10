import { describe, expect, it, vi } from 'vitest';
import { renderHook } from '@testing-library/react';
import { studioLearnerIdentity, useStudioLearning } from './useStudioLearning';

const moduleRead = vi.hoisted(() => ({ params: {} as { moduleId?: string }, weekly: vi.fn(() => ({ real: null })) }));
vi.mock('react-router-dom', () => ({ useParams: () => moduleRead.params }));
vi.mock('@/hooks/useAuth', () => ({ useAuth: () => ({ auth: { account: { role: 'learner', learnerType: 'commercial', subjectId: 125 } } }) }));
vi.mock('@/hooks/useWeeklyLearning', () => ({ useWeeklyLearning: moduleRead.weekly, useWeeklyLearningWeek: vi.fn() }));
vi.mock('@/hooks/useLearnerSummaryParam', () => ({ useLearnerSummaryParam: () => ({ real: null }) }));
vi.mock('@/hooks/useWebPointPlan', () => ({ useWebPointPlan: () => ({ data: null }) }));

it('reads the route module for Week, Point and Activity routes instead of falling back to the home module', () => {
  moduleRead.params = { moduleId: 'M2' };
  const hook = renderHook(() => useStudioLearning());
  expect(moduleRead.weekly).toHaveBeenLastCalledWith('commercial', '125', true, 'M2', true, true, true);
  hook.unmount();
  moduleRead.params = {};
  const home = renderHook(() => useStudioLearning());
  expect(moduleRead.weekly).toHaveBeenLastCalledWith('commercial', '125', true, null, true, true, true);
  home.unmount();
});

describe('Studio learner identity', () => {
  it.each([
    ['commercial', 125],
    ['apprenticeship', 601],
  ] as const)('uses the authenticated %s learner subject', (learnerType, subjectId) => {
    expect(studioLearnerIdentity({ role: 'learner', learnerType, subjectId } as never))
      .toEqual({ kind: learnerType, id: String(subjectId) });
  });

  it('accepts an explicit staff/admin learner preview without changing bare Studio identity rules', () => {
    expect(studioLearnerIdentity({ role: 'staff', learnerType: 'commercial', subjectId: 125 } as never)).toBeNull();
    expect(studioLearnerIdentity({ role: 'staff' } as never, { kind: 'commercial', id: '125' }))
      .toEqual({ kind: 'commercial', id: '125' });
    expect(studioLearnerIdentity({ role: 'admin' } as never, { kind: 'apprenticeship', id: '601' }))
      .toEqual({ kind: 'apprenticeship', id: '601' });
    expect(studioLearnerIdentity({ role: 'admin' } as never, { kind: 'commercial', id: '0' })).toBeNull();
    expect(studioLearnerIdentity({ role: 'learner', learnerType: null, subjectId: 125 } as never)).toBeNull();
    expect(studioLearnerIdentity({ role: 'learner', learnerType: 'commercial', subjectId: 0 } as never)).toBeNull();
  });
});
