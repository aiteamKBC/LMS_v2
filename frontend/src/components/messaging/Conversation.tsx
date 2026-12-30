import { Fragment, useEffect, useLayoutEffect, useRef, useState, type FormEvent, type KeyboardEvent } from 'react';
import { ArrowDown, ArrowLeft, Check, CheckCheck, ChevronDown, Clock, Flag, Reply, Send, X } from 'lucide-react';
import type { ChatMessage, ChatThread, QuotedMessage } from '@/api/messaging';
import { EmptyState } from '@/components/ui/EmptyState';
import { discardMessage, drafts, markRead, sendMessage, type ChatTarget, type OutgoingMessage } from '@/lib/messagingStore';
import { Avatar } from './Avatar';
import { BlockLearner } from './BlockLearner';
import styles from './Chat.module.css';
import { dayOf, timeOf } from './dates';
import { EmojiButton } from './EmojiButton';
import { GroupMembers } from './GroupMembers';
import { Quote } from './Quote';
import { ReportMessage } from './ReportMessage';
import { toneOf } from './tones';
import { useConversation } from './useConversation';

const MAX_BODY = 4000;
const NEAR_END = 80;
const link = 'rounded font-semibold text-primary-700 underline underline-offset-2 hover:text-primary-900 disabled:opacity-60';

const RUN_MS = 5 * 60_000;
/** Whether this message carries on from the one above: same person, same day, minutes apart. */
const follows = (above: ChatMessage | undefined, message: ChatMessage) => Boolean(above
  && above.isMine === message.isMine && above.sender === message.sender && above.senderRole === message.senderRole
  && dayOf(above.createdAt) === dayOf(message.createdAt)
  && Date.parse(message.createdAt) - Date.parse(above.createdAt) < RUN_MS);

function useVisible() {
  const [visible, setVisible] = useState(!document.hidden);
  useEffect(() => {
    const change = () => setVisible(!document.hidden);
    document.addEventListener('visibilitychange', change);
    return () => document.removeEventListener('visibilitychange', change);
  }, []);
  return visible;
}

