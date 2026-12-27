import { describe, expect, it } from 'vitest';
import { isRequiredActivity, optionalVideoTimePrompt, subjectActivityHours } from './activityPlan';

describe('optional video time', () => {
  const video = { type: 'video', expectedOtjh: 0.08, optionalVideo: true };

  it('prompts before a zero-time finish without treating planned time as measured time', () => {
    expect(optionalVideoTimePrompt(video, 0)).toContain('Enter your study time');
    expect(optionalVideoTimePrompt(video, 1)).toBeUndefined();
    expect(subjectActivityHours({ native: video })).toBe(0.08);
    expect(isRequiredActivity(video)).toBe(false);
  });

  it('keeps other activities and ordinary videos on their existing completion flow', () => {
    for (const activity of [{ ...video, type: 'reading' }, { ...video, optionalVideo: false }]) {
      expect(optionalVideoTimePrompt(activity, 0)).toBeUndefined();
      expect(isRequiredActivity(activity)).toBe(true);
    }
  });
});
