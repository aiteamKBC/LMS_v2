import { useCallback, useEffect, useRef, useState } from 'react';
import { fetchMessages, type ChatMessage } from '@/api/messaging';
import { onChatUpdate } from '@/lib/messagingStore';

interface Conversation {
  messages: ChatMessage[];
  /** Pass to the API for older messages; null when there are none. */
  before: number | null;
}

/** Later lists win, except for reactions that are known to be newer. */
function join(...lists: ChatMessage[][]) {
  const found = new Map<number, ChatMessage>();
  for (const message of lists.flat()) {
    const held = found.get(message.id);
    found.set(message.id, held && !message.deleted && held.reactionsVersion > message.reactionsVersion
      ? { ...message, reactions: held.reactions, reactionsVersion: held.reactionsVersion } : message);
  }
  return [...found.values()].sort((a, b) => a.id - b.id);
}

/** Blank a deleted message, and any reply's copy of it. */
const without = (messages: ChatMessage[], id: number) => messages.map(message => {
  if (message.id === id) return { ...message, body: '', deleted: true, images: [], voice: null, file: null, replyTo: null, reactions: [] };
  return message.replyTo?.id === id ? { ...message, replyTo: { ...message.replyTo, body: '', deleted: true, imageCount: 0, voice: null, file: null } } : message;
});

/** Add the newest page to what is held, dropping held messages from before a gap. */
export function withNewestPage(held: Conversation, page: Conversation): Conversation {
  const first = page.messages[0]?.id ?? 0;
  const last = page.messages[page.messages.length - 1]?.id ?? 0;
  const touching = held.messages.some(message => message.id >= first && message.id <= last);
  if (!touching) return { messages: join(page.messages, held.messages.filter(message => message.id > last)), before: page.before };
  return { messages: join(held.messages, page.messages), before: held.messages[0].id < first ? held.before : page.before };
}

/** One conversation's messages. `threadId` is undefined until the first message is sent. */
export function useConversation(threadId: string | undefined) {
  const [conversation, setConversation] = useState<Conversation>({ messages: [], before: null });
  const [loading, setLoading] = useState(Boolean(threadId));
  const [error, setError] = useState<string | null>(null);
  const [loadingOlder, setLoadingOlder] = useState(false);
  const [olderError, setOlderError] = useState<string | null>(null);
  const held = useRef(conversation);
  const busy = useRef(false);
  const again = useRef(false);
  const mounted = useRef(true);
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);

  const save = (next: Conversation) => { held.current = next; setConversation(next); };

  const load = useCallback(async () => {
    if (!threadId) return;
    if (busy.current) { again.current = true; return; }
    busy.current = true;
    setLoading(true);
    try {
      for (let attempt = 0; attempt < 3; attempt += 1) {
        again.current = false;
        const page = await fetchMessages(threadId);
        if (!mounted.current) return;
        save(withNewestPage(held.current, page));
        setError(null);
        if (!again.current) break;
      }
    } catch (reason) {
      if (mounted.current) setError(reason instanceof Error ? reason.message : 'Please try again.');
    } finally {
      busy.current = false;
      if (mounted.current) setLoading(false);
    }
  }, [threadId]);

  useEffect(() => { void load(); }, [load]);

  useEffect(() => onChatUpdate(({ threadId: changed, message, previousId, deletedId, reacted }) => {
    if (deletedId) {
      if (changed !== threadId) return;
      save({ ...held.current, messages: without(held.current.messages, deletedId) });
      if (busy.current) again.current = true;
      return;
    }
    if (reacted) {
      if (changed !== threadId) return;
      const { messageId, reactions, reactionsVersion } = reacted;
      if (held.current.messages.some(item => item.id === messageId && !item.deleted && item.reactionsVersion < reactionsVersion)) {
        save({ ...held.current, messages: held.current.messages.map(item => (item.id === messageId ? { ...item, reactions, reactionsVersion } : item)) });
      }
      if (busy.current) again.current = true;
      return;
    }
    if (!message) { void load(); return; }
    if (changed !== threadId) return;
    const { messages, before } = held.current;
    save({ messages: join(messages, [message]), before });
    if (busy.current) { again.current = true; return; }
    // The one before this has not arrived: something was missed.
    if (previousId && messages.length && previousId > messages[0].id && !messages.some(item => item.id === previousId)) void load();
  }), [load, threadId]);

  const loadOlder = async () => {
    const { before } = held.current;
    if (!threadId || !before || loadingOlder) return;
    setLoadingOlder(true);
    setOlderError(null);
    try {
      const page = await fetchMessages(threadId, before);
      // Skip if a reload replaced the list meanwhile.
      if (mounted.current && held.current.before === before) save({ messages: join(page.messages, held.current.messages), before: page.before });
    } catch (reason) {
      if (mounted.current) setOlderError(reason instanceof Error ? reason.message : 'Please try again.');
    } finally {
      if (mounted.current) setLoadingOlder(false);
    }
  };

  /** Load back to one message, leaving no gap. False when it could not be reached. */
  const loadThrough = async (id: number): Promise<boolean> => {
    setLoadingOlder(true);
    setOlderError(null);
    try {
      for (;;) {
        const { messages, before } = held.current;
        if (messages.some(message => message.id === id)) return true;
        if (!threadId || !before || before <= id) return false;
        const page = await fetchMessages(threadId, before, id);
        if (!mounted.current) return false;
        // A reload may have replaced the list meanwhile: then look again from where it is now.
        if (held.current.before === before) save({ messages: join(page.messages, held.current.messages), before: page.before });
      }
    } catch (reason) {
      if (mounted.current) setOlderError(reason instanceof Error ? reason.message : 'Please try again.');
      return false;
    } finally {
      if (mounted.current) setLoadingOlder(false);
    }
  };

  return { ...conversation, loadThrough, loading, error, reload: load, loadOlder, loadingOlder, olderError };
}