/** Mount one per target (`key={target.key}`). */
export function Conversation({ target, name, detail, thread, outgoing, onBack, canOpen, onOpen }: {
  target: ChatTarget;
  name: string;
  detail: string;
  thread: ChatThread | undefined;
  outgoing: OutgoingMessage[];
  onBack: () => void;
  /** Whether this person can start a private conversation with that target. */
  canOpen: (key: string) => boolean;
  onOpen: (key: string) => void;
}) {
  const { messages, before, loading, error, reload, loadOlder, loadingOlder, olderError } = useConversation(thread?.id);
  const [draft, setDraft] = useState(() => drafts.get(target.key)?.body ?? '');
  const [replyTo, setReplyTo] = useState(() => drafts.get(target.key)?.replyTo ?? null);
  const [found, setFound] = useState<number | null>(null);
  const [reporting, setReporting] = useState<number | null>(null);
  const [showMembers, setShowMembers] = useState(false);
  const [atEnd, setAtEnd] = useState(true);
  const visible = useVisible();
  const list = useRef<HTMLDivElement>(null);
  const box = useRef<HTMLTextAreaElement>(null);
  const shown = useRef({ first: 0, height: 0 });

  // A saved message can arrive live before its own request has finished.
  const saved = new Set(messages.map(message => message.clientId));
  const waiting = outgoing.filter(item => !saved.has(item.clientId));
  const newest = messages[messages.length - 1];
  const first = messages[0]?.id ?? 0;

  const toEnd = () => { if (list.current) list.current.scrollTop = list.current.scrollHeight; };

  useLayoutEffect(() => {
    const box = list.current;
    if (!box) return;
    // Older messages were added above: keep the same ones in view.
    if (shown.current.first && first < shown.current.first) box.scrollTop += box.scrollHeight - shown.current.height;
    else if (atEnd) toEnd();
    shown.current = { first, height: box.scrollHeight };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- only when the messages change, not on scrolling
  }, [first, newest?.id, waiting.length]);

  const unread = thread?.unread ?? 0;
  const threadId = thread?.id;
  const newestId = newest?.id;
  useEffect(() => {
    if (threadId && newestId && unread && atEnd && visible) markRead(threadId, newestId);
  }, [threadId, newestId, unread, atEnd, visible]);

  const write = (body: string, answering: QuotedMessage | null = replyTo) => {
    setDraft(body);
    setReplyTo(answering);
    if (body || answering) drafts.set(target.key, { body, replyTo: answering }); else drafts.delete(target.key);
  };

  const reply = ({ id, body, sender, isMine }: ChatMessage) => {
    write(draft, { id, body, sender, isMine });
    box.current?.focus();
  };

  const goTo = (id: number) => {
    list.current?.querySelector(`[data-message="${id}"]`)?.scrollIntoView({ block: 'center' });
    setFound(id);
  };
  useEffect(() => {
    if (!found) return;
    const timer = window.setTimeout(() => setFound(null), 1500);
    return () => window.clearTimeout(timer);
  }, [found]);

  // As tall as the text, up to the limit in the stylesheet.
  useLayoutEffect(() => {
    if (!box.current) return;
    box.current.style.height = '';
    if (draft) box.current.style.height = `${box.current.scrollHeight + 2}px`;
  }, [draft]);

  const addEmoji = (emoji: string) => {
    const start = box.current?.selectionStart ?? draft.length;
    const end = box.current?.selectionEnd ?? start;
    const next = draft.slice(0, start) + emoji + draft.slice(end);
    if (next.length > MAX_BODY) return;
    write(next);
    window.setTimeout(() => { box.current?.focus(); box.current?.setSelectionRange(start + emoji.length, start + emoji.length); }, 0);
  };

  const submit = (event?: FormEvent) => {
    event?.preventDefault();
    const body = draft.trim();
    if (!body) return;
    setAtEnd(true);
    toEnd();
    write('', null);
    void sendMessage(target, body, replyTo);
  };

  const onKeyDown = (event: KeyboardEvent) => {
    if (event.key === 'Escape' && replyTo) { write(draft, null); return; }
    if (event.key !== 'Enter' || event.shiftKey || event.nativeEvent.isComposing) return;
    event.preventDefault();
    submit();
  };

  const held = new Set(messages.map(message => message.id));
  const canSend = thread?.canSend !== false;
  const blank = !messages.length && !waiting.length;

  return (
    <section aria-label={`Conversation with ${name}`} className="flex min-h-0 min-w-0 flex-1 flex-col">
      <header className="flex flex-wrap items-center gap-3 border-b border-[var(--kbc-border)] px-4 py-2">
        <div className="lg:hidden"><button type="button" onClick={onBack} aria-label="Back to conversations" className="flex h-9 w-9 items-center justify-center rounded-full text-primary-700 hover:bg-primary-50"><ArrowLeft size={18} aria-hidden="true" /></button></div>
        <Avatar name={name} group={Boolean(target.groupId)} />
        <div className="min-w-0 flex-1">
          <h2 dir="auto" className="truncate text-sm font-semibold text-foreground-900">{name}</h2>
          {target.groupId
            ? <button type="button" aria-expanded={showMembers} onClick={() => setShowMembers(!showMembers)} className="inline-flex !min-h-6 items-center gap-1 rounded !text-xs font-medium text-primary-700 hover:underline">
              {detail}<ChevronDown size={14} aria-hidden="true" className={showMembers ? 'rotate-180' : ''} /></button>
            : <p className="text-xs text-foreground-500">{detail}</p>}
        </div>
        {target.kind === 'peer' && <BlockLearner target={target} name={name} blocked={Boolean(thread?.blockedByMe)} />}
      </header>
      {showMembers && target.groupId && <GroupMembers groupId={target.groupId} canOpen={canOpen} onOpen={onOpen} />}

      <div className="relative flex min-h-0 flex-1 flex-col">
        <div ref={list} role="log" aria-label="Messages" tabIndex={0} className={`${styles.paper} min-h-0 flex-1 overflow-y-auto px-3 py-3 md:px-6`}
          onScroll={({ currentTarget: box }) => setAtEnd(box.scrollHeight - box.scrollTop - box.clientHeight < NEAR_END)}>
          {blank && loading && <p role="status" className="py-10 text-center text-sm text-foreground-500">Loading messages…</p>}
          {blank && !loading && !error && <EmptyState size="sm" icon="ri-chat-3-line" title="No messages yet" description={`Write the first message to ${name}.`} />}
          {error && <div role="alert" className="mb-3 text-center text-sm text-foreground-700">
            Messages could not be loaded. {error} <button type="button" disabled={loading} onClick={() => void reload()} className={link}>Try again</button>
          </div>}
          {before && <div className="mb-3 text-center text-xs text-foreground-500">
            {olderError && <p role="alert">Older messages could not be loaded. {olderError}</p>}
            <button type="button" disabled={loadingOlder} onClick={() => void loadOlder()} className={link}>{loadingOlder ? 'Loading…' : 'Load older messages'}</button>
          </div>}

          <ol>
            {messages.map((message, index) => {
              const above = messages[index - 1];
              const heading = dayOf(message.createdAt);
              const first = !follows(above, message);
              const other = Boolean(target.groupId) && !message.isMine;
              const read = message.isMine && message.id <= (thread?.seenThrough ?? 0);
              return <Fragment key={message.id}>
                {(!above || dayOf(above.createdAt) !== heading) && <li className="flex justify-center py-3"><span className={`${styles.day} text-foreground-600`}>{heading}</span></li>}
                <li data-message={message.id} className={`flex flex-col ${message.isMine ? 'items-end' : 'items-start'} ${first ? 'mt-3' : 'mt-0.5'}`}>
                  <div className={`${styles.line} flex max-w-[90%] items-start gap-2 md:max-w-[75%] ${message.isMine ? 'flex-row-reverse' : ''}`}>
                    {other && (first ? <Avatar name={message.sender} small /> : <span className="w-[1.9rem] shrink-0" />)}
                    <div className={`${styles.bubble} ${message.isMine ? styles.mine : 'text-foreground-900'} ${first ? styles.first : ''} ${found === message.id ? styles.found : ''}`}>
                      {other && first
                        ? <p dir="auto" className={`${styles.name} ${toneOf(message.sender)} w-full truncate`}>{message.sender}{message.senderRole === 'coach' && ' · Coach'}</p>
                        : <span className="sr-only">{message.isMine ? 'You' : message.sender}</span>}
                      {message.replyTo && <Quote message={message.replyTo} onOpen={held.has(message.replyTo.id) ? () => goTo(message.replyTo!.id) : undefined} />}
                      <p dir="auto" className="min-w-0 whitespace-pre-wrap [overflow-wrap:anywhere]">{message.body}</p>
                      <span className={styles.meta}><time dateTime={message.createdAt}>{timeOf(message.createdAt)}</time>
                        {message.isMine && (read
                          ? <span title={target.groupId ? 'Read by everyone' : 'Read'}><CheckCheck size={14} aria-hidden="true" className={styles.read} /><span className="sr-only">Read</span></span>
                          : <span title="Sent"><Check size={13} aria-hidden="true" /><span className="sr-only">Sent</span></span>)}</span>
                    </div>
                    <div className="flex shrink-0 self-center">
                    {canSend && <button type="button" onClick={() => reply(message)} title="Reply"
                      aria-label={`Reply to ${message.isMine ? 'your message' : message.sender}`}
                      className={`${styles.round} ${styles.tiny} ${styles.onHover} text-foreground-500 hover:bg-primary-50 hover:text-primary-700`}><Reply size={15} aria-hidden="true" /></button>}
                    {!message.isMine && <button type="button" onClick={() => setReporting(reporting === message.id ? null : message.id)} aria-expanded={reporting === message.id}
                      aria-label={`Report this message from ${message.sender}`} title="Report"
                      className={`${styles.round} ${styles.tiny} ${styles.onHover} text-foreground-500 hover:bg-primary-50 hover:text-primary-700`}><Flag size={14} aria-hidden="true" /></button>}
                    </div>
                  </div>
                  {reporting === message.id && <ReportMessage message={message} onClose={() => setReporting(null)} />}
                </li>
              </Fragment>;
            })}
            {waiting.map(item => <li key={item.clientId} className="mt-0.5 flex flex-col items-end">
              <div className={`${styles.bubble} ${styles.mine} max-w-[90%] md:max-w-[70%]`}>
                {item.replyTo && <Quote message={item.replyTo} />}
                <p dir="auto" className="min-w-0 whitespace-pre-wrap [overflow-wrap:anywhere]">{item.body}</p>
                {item.failed === null && <span className={styles.meta}><Clock size={12} aria-hidden="true" /><span className="sr-only">Sending…</span></span>}
              </div>
              {item.failed !== null && <p role="alert" className="mt-1 text-right text-xs text-red-700">Not sent. {item.failed}{' '}
                <button type="button" className={link} onClick={() => void sendMessage(target, item.body, item.replyTo, item.clientId)}>Try again</button>{' '}
                <button type="button" className={link} onClick={() => discardMessage(target.key, item.clientId)}>Remove</button></p>}
            </li>)}
          </ol>
        </div>
        {!atEnd && unread > 0 && <button type="button" onClick={toEnd}
          className="absolute bottom-3 left-1/2 inline-flex min-h-9 -translate-x-1/2 items-center gap-1.5 rounded-full bg-[#4f2d7f] px-4 text-xs font-semibold text-white shadow-md">
          <ArrowDown size={14} aria-hidden="true" />New messages</button>}
      </div>

      <form onSubmit={submit} className="border-t border-[var(--kbc-border)] px-3 py-2">
        {replyTo && canSend && <div role="group" aria-label="Replying to" className="mb-1.5 flex items-center gap-2">
          <Quote message={replyTo} />
          <button type="button" aria-label="Cancel reply" title="Cancel reply" onClick={() => { write(draft, null); box.current?.focus(); }}
            className={`${styles.round} ${styles.tiny} text-foreground-600 hover:bg-primary-50`}><X size={16} aria-hidden="true" /></button>
        </div>}
        <div className="flex items-end gap-1.5">
          <EmojiButton disabled={!canSend} onPick={addEmoji} />
          <textarea ref={box} dir="auto" rows={1} maxLength={MAX_BODY} value={draft} onChange={event => write(event.target.value)} onKeyDown={onKeyDown}
            disabled={!canSend} aria-label={`Message to ${name}`} placeholder="Write a message"
            className={`${styles.box} min-w-0 flex-1 border border-[var(--kbc-border)] bg-[var(--kbc-surface)] text-foreground-900`} />
          <button type="submit" disabled={!draft.trim() || !canSend} aria-label="Send" title="Send"
            className={`${styles.round} bg-primary-700 text-white hover:bg-primary-800 disabled:cursor-not-allowed disabled:opacity-60`}>
            <Send size={18} aria-hidden="true" /></button>
        </div>
        {(!canSend || draft.length > MAX_BODY - 200) && <p role="status" className="mt-1 px-2 text-xs text-foreground-600">{!canSend
          ? (thread?.blockedByMe ? `You blocked ${name}. Unblock to send messages.` : 'Messages cannot be sent in this conversation.')
          : `${MAX_BODY - draft.length} characters left`}</p>}
      </form>
    </section>
  );
}
