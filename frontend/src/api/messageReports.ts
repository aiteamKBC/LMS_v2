// Reported chat messages, for the staff named as reviewers (backend/messaging/safety.py).

import type { ChatFile, ChatImage, ChatVoice } from './messaging';

export type ReportStatus = 'open' | 'closed';

export interface MessageReport {
  id: number;
  reason: 'bullying' | 'inappropriate' | 'spam' | 'safety' | 'other';
  note: string;
  reportedBy: string;
  createdAt: string;
  message: { body: string; images: ChatImage[]; voice: ChatVoice | null; file: ChatFile | null; sender: string; senderRole: 'learner' | 'coach'; createdAt: string };
  conversation: { kind: 'group' | 'coach' | 'peer'; group: string };
  closedAt: string | null;
  closedBy: string | null;
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`/learner_api/messaging/reports/${path}`, {
      credentials: 'include',
      ...init,
      headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest' },
    });
  } catch (reason) {
    if (init?.signal?.aborted) throw reason;
    throw new Error('Could not reach the server. Please try again.');
  }
  const data = await response.json().catch(() => null);
  if (!response.ok || !data) throw new Error(data?.error || `The request failed (${response.status}).`);
  return data;
}

export const fetchMessageReports = (status: ReportStatus, before?: number | null, signal?: AbortSignal) =>
  request<{ reports: MessageReport[]; before: number | null }>(`?status=${status}${before ? `&before=${before}` : ''}`, { signal });

export const closeMessageReport = (id: number) => request<MessageReport>(`${id}/close/`, { method: 'POST', body: '{}' });

/** Works after the sender deleted the message too. */
export const reportImageUrl = (reportId: number, imageId: string, small = false) =>
  `/learner_api/messaging/reports/${reportId}/images/${imageId}/${small ? '?size=small' : ''}`;

export const reportVoiceUrl = (reportId: number) => `/learner_api/messaging/reports/${reportId}/voice/`;

export const reportFileUrl = (reportId: number) => `/learner_api/messaging/reports/${reportId}/file/`;
