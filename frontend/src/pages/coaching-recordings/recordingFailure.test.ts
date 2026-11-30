import { describe, expect, it } from 'vitest';
import type { CoachingMedia } from '@/api/coachingRecordings';
import { calendarErrorLabel, recordingLabel } from './model';

const failed = (errorCode: string): CoachingMedia => ({
  state: 'unavailable', readyCount: 0, recordings: [],
  check: { state: 'failed', checkedAt: null, errorCode },
});

describe('Recording discovery failures', () => {
  it('distinguishes changed occurrences and foreign meetings from an empty recording result', () => {
    expect(recordingLabel(failed('evidence_occurrence_changed'))).toContain('moved or cancelled');
    expect(recordingLabel(failed('evidence_external_tenant'))).toContain('another Microsoft organisation');
    expect(recordingLabel(failed('evidence_meeting_unresolved'))).toContain('availability is unverified');
  });
  it('keeps a saved Bunny video playable when its Microsoft source later fails', () => {
    expect(recordingLabel({ ...failed('evidence_meeting_unresolved'), readyCount: 1,
      recordings: [{ id: 'saved', state: 'ready', source: 'bunny' }] })).toBe('Recording available');
  });
  it('explains automatic temporary retries and tolerates older API responses', () => {
    expect(recordingLabel(failed('evidence_throttled'))).toContain('retry automatically');
    expect(recordingLabel(failed('evidence_timeout'))).toContain('retry automatically');
    expect(recordingLabel(failed('evidence_unavailable'))).toBe('Recording check failed');
    expect(calendarErrorLabel('access_revoked')).toContain('Saved recordings remain available');
  });
});
