// ============================================================================
// One live chat connection and one conversation list per browser tab, shared by
// the sidebar's unread count and the Messages page.
//
// Outside React because the workspace shell is remounted on every route change,
// which would otherwise reconnect and reload each time. Nothing here polls.
// ============================================================================
import { blockLearner, deleteMessage, fetchDirectory, fetchThreads, openThread, postFavourite, postMessage, postMuted, postPhoto, postReaction, postRead, unblockLearner, ChatError, type ChatDirectory, type ChatMessage, type ChatThread, type MessageReactions, type QuotedMessage } from '@/api/messaging';
import { listenForMessages, type RealtimeMessage, type RealtimeStatus } from '@/api/messagingRealtime';
import { alertFor, hiddenConnectionMs } from './chatAlerts';
import { loadChatSettings } from './chatSettings';
import { shrinkPicture } from './shrinkPicture';

/** A group or a person. It may not have a conversation yet. */
export interface ChatTarget { key: string; kind: ChatThread['kind']; groupId?: string; recipientId?: string }

export interface OutgoingMessage { clientId: string; body: string; replyTo: QuotedMessage | null; images: File[]; voice: { file: File; seconds: number } | null; file: File | null; failed: string | null }

export interface MessagingState {
  status: RealtimeStatus;
  threads: ChatThread[] | null;
  threadsError: string | null;
  directory: ChatDirectory | null;
  directoryError: string | null;
  /** Messages not saved yet, by target key. */
  outbox: Record<string, OutgoingMessage[]>;
}

/** `message` is absent when the conversation should be reloaded: something may have been missed. */
type Listener = (update: { threadId?: string; message?: ChatMessage; previousId?: number | null; deletedId?: number; reacted?: MessageReactions & { messageId: number } }) => void;

const FIRST_LOAD_MS = 1500;
const LINGER_MS = 5000;
const EMPTY: MessagingState = { status: 'connecting', threads: null, threadsError: null, directory: null, directoryError: null, outbox: {} };

let state = EMPTY;
let account: string | null = null;
let generation = 0; // a reply for an earlier account is dropped
let users = 0;
let stop: (() => void) | null = null;
let linger: number | undefined;
let loading: Promise<void> | null = null;
let outdated = false; // something changed while the list was loading
let sending: Record<string, Promise<void>> = {};
const views = new Set<() => void>();
const listeners = new Set<Listener>();

/** Unsent text, pictures and document, and the message they answer, by target key. Not in `state`, so typing does not redraw the list. */
export const drafts = new Map<string, { body: string; replyTo: QuotedMessage | null; images: File[]; file: File | null }>();

function set(change: Partial<MessagingState>) {
  state = { ...state, ...change };
  views.forEach(view => view());
}

const text = (reason: unknown) => (reason instanceof Error ? reason.message : 'Please try again.');
const emit: Listener = update => listeners.forEach(listener => listener(update));

export const messagingState = () => state;
export function subscribeMessaging(view: () => void) { views.add(view); return () => { views.delete(view); }; }
export function onChatUpdate(listener: Listener) { listeners.add(listener); return () => { listeners.delete(listener); }; }

export const targetKey = (thread: ChatThread) =>
  (thread.kind === 'group' ? `group:${thread.groupId}`
    : thread.recipientId ? `learner:${thread.recipientId}` : 'coach'); // a learner's coach has no recipientId

export function refreshThreads(): Promise<void> {
  if (loading) { outdated = true; return loading; }
  const mine = generation;
  const current = (async () => {
    // Repeated when a message arrived meanwhile, but never endlessly.
    for (let attempt = 0; attempt < 3; attempt += 1) {
      outdated = false;
      try {
        const threads = await fetchThreads();
        if (mine !== generation) return;
        set({ threads, threadsError: null });
      } catch (reason) {
        if (mine === generation) set({ threadsError: text(reason) });
        return;
      }
      if (!outdated) return;
    }
  })().finally(() => { if (loading === current) loading = null; });
  loading = current;
  return current;
}

export async function refreshDirectory() {
  const mine = generation;
  try {
    const directory = await fetchDirectory();
    if (mine === generation) set({ directory, directoryError: null });
  } catch (reason) {
    if (mine === generation) set({ directoryError: text(reason) });
  }
}

