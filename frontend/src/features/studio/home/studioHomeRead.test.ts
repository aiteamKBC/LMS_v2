import { beforeEach, describe, expect, it, vi } from 'vitest';
import { clearAllCachedResources } from '@/api/cachedRequest';
import { invalidateLearnerReads, readLearnerJson } from '@/api/learnerRead';
import { fetchWeeklyLearning, peekWeeklyLearning, peekWeeklyLearningWeek } from '@/api/weeklyLearning';
import { fetchStudioHome, studioHomeResource, studioWeekResource } from './studioHomeRead';
import type { WeeklyLearningResponse } from '@/api/weeklyLearning';

vi.mock('@/api/learnerRead', async importOriginal => ({
  ...await importOriginal<typeof import('@/api/learnerRead')>(), readLearnerJson: vi.fn(),
}));
const empty: WeeklyLearningResponse = { modules: [], weeks: [], selectedWeek: null };
beforeEach(() => {
  clearAllCachedResources();
  vi.clearAllMocks();
  vi.mocked(readLearnerJson).mockResolvedValue(empty);
});

describe('Studio Home private projection', () => {
  it('loads an exact week with one deduplicated Studio read and keeps adjacent weeks separate', async () => {
    const week = studioWeekResource('slot:M/1:9');
    await Promise.all([week.fetch('commercial','101',{moduleId:'M/1'}), week.fetch('commercial','101',{moduleId:'M/1'})]);
    expect(readLearnerJson).toHaveBeenCalledExactlyOnceWith('/learner_api/studio/commercial/101/home/?preferCurrent=0&moduleId=M%2F1&weekId=slot%3AM%2F1%3A9');
    expect(studioHomeResource.peek('commercial','101')).toBeUndefined();
    expect(studioWeekResource('slot:M/1:10').peek('commercial','101',Infinity,'M/1')).toBeUndefined();
    await studioWeekResource('slot:M/1:10').fetch('commercial','101',{moduleId:'M/1'});
    expect(readLearnerJson).toHaveBeenCalledTimes(2);
  });

  it('does not republish an exact-week response after an account reset', async () => {
    let finish!: (response: WeeklyLearningResponse) => void;
    vi.mocked(readLearnerJson).mockReturnValueOnce(new Promise(resolve => { finish = resolve; }));
    const resource = studioWeekResource('slot:M:1');
    const pending = resource.fetch('commercial','101',{moduleId:'M'});
    clearAllCachedResources(); finish(empty); await pending;
    expect(resource.peek('commercial','101',Infinity,'M')).toBeUndefined();
  });
  it('preserves exact learner and module identities and automatic selection', async () => {
    await fetchStudioHome('commercial', '101', { moduleId: 'COPY/1 & 2', preferCurrent: true });
    expect(readLearnerJson).toHaveBeenCalledWith('/learner_api/studio/commercial/101/home/?preferCurrent=1&moduleId=COPY%2F1+%26+2');
  });

  it('leaves Tab requests and caches independent', async () => {
    await fetchStudioHome('commercial', '101');
    expect(peekWeeklyLearning('commercial', '101')).toBeUndefined();
    expect(peekWeeklyLearningWeek('commercial', '101', 'M1', 'slot:M1:1')).toBeUndefined();
    await fetchWeeklyLearning('commercial', '101', { moduleNavigation: true, preferCurrent: true });
    expect(readLearnerJson).toHaveBeenLastCalledWith('/learner_api/dashboard/commercial/101/weekly/plan/?navigation=module&preferCurrent=1');
    expect(readLearnerJson).toHaveBeenCalledTimes(2);
  });

  it('shares identical reads but separates learners, types and module hints', async () => {
    await Promise.all([fetchStudioHome('commercial','101'),fetchStudioHome('commercial','101')]);
    expect(readLearnerJson).toHaveBeenCalledTimes(1);
    await fetchStudioHome('commercial','102');
    await fetchStudioHome('apprenticeship','101');
    await fetchStudioHome('commercial','101',{moduleId:'M2'});
    expect(readLearnerJson).toHaveBeenCalledTimes(4);
  });

  it('invalidates Home after existing mutation notifications without changing Tab snapshots', async () => {
    const tab = await fetchWeeklyLearning('commercial','101');
    await fetchStudioHome('commercial','101');
    invalidateLearnerReads();
    expect(studioHomeResource.peek('commercial','101')).toBeUndefined();
    expect(peekWeeklyLearning('commercial','101')).toBe(tab);
    await fetchStudioHome('commercial','101');
    expect(readLearnerJson).toHaveBeenCalledTimes(3);
  });

  it('cannot republish an old account request after the shared account reset', async () => {
    let finish!: (response: WeeklyLearningResponse) => void;
    vi.mocked(readLearnerJson).mockReturnValueOnce(new Promise(resolve => { finish = resolve; }));
    const pending = fetchStudioHome('commercial','101');
    clearAllCachedResources();
    finish(empty);
    await pending;
    expect(studioHomeResource.peek('commercial','101',Infinity)).toBeUndefined();
  });
});
