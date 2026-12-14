import { describe, expect, it } from 'vitest';
import type { CanonicalSelectedWeek } from '@/api/weeklyLearning';
import { matchesWeeklySession, weeklySessionIdentity } from './weeklyLiveSession';

const activity = (occurrenceId = 'O4') => ({ id: 'C4', type: 'live_session',
  studio: { liveSession: { occurrenceId, seriesId: 'S1', sessionNumber: 4, recordingReady: true } },
} as unknown as CanonicalSelectedWeek['activities'][number]);
const session = (id: string) => ({ id } as NonNullable<CanonicalSelectedWeek['liveSession']>);

describe('Weekly session card identity', () => {
  it('matches the exact native or assigned shared occurrence', () => {
    expect(matchesWeeklySession(activity(), session('O4'), 'M')).toBe(true);
    expect(matchesWeeklySession(activity(), session('O4:M'), 'M')).toBe(true);
    expect(weeklySessionIdentity(activity())?.recordingReady).toBe(true);
  });
  it('keeps different occurrences, other module aliases and unlinked activities separate', () => {
    for (const id of ['S1', 'O5', 'O4:OTHER']) expect(matchesWeeklySession(activity(), session(id), 'M')).toBe(false);
    expect(matchesWeeklySession({ id: 'C', type: 'live_session' } as CanonicalSelectedWeek['activities'][number], session('O4'), 'M')).toBe(false);
    expect(matchesWeeklySession(activity(), null, 'M')).toBe(false);
  });
});
