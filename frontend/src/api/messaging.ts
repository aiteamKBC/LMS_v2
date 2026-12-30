// Chat between learners and coaches (backend/messaging, described in its API.md).
// Not the switched-off demo chat in api/chat.ts.

/** The start of a message that another one answers. */
export interface QuotedMessage { id: number; body: string; sender: string; isMine: boolean }

export interface ChatMessage {
  id: number;
  body: string;
  sender: string;
  senderRole: 'learner' | 'coach';
  isMine: boolean;
  createdAt: string;
  /** Only on this person's own messages: the reference they were sent with. */
  clientId: string | null;
  replyTo: QuotedMessage | null;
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
  /** The last message that everyone else in the conversation has read, or 0. */
  seenThrough: number;
  /** Only on a conversation between two learners. */
  blockedByMe?: boolean;
}

export interface ChatDirectory {
  people: { id: string; name: string }[];
  /** A learner's own coach; null for a coach, or when none is confirmed. */
  coach: { id: string; name: string } | null;
  groups: { id: string; name: string; memberCount: number }[];
}

export interface GroupMember { id: string; name: string; role: 'learner' | 'coach'; isMe: boolean }

export type ReportReason = 'bullying' | 'inappropriate' | 'spam' | 'safety' | 'other';

export class ChatError extends Error {
  readonly status: number;
  constructor(message: string, status: number) {
    super(message);
    this.status = status;
  }
}

async function request<T>(path: string, body?: unknown, method = body === undefined ? 'GET' : 'POST'): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`/learner_api/messaging/${path}`, {
      method,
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

export const fetchGroupMembers = async (groupId: string) =>
  (await request<{ members: GroupMember[] }>(`members/?groupId=${encodeURIComponent(groupId)}`)).members;

/** Finds the conversation, or starts it. */
export const openThread = ({ kind, groupId, recipientId }: { kind: ChatThread['kind']; groupId?: string; recipientId?: string }) =>
  request<ChatThread>('threads/', { kind, groupId, recipientId }); // absent ones are left out of the JSON

export const fetchMessages = (threadId: string, before?: number) =>
  request<{ messages: ChatMessage[]; before: number | null }>(`threads/${threadId}/messages/${before ? `?before=${before}` : ''}`);

/** Safe to repeat with the same `clientId`: the message is saved once. */
export const postMessage = (threadId: string, body: string, clientId: string, replyTo?: number) =>
  request<ChatMessage>(`threads/${threadId}/messages/`, { body, clientId, replyTo });

export const postRead = (threadId: string, messageId: number) =>
  request<{ readThrough: number }>(`threads/${threadId}/read/`, { messageId });

export const reportMessage = (messageId: number, reason: ReportReason, note: string) =>
  request<{ id: number }>(`messages/${messageId}/report/`, { reason, note });

/** Learners only. Stops private messages both ways; the group and coach chats are not affected. */
export const blockLearner = (recipientId: string) => request<{ blocked: boolean }>('blocks/', { recipientId });

export const unblockLearner = (recipientId: string) => request<{ blocked: boolean }>(`blocks/${recipientId}/`, undefined, 'DELETE');
