// Chat between learners and coaches (backend/messaging, described in its API.md).
// Not the switched-off demo chat in api/chat.ts.

export interface ChatMessage {
  id: number;
  body: string;
  sender: string;
  senderRole: 'learner' | 'coach';
  isMine: boolean;
  createdAt: string;
  /** Only on this person's own messages: the reference they were sent with. */
  clientId: string | null;
}

export interface ChatThread {
  id: string;
  kind: 'group' | 'coach' | 'peer';
  name: string;
  unread: number;
  updatedAt: string;
  lastMessage: { id: number; body: string; sender: string; isMine: boolean; createdAt: string } | null;
  groupId?: string;
  recipientId?: string;
  canSend: boolean;
}

export interface ChatDirectory {
  people: { id: string; name: string }[];
  groups: { id: string; name: string; memberCount: number }[];
}

export type ReportReason = 'bullying' | 'inappropriate' | 'spam' | 'safety' | 'other';

export class ChatError extends Error {
  readonly status: number;
  constructor(message: string, status: number) {
    super(message);
    this.status = status;
  }
}

async function request<T>(path: string, body?: unknown): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`/learner_api/messaging/${path}`, {
      method: body === undefined ? 'GET' : 'POST',
      credentials: 'include',
      headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest' },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    throw new ChatError('Could not reach the server.', 0);
  }
  const data = await response.json().catch(() => null);
  if (!response.ok || !data) throw new ChatError(data?.error || `The request failed (${response.status}).`, response.status);
  return data;
}

export const fetchThreads = async () => (await request<{ threads: ChatThread[] }>('threads/')).threads;

export const fetchDirectory = () => request<ChatDirectory>('directory/');

/** Finds the conversation, or starts it. */
export const openThread = (chat: { groupId?: string; recipientId?: string }) => request<ChatThread>('threads/', chat.groupId
  ? { kind: 'group', groupId: chat.groupId }
  : { kind: 'coach', recipientId: chat.recipientId });

export const fetchMessages = (threadId: string, before?: number) =>
  request<{ messages: ChatMessage[]; before: number | null }>(`threads/${threadId}/messages/${before ? `?before=${before}` : ''}`);

/** Safe to repeat with the same `clientId`: the message is saved once. */
export const postMessage = (threadId: string, body: string, clientId: string) =>
  request<ChatMessage>(`threads/${threadId}/messages/`, { body, clientId });

export const postRead = (threadId: string, messageId: number) =>
  request<{ readThrough: number }>(`threads/${threadId}/read/`, { messageId });

export const reportMessage = (messageId: number, reason: ReportReason, note: string) =>
  request<{ id: number }>(`messages/${messageId}/report/`, { reason, note });
