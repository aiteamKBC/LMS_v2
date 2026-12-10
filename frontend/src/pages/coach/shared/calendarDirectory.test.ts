import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fetchAllCoachesCalendarEvents } from './calendarEvents';

const { get } = vi.hoisted(() => ({ get: vi.fn() }));
vi.mock('@/lib/sharedGetJson', () => ({ fetchSharedJsonGet: get }));

describe('Directory calendar transport', () => {
  beforeEach(() => get.mockReset().mockResolvedValue({ calendars: [] }));

  it('includes every selected coach and the week in the shared request key', async () => {
    const signal = new AbortController().signal;
    await fetchAllCoachesCalendarEvents(signal, {
      start: '2026-12-07', end: '2026-12-11', coachEmails: ['first+coach@example.test', 'second@example.test'],
    });
    const url = new URL(get.mock.calls[0][0], 'http://localhost');
    expect(url.pathname).toBe('/coach_api/coaches/calendar');
    expect(url.searchParams.getAll('coach')).toEqual(['first+coach@example.test', 'second@example.test']);
    expect(url.searchParams.get('start')).toBe('2026-12-07');
    expect(url.searchParams.get('end')).toBe('2026-12-11');
    expect(get.mock.calls[0][1]).toEqual({ signal, credentials: 'include' });
    await fetchAllCoachesCalendarEvents(signal, { start: '2026-12-07', end: '2026-12-11', coachEmails: ['third@example.test'] });
    expect(get.mock.calls[0][0]).not.toBe(get.mock.calls[1][0]);
  });

  it('preserves omitted coach selection for existing callers', async () => {
    await fetchAllCoachesCalendarEvents(undefined, { start: '2026-12-07', end: '2026-12-11' });
    expect(new URL(get.mock.calls[0][0], 'http://localhost').searchParams.has('coach')).toBe(false);
  });
});
