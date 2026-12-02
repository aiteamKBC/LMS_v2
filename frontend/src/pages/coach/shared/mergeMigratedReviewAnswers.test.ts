import { describe, expect, it } from 'vitest';
import { mergeMigratedReviewAnswers } from './mergeMigratedReviewAnswers';

describe('migrated review answer conflict recovery', () => {
  it('keeps local edits and an unrelated server change after a session refresh', () => {
    expect(mergeMigratedReviewAnswers(
      { summary: 'Original', progress: 'Old' },
      { summary: 'Coach edit', progress: 'Old' },
      { summary: 'Original', progress: 'Updated by server' },
    )).toEqual({ answers: { summary: 'Coach edit', progress: 'Updated by server' }, conflicts: [] });
  });

  it('does not overwrite another change to the same answer', () => {
    expect(mergeMigratedReviewAnswers(
      { summary: 'Original' }, { summary: 'Coach edit' }, { summary: 'Another edit' },
    )).toEqual({ answers: {}, conflicts: ['summary'] });
  });

  it('distinguishes an explicitly cleared answer from an omitted answer', () => {
    expect(mergeMigratedReviewAnswers(
      { summary: 'Original' }, { summary: '' }, { summary: 'Original', newField: 'Server value' },
    )).toEqual({ answers: { summary: '', newField: 'Server value' }, conflicts: [] });
  });
});
