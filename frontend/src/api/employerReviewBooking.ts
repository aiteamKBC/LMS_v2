import type { LearnerKind } from './learnerDetail';
import { invalidateLearnerCalendarCache } from './learnerCalendar';
import type { BookSessionResponse, LearnerCalendarResponse, BookSessionInput } from './learnerCalendar';
import type { MeetingBookingClient } from '@/pages/learner/reviews/MeetingBookingDialog';

async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(url, { credentials: 'include', ...init });
  const data = await response.json().catch(() => null);
  if (!response.ok || !data) throw new Error(data?.error || 'Could not load this booking. Please try again.');
  return data;
}

export function employerReviewBookingClient(employerId: string, kind: LearnerKind, learnerId: string, eventKey: string): MeetingBookingClient {
  const url = `/learner_api/employer-portal/${employerId}/learner/${kind}/${learnerId}/progress-reviews/${encodeURIComponent(eventKey)}/booking/`;
  let csrfToken = '';
  return {
    async calendar() {
      const data = await request<LearnerCalendarResponse & { csrfToken: string }>(url);
      csrfToken = data.csrfToken;
      return data;
    },
    async slots(_kind, _id, date, durationMinutes, options) {
      const params = new URLSearchParams({ date, durationMinutes: String(durationMinutes) });
      return (await request<{ times: string[] }>(`${url}?${params}`, { signal: options?.signal })).times;
    },
    async book(_kind, _id, input: BookSessionInput) {
      if (!csrfToken) throw new Error('Reload the booking form before saving.');
      const { scheduledDate, scheduledTime, durationMinutes, notes, timezoneOffsetMinutes } = input;
      const response = await request<BookSessionResponse>(url, { method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrfToken },
        body: JSON.stringify({ scheduledDate, scheduledTime, durationMinutes, notes, timezoneOffsetMinutes }) });
      invalidateLearnerCalendarCache(kind, learnerId);
      return response;
    },
  };
}
