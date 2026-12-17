import { describe, expect, it } from 'vitest';
import { withoutRemovedLearner } from '../learnerProgressRemoval';

const roster = (id: string, learners: (string | number)[]) => ({
  target: { scope: 'module', id, name: `Module ${id}` },
  assignedLearners: learners.map(learnerId => ({ id: learnerId })),
});

describe('withoutRemovedLearner', () => {
  it('drops the learner from the roster the removal was made for', () => {
    const next = withoutRemovedLearner(roster('A', [1, 2]), { scope: 'module', id: 'A' }, '1');
    expect(next?.assignedLearners).toEqual([{ id: 2 }]);
  });

  it('leaves a newer module roster untouched when a removal from A completes after B opened', () => {
    const openB = roster('B', [1, 3]);
    expect(withoutRemovedLearner(openB, { scope: 'module', id: 'A' }, '1')).toBe(openB);
  });

  it('does not match a different scope that shares the id', () => {
    const freeCourse = { ...roster('A', [1]), target: { scope: 'free_course', id: 'A', name: 'A' } };
    expect(withoutRemovedLearner(freeCourse, { scope: 'module', id: 'A' }, '1')).toBe(freeCourse);
  });

  it('stays closed when the dialog was closed before the removal completed', () => {
    expect(withoutRemovedLearner(null, { scope: 'module', id: 'A' }, '1')).toBeNull();
  });
});
