import { expect, it } from 'vitest';
import { meetingDay } from './qualityData';

it('dates an audit by its meeting day in the app time zone, not the UTC date', () => {
  // 23:30 UTC on 30 June is 00:30 on 1 July in London (BST).
  expect(meetingDay('2026-06-30T23:30:00+00:00', 'Europe/London')).toBe('2026-07-01');
  expect(meetingDay('2026-12-01T09:00:00+00:00', 'Europe/London')).toBe('2026-12-01');
  expect(meetingDay('not a date', 'Europe/London')).toBe('not a date');
});
