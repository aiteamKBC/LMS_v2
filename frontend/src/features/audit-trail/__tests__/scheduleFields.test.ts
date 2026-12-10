import { describe, expect, it } from 'vitest';
import { scheduleValueLabel, visibleAuditChanges } from '../scheduleFields';

const field = (name: string) => ({ field: name });

describe('live-session schedule in the audit trail', () => {
  it('drops the UTC copies when the UK date or time they repeat is in the same save', () => {
    const changes = [
      field('settings.sessionDate'), field('settings.sessionDateTimeUtc'), field('settings.sessionDay'),
      field('settings.sessionTime'), field('settings.teamsDurationMinutes'), field('settings.teamsStartDateTimeUtc'),
    ];
    expect(visibleAuditChanges(changes).map(change => change.field)).toEqual([
      'settings.sessionDate', 'settings.sessionDay', 'settings.sessionTime', 'settings.teamsDurationMinutes',
    ]);
  });

  it('keeps a UTC change that is the only record of the move', () => {
    const changes = [field('settings.teamsStartDateTimeUtc'), field('title')];
    expect(visibleAuditChanges(changes)).toEqual(changes);
  });

  it('says schedule values in UK time and plain words', () => {
    // 08:00 UTC in May is 09:00 in the UK (BST); in March it is still GMT.
    expect(scheduleValueLabel('settings.teamsStartDateTimeUtc', '2028-05-24T08:00:00+00:00')).toBe('Wed, 24 May 2028, 09:00 UK time');
    expect(scheduleValueLabel('settings.sessionDateTimeUtc', '2028-03-22T09:00:00+00:00')).toBe('Wed, 22 Mar 2028, 09:00 UK time');
    expect(scheduleValueLabel('settings.sessionDate', '2028-05-24')).toBe('Wed, 24 May 2028');
    expect(scheduleValueLabel('settings.teamsDurationMinutes', '120')).toBe('2 hours');
    expect(scheduleValueLabel('settings.teamsDurationMinutes', '90')).toBe('1 hour 30 minutes');
    expect(scheduleValueLabel('settings.sessionTime', '09:00')).toBe('09:00');
    expect(scheduleValueLabel('settings.sessionDate', '')).toBe('Not set');
  });

  it('leaves every other field to the general wording', () => {
    expect(scheduleValueLabel('title', 'Quiz 1')).toBeNull();
  });
});
