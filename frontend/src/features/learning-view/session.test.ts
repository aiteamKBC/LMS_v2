import { afterEach, describe, expect, it } from 'vitest';
import { clearLearningViewSelection, readLearningViewSelection, rememberLearningViewSelection } from './session';

afterEach(() => clearLearningViewSelection());

describe('learning view session preference', () => {
  it('keeps the selected view for the same account in this browser session', () => {
    rememberLearningViewSelection(42, 'studio');
    expect(readLearningViewSelection(42)).toBe('studio');
  });

  it('never carries one learner selection into another account', () => {
    rememberLearningViewSelection(42, 'tab');
    expect(readLearningViewSelection(43)).toBeNull();
  });

  it('clears the preference without fabricating a default', () => {
    rememberLearningViewSelection(42, 'studio');
    clearLearningViewSelection();
    expect(readLearningViewSelection(42)).toBeNull();
  });
});

