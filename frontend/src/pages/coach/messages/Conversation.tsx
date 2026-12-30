import { Fragment, useEffect, useLayoutEffect, useRef, useState, type FormEvent, type KeyboardEvent } from 'react';
import { ArrowDown, ArrowLeft, Flag, Send } from 'lucide-react';
import type { ChatThread } from '@/api/messaging';
import { EmptyState } from '@/components/ui/EmptyState';
import { formatSystemTimestamp } from '@/lib/format';
import { discardMessage, drafts, markRead, sendMessage, type ChatTarget, type OutgoingMessage } from '@/lib/messagingStore';
import { ReportMessage } from './ReportMessage';
import { useConversation } from './useConversation';

const MAX_BODY = 4000;
const NEAR_END = 80;
const link = 'rounded font-semibold text-primary-700 underline underline-offset-2 hover:text-primary-900 disabled:opacity-60';

const day = (value: string) => formatSystemTimestamp(value, { weekday: 'short', day: 'numeric', month: 'long', year: 'numeric' });
const time = (value: string) => formatSystemTimestamp(value, { hour: '2-digit', minute: '2-digit' });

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
export function Conversation({ target, name, detail, thread, outgoing, onBack }: {
  target: ChatTarget;
  name: string;
  detail: string;
  thread: ChatThread | undefined;
  outgoing: OutgoingMessage[];
  onBack: () => void;
}) {
  const { messages, before, loading, error, reload, loadOlder, loadingOlder, olderError } = useConversation(thread?.id);
  const [draft, setDraft] = useState(() => drafts.get(target.key) ?? '');
  const [reporting, setReporting] = useState<number | null>(null);
  const [atEnd, setAtEnd] = useState(true);
  const visible = useVisible();
  const list = useRef<HTMLDivElement>(null);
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

  const write = (value: string) => {
    setDraft(value);
    if (value) drafts.set(target.key, value); else drafts.delete(target.key);
  };

  const submit = (event?: FormEvent) => {
    event?.preventDefault();
    const body = draft.trim();
    if (!body) return;
    setAtEnd(true);
    toEnd();
    write('');
    void sendMessage(target, body);
  };

  const onKeyDown = (event: KeyboardEvent) => {
    if (event.key !== 'Enter' || event.shiftKey || event.nativeEvent.isComposing) return;
    event.preventDefault();
    submit();
  };

  const blank = !messages.length && !waiting.length;

  return (
    <section aria-label={`Conversation with ${name}`} className="flex min-h-0 min-w-0 flex-1 flex-col">
      <header className="flex items-center gap-3 border-b border-[var(--kbc-border)] px-4 py-3">
        <div className="lg:hidden"><button type="button" onClick={onBack} aria-label="Back to conversations" className="flex h-9 w-9 items-center justify-center rounded-full text-primary-700 hover:bg-primary-50"><ArrowLeft size={18} aria-hidden="true" /></button></div>
        <div className="min-w-0">
          <h2 dir="auto" className="truncate text-sm font-semibold text-foreground-900">{name}</h2>
          <p className="text-xs text-foreground-500">{detail}</p>
        </div>
      </header>

      <div className="relative flex min-h-0 flex-1 flex-col">
        <div ref={list} role="log" aria-label="Messages" tabIndex={0} className="min-h-0 flex-1 overflow-y-auto px-4 py-4"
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

          <ol className="space-y-3">
            {messages.map((message, index) => {
              const heading = day(message.createdAt);
              return <Fragment key={message.id}>
                {(!index || day(messages[index - 1].createdAt) !== heading) && <li className="py-1 text-center text-xs font-medium text-foreground-500">{heading}</li>}
                <li className={`flex flex-col ${message.isMine ? 'items-end' : 'items-start'}`}>
                  <p className="mb-1 text-xs text-foreground-500">
                    {message.isMine ? 'You' : message.sender}{!message.isMine && message.senderRole === 'coach' && ' (coach)'} · <time dateTime={message.createdAt}>{time(message.createdAt)}</time>
                  </p>
                  <div className="group flex max-w-[85%] items-center gap-1 md:max-w-[70%]">
                    <p dir="auto" className={`min-w-0 whitespace-pre-wrap rounded-2xl px-4 py-2 text-sm [overflow-wrap:anywhere] ${message.isMine ? 'bg-[#4f2d7f] text-white' : 'bg-primary-50 text-foreground-900'}`}>{message.body}</p>
                    {!message.isMine && <button type="button" onClick={() => setReporting(reporting === message.id ? null : message.id)} aria-expanded={reporting === message.id}
                      aria-label={`Report this message from ${message.sender}`} title="Report"
                      className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full text-foreground-500 hover:bg-primary-50 hover:text-primary-700"><Flag size={14} aria-hidden="true" /></button>}
                  </div>
                  {reporting === message.id && <ReportMessage message={message} onClose={() => setReporting(null)} />}
                </li>
              </Fragment>;
            })}
            {waiting.map(item => <li key={item.clientId} className="flex flex-col items-end">
              <p dir="auto" className="max-w-[85%] whitespace-pre-wrap rounded-2xl border border-primary-300 bg-primary-50 px-4 py-2 text-sm text-foreground-900 [overflow-wrap:anywhere] md:max-w-[70%]">{item.body}</p>
              {item.failed === null
                ? <p className="mt-1 text-xs text-foreground-500">Sending…</p>
                : <p role="alert" className="mt-1 text-right text-xs text-red-700">Not sent. {item.failed}{' '}
                  <button type="button" className={link} onClick={() => void sendMessage(target, item.body, item.clientId)}>Try again</button>{' '}
                  <button type="button" className={link} onClick={() => discardMessage(target.key, item.clientId)}>Remove</button></p>}
            </li>)}
          </ol>
        </div>
        {!atEnd && unread > 0 && <button type="button" onClick={toEnd}
          className="absolute bottom-3 left-1/2 inline-flex min-h-9 -translate-x-1/2 items-center gap-1.5 rounded-full bg-[#4f2d7f] px-4 text-xs font-semibold text-white shadow-md">
          <ArrowDown size={14} aria-hidden="true" />New messages</button>}
      </div>

      <form onSubmit={submit} className="border-t border-[var(--kbc-border)] p-3">
        <div className="flex items-end gap-2">
          <textarea dir="auto" rows={2} maxLength={MAX_BODY} value={draft} onChange={event => write(event.target.value)} onKeyDown={onKeyDown}
            disabled={thread?.canSend === false} aria-label={`Message to ${name}`} placeholder="Write a message"
            className="max-h-40 min-h-11 min-w-0 flex-1 resize-y rounded-xl border border-[var(--kbc-border)] bg-[var(--kbc-surface)] px-3 py-2 text-sm text-foreground-900" />
          <button type="submit" disabled={!draft.trim() || thread?.canSend === false}
            className="inline-flex min-h-11 items-center gap-2 rounded-full bg-primary-700 px-5 text-sm font-semibold text-white hover:bg-primary-800 disabled:cursor-not-allowed disabled:opacity-60">
            <Send size={16} aria-hidden="true" />Send</button>
        </div>
        <p className="mt-1 text-xs text-foreground-500">{draft.length > MAX_BODY - 200
          ? `${MAX_BODY - draft.length} characters left`
          : 'Enter to send, Shift + Enter for a new line'}</p>
      </form>
    </section>
  );
}
