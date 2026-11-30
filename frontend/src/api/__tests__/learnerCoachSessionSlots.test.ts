import { afterEach, expect, it, vi } from 'vitest';
import { fetchCoachSessionSlots } from '../learnerCalendar';

afterEach(() => vi.unstubAllGlobals());

it.each(['catch-up', 'student-support', 'gateway'] as const)('identifies %s when requesting UK availability', async sessionType => {
  const fetch = vi.fn().mockResolvedValue({ ok: true, json: async () => ({ times: ['09:00', '09:30'] }) });
  vi.stubGlobal('fetch', fetch);
  for (const [date, offset] of [['2099-01-05', '0'], ['2099-07-06', '-60']]) {
    expect(await fetchCoachSessionSlots('commercial', '7', date, 60, { sessionType })).toEqual(['09:00', '09:30']);
    const url = new URL(fetch.mock.lastCall![0], 'http://localhost');
    expect(url.searchParams.get('sessionType')).toBe(sessionType);
    expect(url.searchParams.get('purpose')).toBe(sessionType === 'catch-up' ? 'catch-up' : 'coach-session');
    expect(url.searchParams.get('timezoneOffsetMinutes')).toBe(offset);
  }
});