const update = (threadId: string, change: (thread: ChatThread) => Partial<ChatThread>) => {
  if (loading) outdated = true;
  set({ threads: state.threads?.map(thread => (thread.id === threadId ? { ...thread, ...change(thread) } : thread)) ?? null });
};

const latest = ({ id, body, deleted, images, voice, file, sender, isMine, createdAt }: ChatMessage) =>
  ({ lastMessage: { id, body, deleted, imageCount: images.length, voice, file, sender, isMine, createdAt }, updatedAt: createdAt });

function receive({ threadId, previousId, message }: RealtimeMessage) {
  emit({ threadId, message, previousId });
  if (loading) outdated = true;
  if (!state.threads) return;
  const thread = state.threads.find(item => item.id === threadId);
  const last = thread?.lastMessage?.id ?? null;
  if (last !== null && message.id <= last) return; // already counted
  if (!message.isMine) {
    const keyOf = () => { const found = state.threads?.find(item => item.id === threadId); return found && targetKey(found); };
    void alertFor({ threadId, keyOf, messageId: message.id, muted: Boolean(thread?.muted) });
  }
  if (!thread || last !== previousId) { void refreshThreads(); return; }
  update(threadId, ({ unread }) => ({ ...latest(message), unread: unread + (message.isMine ? 0 : 1) }));
}

function hide(threadId: string, messageId: number) {
  emit({ threadId, deletedId: messageId });
  update(threadId, ({ lastMessage }) => (lastMessage?.id === messageId ? { lastMessage: { ...lastMessage, body: '', deleted: true, imageCount: 0, voice: null, file: null } } : {}));
}

/** Delete one of this person's own messages for everyone. */
export async function removeMessage(threadId: string, messageId: number) {
  const mine = generation;
  await deleteMessage(messageId);
  if (mine === generation) hide(threadId, messageId);
}

/** Choose an emoji for a message, or take this person's back with null. */
export async function reactTo(threadId: string, messageId: number, emoji: string | null) {
  const mine = generation;
  const now = await postReaction(messageId, emoji);
  if (mine === generation) emit({ threadId, reacted: { messageId, ...now } });
}

function listen() {
  // Usually the first sync loads the list. Do not wait for a slow connection.
  const first = window.setTimeout(() => { if (!state.threads) void refreshThreads(); }, FIRST_LOAD_MS);
  const end = listenForMessages({
    onMessage: receive,
    onDeleted: ({ threadId, messageId }) => hide(threadId, messageId),
    onRead: ({ threadId, seenThrough }) => update(threadId, thread => ({ seenThrough: Math.max(thread.seenThrough, seenThrough) })),
    onReaction: ({ threadId, messageId, reactions, reactionsVersion }) => emit({ threadId, reacted: { messageId, reactions, reactionsVersion } }),
    hiddenMs: hiddenConnectionMs,
    onSync: () => { window.clearTimeout(first); void refreshThreads(); emit({}); },
    onStatus: status => {
      if (status !== state.status) set({ status });
      if (status === 'off') { window.clearTimeout(first); if (!state.threads) void refreshThreads(); }
    },
  });
  stop = () => { window.clearTimeout(first); end(); stop = null; };
}

/** Keep the connection open until the returned function is called. */
export function connectMessaging(accountId: string): () => void {
  window.clearTimeout(linger);
  if (accountId !== account) {
    stop?.();
    generation += 1;
    [account, loading, outdated, sending] = [accountId, null, false, {}];
    drafts.clear();
    loadChatSettings(accountId);
    set(EMPTY);
  }
  users += 1;
  if (!stop) listen();
  let done = false;
  return () => {
    if (done) return;
    done = true;
    users -= 1;
    // Changing page drops the last user for a moment.
    if (!users) linger = window.setTimeout(() => stop?.(), LINGER_MS);
  };
}

/** The Refresh button: also tries the connection again if it had given up. */
export function refreshMessaging() {
  if (state.status === 'off' && stop) { stop(); listen(); }
  emit({});
  return Promise.all([refreshThreads(), refreshDirectory()]);
}

export function markRead(threadId: string, messageId: number) {
  update(threadId, () => ({ unread: 0 }));
  // If this fails, the next load of the list shows it as unread again.
  postRead(threadId, messageId).then(() => { if (loading) outdated = true; }, () => {});
}

