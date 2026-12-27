import { coachFetch } from '@/lib/coachFetch';

export type ReviewSession = {
  id: string; seriesId: string; sessionNumber: number; moduleId: string;
  title: string; startsAt: string; reportReady: boolean;
  participants: Array<{ name: string; email: string; seconds: number; sourceRecordIds: string[]; identityAmbiguous?: boolean }>;
  candidates: Array<{ learnerProfileId: number; name: string; email: string }>;
};
export type ReviewSummary = { participants: number; sessions: number };
export type ReviewInbox = { sessions?: ReviewSession[]; session?: ReviewSession; summary?: ReviewSummary; readOnly: boolean; hasNext?: boolean };

const base = '/coach_api/coach/attendance/unmatched';

async function request<T>(url: string, init: RequestInit = {}): Promise<T> {
  const controller = new AbortController();
  const timer = window.setTimeout(() => controller.abort(), 120_000);
  try {
    const response = await coachFetch(url, { ...init, signal: controller.signal, cache: 'no-store' });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || 'Attendance review is unavailable. Please retry.');
    return data;
  } catch (error) {
    if (controller.signal.aborted) throw new Error('Attendance review is taking too long. Please retry.');
    throw error;
  } finally { window.clearTimeout(timer); }
}

export function readUnmatchedAttendance(query: string): Promise<ReviewInbox> {
  return request(`${base}?${query}`);
}

export function linkUnmatchedParticipant(session: ReviewSession, person: ReviewSession['participants'][number], learnerProfileId: number) {
  return request<{ recalculation: 'complete' | 'pending' | 'failed'; learnerName: string; scope: string }>(
    `${base}/${encodeURIComponent(session.seriesId)}/${session.sessionNumber}/link`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ moduleId: session.moduleId, aliasEmail: person.email,
        sourceRecordIds: person.sourceRecordIds || [], learnerProfileId, action: 'link' }),
    });
}
