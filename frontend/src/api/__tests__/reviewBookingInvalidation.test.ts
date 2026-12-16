import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { clearAllCachedResources } from '../cachedRequest';
import { bookLearnerCalendarSession, fetchLearnerCalendarEvents } from '../learnerCalendar';
import { readLearnerJson, subscribeLearnerCalendarInvalidation, subscribeLearnerReadInvalidation } from '../learnerRead';
import { fetchLearnerReviewSessions } from '../reviewSessions';

const response = (data: unknown) => new Response(JSON.stringify(data), { status: 200 });
beforeEach(clearAllCachedResources);
afterEach(() => { clearAllCachedResources(); vi.unstubAllGlobals(); });

it('refreshes only the booked learner calendars, retaining Home and Training Plan reads', async () => {
  const fetch = vi.fn().mockImplementation(async () => response({ events: [] }));
  vi.stubGlobal('fetch', fetch);
  const broad = vi.fn(); const targeted = vi.fn();
  const offBroad = subscribeLearnerReadInvalidation(broad);
  const offCalendar = subscribeLearnerCalendarInvalidation(targeted);
  try {
    const home = '/learner_api/studio/commercial/125/home/';
    const plan = '/learner_api/learner-detail/commercial/125/?content=summary';
    await readLearnerJson(home, { ttlMs: 30_000 });
    await readLearnerJson(plan, { ttlMs: 30_000 });
    await fetchLearnerCalendarEvents('commercial', '125');
    await fetchLearnerCalendarEvents('commercial', '999');
    await fetchLearnerReviewSessions('commercial', '125', true);
    fetch.mockClear();
    await bookLearnerCalendarSession('commercial', '125', { sessionType: 'mcr',
      eventKey: 'review:248:REV-SYNTHETIC:2', scheduledDate: '2026-12-17', scheduledTime: '15:00', durationMinutes: 45 });
    await readLearnerJson(home, { ttlMs: 30_000 });
    await readLearnerJson(plan, { ttlMs: 30_000 });
    await fetchLearnerCalendarEvents('commercial', '125');
    await fetchLearnerCalendarEvents('commercial', '999');
    await fetchLearnerReviewSessions('commercial', '125', true);
    expect(broad).not.toHaveBeenCalled();
    expect(targeted).toHaveBeenCalledExactlyOnceWith({ kind: 'commercial', id: '125' });
    expect(fetch.mock.calls.map(([url]) => url)).toEqual([
      '/learner_api/calendar/commercial/125/book/', '/learner_api/calendar/commercial/125/',
      '/learner_api/review-sessions/commercial/125/?content=summary',
    ]);
  } finally { offBroad(); offCalendar(); }
});

it('keeps the broad invalidation for onboarding and assignment-context writes', async () => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(response({ event: {} })));
  const broad = vi.fn(); const stop = subscribeLearnerReadInvalidation(broad);
  try {
    await bookLearnerCalendarSession('commercial', '125', { sessionType: 'mcr', bookingContext: 'monthly-assignment',
      assignmentMonth: '2026-12', scheduledDate: '2026-12-17', scheduledTime: '15:00', durationMinutes: 45 });
    expect(broad).toHaveBeenCalledOnce();
  } finally { stop(); }
});