function setOutgoing(key: string, change: (items: OutgoingMessage[]) => OutgoingMessage[]) {
  set({ outbox: { ...state.outbox, [key]: change(state.outbox[key] ?? []) } });
}

export const discardMessage = (key: string, clientId: string) =>
  setOutgoing(key, items => items.filter(item => item.clientId !== clientId));

/** The conversation with this target, started if there is none yet. Null when the account changed meanwhile. */
async function threadFor(target: ChatTarget): Promise<ChatThread | null> {
  const mine = generation;
  const thread = state.threads?.find(item => targetKey(item) === target.key);
  if (thread) return thread;
  const opened = await openThread(target);
  if (mine !== generation) return null;
  if (loading) outdated = true;
  if (!state.threads?.some(item => item.id === opened.id)) set({ threads: [opened, ...(state.threads ?? [])] });
  return opened;
}

/** Block or unblock a classmate. The conversation is what carries the state, so one is started if needed. */
export async function setBlocked(target: ChatTarget, blocked: boolean) {
  const mine = generation;
  const thread = await threadFor(target);
  if (!thread || !target.recipientId) return;
  await (blocked ? blockLearner : unblockLearner)(target.recipientId);
  if (mine !== generation) return;
  // The other learner may have a block of their own, which only the server knows.
  update(thread.id, () => ({ blockedByMe: blocked, canSend: false }));
  await refreshThreads();
}

/** From the settings, where the conversation may no longer exist. */
export async function unblock(recipientId: string) {
  const mine = generation;
  await unblockLearner(recipientId);
  if (mine === generation) await refreshThreads();
}

/** Stop or restart alerts for one conversation, for this person only. */
export async function setMuted(target: ChatTarget, muted: boolean) {
  const mine = generation;
  const thread = await threadFor(target);
  if (!thread) return;
  await postMuted(thread.id, muted);
  if (mine === generation) update(thread.id, () => ({ muted }));
}

/** Change or remove this person's own photo, or with `groupId` the group's. */
export async function changePhoto(file: File | null, groupId?: string) {
  // Phone photos can be larger than the server takes. One this browser cannot read goes as it is, and the server answers.
  const small = file && await shrinkPicture(file, 1024).catch(() => file);
  await postPhoto(small, groupId);
  await refreshDirectory();
}

/** Keep one conversation at the top of this person's list. */
export async function setFavourite(target: ChatTarget, favourite: boolean) {
  const mine = generation;
  const thread = await threadFor(target);
  if (!thread) return;
  await postFavourite(thread.id, favourite);
  if (mine === generation) update(thread.id, () => ({ favourite }));
}

/** Send, or try again when `clientId` is one that failed. Messages to one target go in order. */
export function sendMessage(target: ChatTarget, { body, replyTo = null, images = [], voice = null, file = null, clientId = crypto.randomUUID() }: {
  body: string; replyTo?: QuotedMessage | null; images?: File[]; voice?: OutgoingMessage['voice']; file?: File | null; clientId?: string;
}): Promise<void> {
  const { key } = target;
  const mine = generation;
  setOutgoing(key, items => (items.some(item => item.clientId === clientId)
    ? items.map(item => (item.clientId === clientId ? { ...item, failed: null } : item))
    : [...items, { clientId, body, replyTo, images, voice, file, failed: null }]));
  const attempt = async () => {
    if (mine !== generation) return;
    try {
      const thread = await threadFor(target);
      if (!thread) return;
      const { id } = thread;
      const saved = await postMessage(id, { body, clientId, replyTo: replyTo?.id, images, voice: voice?.file, file: file ?? undefined });
      if (mine !== generation) return;
      emit({ threadId: id, message: saved });
      update(id, ({ lastMessage }) => ({ canSend: true, ...(lastMessage && lastMessage.id >= saved.id ? {} : latest(saved)) }));
      discardMessage(key, clientId);
    } catch (reason) {
      if (mine !== generation) return;
      setOutgoing(key, items => items.map(item => (item.clientId === clientId ? { ...item, failed: text(reason) } : item)));
      if (reason instanceof ChatError && reason.status === 403) void refreshThreads(); // no longer a member
    }
  };
  sending[key] = (sending[key] ?? Promise.resolve()).then(attempt);
  return sending[key];
}
