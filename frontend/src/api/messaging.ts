// Chat between learners and coaches (backend/messaging, described in its API.md).
// Not the switched-off demo chat in api/chat.ts.

/** Sizes are of the large copy, so its space can be kept before it loads. */
export interface ChatImage { id: string; width: number; height: number }

export interface ChatVoice { seconds: number }

/** A document. `size` is in bytes. */
export interface ChatFile { name: string; size: number }

/** `names` leaves out this person, whose own reaction is `mine`. */
export interface Reaction { emoji: string; count: number; mine: boolean; names: string[] }
/** The higher version is the newer one. */
export interface MessageReactions { reactions: Reaction[]; reactionsVersion: number }

/** The start of a message that another one answers. */
export interface QuotedMessage { id: number; body: string; deleted: boolean; imageCount: number; voice: ChatVoice | null; file: ChatFile | null; sender: string; isMine: boolean }

export interface ChatMessage extends MessageReactions {
  id: number;
  /** Empty when deleted or a voice message, and possibly when there are pictures or a document. */
  body: string;
  deleted: boolean;
  images: ChatImage[];
  voice: ChatVoice | null;
  file: ChatFile | null;
  sender: string;
  senderRole: 'learner' | 'coach';
  senderPhoto: string | null;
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
  lastMessage: { id: number; body: string; deleted: boolean; imageCount: number; voice: ChatVoice | null; file: ChatFile | null; sender: string; isMine: boolean; createdAt: string } | null;
  groupId?: string;
  recipientId?: string;
  canSend: boolean;
  /** The last message that everyone else in the conversation has read, or 0. */
  seenThrough: number;
  /** This person asked for no alerts here. It still counts as unread. */
  muted: boolean;
  /** Kept at the top of this person's list. */
  favourite: boolean;
  /** Only on a conversation between two learners. */
  blockedByMe?: boolean;
}

/** `photo` is the id for `photoUrl`. */
interface Named { name: string; photo: string | null }

export interface ChatDirectory {
  me: Named;
  people: ({ id: string } & Named)[];
  /** A learner's own coach; null for a coach, or when none is confirmed. */
  coach: ({ id: string } & Named) | null;
  groups: ({ id: string; memberCount: number } & Named)[];
}

export interface GroupMember { id: string; name: string; role: 'learner' | 'coach'; isMe: boolean; photo: string | null }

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
      // The browser writes a form's own Content-Type.
      headers: { ...(body instanceof FormData ? {} : { 'Content-Type': 'application/json' }), 'X-Requested-With': 'XMLHttpRequest' },
      body: body instanceof FormData ? body : body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    throw new ChatError('Could not reach the server.', 0);
  }
  const data = await response.json().catch(() => null);
  if (!response.ok || !data) throw new ChatError(data?.error || `The request failed (${response.status}).`, response.status);
  return data;
}

/** `open`: the chat is open to this sign-in; during a trial only to the people named on the server. `reviewer`: may read reported messages. `files`: documents can be sent. */
export const fetchChatAccess = () => request<{ open: boolean; reviewer: boolean; files: boolean }>('access/');

export const fetchThreads = async () => (await request<{ threads: ChatThread[] }>('threads/')).threads;

export const fetchDirectory = () => request<ChatDirectory>('directory/');

export const fetchGroupMembers = async (groupId: string) =>
  (await request<{ members: GroupMember[] }>(`members/?groupId=${encodeURIComponent(groupId)}`)).members;

/** Finds the conversation, or starts it. */
export const openThread = ({ kind, groupId, recipientId }: { kind: ChatThread['kind']; groupId?: string; recipientId?: string }) =>
  request<ChatThread>('threads/', { kind, groupId, recipientId }); // absent ones are left out of the JSON

/** The newest page, or the one before `before`. With `through`, a longer one that reaches that message if it can. */
export const fetchMessages = (threadId: string, before?: number, through?: number) =>
  request<{ messages: ChatMessage[]; before: number | null }>(`threads/${threadId}/messages/${before ? `?before=${before}${through ? `&through=${through}` : ''}` : ''}`);

export type FoundMessage = QuotedMessage & { createdAt: string };

/** Newest first. */
export const searchMessages = (threadId: string, text: string, before?: number) =>
  request<{ messages: FoundMessage[]; before: number | null }>(`threads/${threadId}/search/`, { text, before });

/** Safe to repeat with the same `clientId`: the message is saved once. */
export function postMessage(threadId: string, { body, clientId, replyTo, images, voice, file }: {
  body: string; clientId: string; replyTo?: number; images: File[]; voice?: File; file?: File;
}) {
  const path = `threads/${threadId}/messages/`;
  if (!images.length && !voice && !file) return request<ChatMessage>(path, { body, clientId, replyTo });
  const form = new FormData();
  if (body) form.set('body', body);
  form.set('clientId', clientId);
  if (replyTo) form.set('replyTo', String(replyTo));
  images.forEach(image => form.append('images', image));
  if (voice) form.set('voice', voice);
  if (file) form.set('file', file);
  return request<ChatMessage>(path, form);
}

export const imageUrl = (id: string, small = false) => `/learner_api/messaging/images/${id}/${small ? '?size=small' : ''}`;

export const photoUrl = (id: string) => `/learner_api/messaging/photos/${id}/`;

/** This person's own photo, or with `groupId` the group's, which only its coach can change. Null removes it. */
export function postPhoto(file: Blob | null, groupId?: string) {
  const path = groupId ? `members/photo/?groupId=${encodeURIComponent(groupId)}` : 'photo/';
  if (!file) return request<{ photo: null }>(path, undefined, 'DELETE');
  const form = new FormData();
  form.set('photo', file);
  return request<{ photo: string }>(path, form);
}

export const voiceUrl = (messageId: number) => `/learner_api/messaging/messages/${messageId}/voice/`;

export const fileUrl = (messageId: number) => `/learner_api/messaging/messages/${messageId}/file/`;

/** Own messages, within an hour of sending. */
export const deleteMessage = (messageId: number) => request<ChatMessage>(`messages/${messageId}/`, undefined, 'DELETE');

export const postRead = (threadId: string, messageId: number) =>
  request<{ readThrough: number }>(`threads/${threadId}/read/`, { messageId });

export const postMuted = (threadId: string, muted: boolean) => request<{ muted: boolean }>(`threads/${threadId}/mute/`, { muted });

export const postFavourite = (threadId: string, favourite: boolean) => request<{ favourite: boolean }>(`threads/${threadId}/favourite/`, { favourite });

/** One for each person; null takes it back. */
export const postReaction = (messageId: number, emoji: string | null) => request<MessageReactions>(`messages/${messageId}/reaction/`, { emoji });

export const reportMessage = (messageId: number, reason: ReportReason, note: string) =>
  request<{ id: number }>(`messages/${messageId}/report/`, { reason, note });

/** Learners only. Stops private messages both ways; the group and coach chats are not affected. */
export const blockLearner = (recipientId: string) => request<{ blocked: boolean }>('blocks/', { recipientId });

/** The learners this learner blocked. */
export const fetchBlocks = async () => (await request<{ blocks: { id: string; name: string }[] }>('blocks/')).blocks;

export const unblockLearner = (recipientId: string) => request<{ blocked: boolean }>(`blocks/${recipientId}/`, undefined, 'DELETE');
