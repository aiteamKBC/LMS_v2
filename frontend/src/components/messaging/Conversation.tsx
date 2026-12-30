import { Fragment, useEffect, useLayoutEffect, useRef, useState, type ClipboardEvent, type FormEvent, type KeyboardEvent } from 'react';
import { ArrowDown, ArrowLeft, Ban, Bell, BellOff, Check, CheckCheck, ChevronDown, Clock, Flag, ImagePlus, Info, Mic, MoreVertical, Reply, Send, Settings, Trash2, X } from 'lucide-react';
import { imageUrl, voiceUrl, type ChatMessage, type ChatThread, type QuotedMessage } from '@/api/messaging';
import { EmptyState } from '@/components/ui/EmptyState';
import { useToast } from '@/hooks/useToast';
import { setViewing } from '@/lib/chatAlerts';
import { discardMessage, drafts, markRead, sendMessage, setBlocked, setMuted, type ChatTarget, type OutgoingMessage } from '@/lib/messagingStore';
import { Avatar } from './Avatar';
import { BlockLearner } from './BlockLearner';
import { ChatMenu, type ChatAction } from './ChatMenu';
import styles from './Chat.module.css';
import { clock, dayOf, timeOf } from './dates';
import { DeleteMessage } from './DeleteMessage';
import { EmojiButton } from './EmojiButton';
import { GroupMembers } from './GroupMembers';
import { LocalPicture, Pictures } from './Pictures';
import { DELETED, previewText } from './preview';
import { Quote } from './Quote';
import { ReportMessage } from './ReportMessage';
import { toneOf } from './tones';
import { useConversation } from './useConversation';
import { canRecord, MAX_VOICE_SECONDS, useRecorder } from './useRecorder';
import { VoiceMessage } from './VoiceMessage';

const MAX_BODY = 4000;
const IMAGE_TYPES = ['image/jpeg', 'image/png', 'image/webp'];
const MAX_IMAGES = 5;
const MAX_IMAGE_MB = 10;
const NEAR_END = 80;
const link = 'rounded font-semibold text-primary-700 underline underline-offset-2 hover:text-primary-900 disabled:opacity-60';

/** The server decides; this only hides a button that would be refused. */
const DELETE_MS = 60 * 60_000;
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
export function Conversation({ target, name, detail, thread, outgoing, onBack, onSettings, canOpen, onOpen }: {
  target: ChatTarget;
  name: string;
  detail: string;
  thread: ChatThread | undefined;
  outgoing: OutgoingMessage[];
  onBack: () => void;
  onSettings: () => void;
  /** Whether this person can start a private conversation with that target. */
  canOpen: (key: string) => boolean;
  onOpen: (key: string) => void;
}) {
  const { messages, before, loading, error, reload, loadOlder, loadingOlder, olderError } = useConversation(thread?.id);
  const [draft, setDraft] = useState(() => drafts.get(target.key)?.body ?? '');
  const [replyTo, setReplyTo] = useState(() => drafts.get(target.key)?.replyTo ?? null);
  const [images, setImages] = useState(() => drafts.get(target.key)?.images ?? []);
  const [found, setFound] = useState<number | null>(null);
  const [reporting, setReporting] = useState<number | null>(null);
  const [deleting, setDeleting] = useState<number | null>(null);
  const [showMembers, setShowMembers] = useState(false);
  const [atEnd, setAtEnd] = useState(true);
  const visible = useVisible();
  const toast = useToast();
  const recorder = useRecorder(message => toast.error('Voice message not recorded', message));
  const picker = useRef<HTMLInputElement>(null);
  const list = useRef<HTMLDivElement>(null);
  const content = useRef<HTMLOListElement>(null);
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

  // Pictures, or a taller message box, can push the end out of view without a new message.
  const following = useRef(atEnd);
  following.current = atEnd;
  useEffect(() => {
    const box = list.current;
    if (!box || typeof ResizeObserver === 'undefined') return;
    const watch = new ResizeObserver(() => { if (following.current) toEnd(); });
    watch.observe(box);
    if (content.current) watch.observe(content.current);
    return () => watch.disconnect();
  }, []);

  const unread = thread?.unread ?? 0;
  const threadId = thread?.id;
  const newestId = newest?.id;
  useEffect(() => {
    if (threadId && newestId && unread && atEnd && visible) markRead(threadId, newestId);
  }, [threadId, newestId, unread, atEnd, visible]);

  useEffect(() => (threadId ? setViewing(threadId) : undefined), [threadId]);
  const muted = Boolean(thread?.muted);
  const canSend = thread?.canSend !== false;
  const blocked = Boolean(thread?.blockedByMe);
  const [asking, setAsking] = useState(false);
  const [busy, setBusy] = useState(false);
  const change = async (action: Promise<void>, problem: string) => {
    setBusy(true);
    try {
      await action;
    } catch (failure) {
      toast.error(problem, failure instanceof Error ? failure.message : 'Please try again.');
    } finally {
      setBusy(false);
    }
  };
  const unblock = () => void change(setBlocked(target, false), 'Not unblocked');

  const actions: ChatAction[] = [
    ...(target.groupId ? [{ label: showMembers ? 'Hide members' : 'Group members', icon: Info, onChoose: () => setShowMembers(!showMembers) }] : []),
    { label: muted ? 'Unmute' : 'Mute', icon: muted ? Bell : BellOff, disabled: busy, onChoose: () => void change(setMuted(target, !muted), muted ? 'Still muted' : 'Not muted') },
    { label: 'Chat settings', icon: Settings, onChoose: onSettings },
    ...(target.kind === 'peer' ? [{ label: blocked ? 'Unblock' : 'Block', icon: Ban, danger: !blocked, disabled: busy, onChoose: blocked ? unblock : () => setAsking(true) }] : []),
    { label: 'Close chat', icon: X, onChoose: onBack },
  ];
  const actionsFor = (message: ChatMessage): ChatAction[] => [
    ...(canSend && !message.deleted ? [{ label: 'Reply', icon: Reply, onChoose: () => reply(message) }] : []),
    ...(message.isMine && !message.deleted && Date.now() - Date.parse(message.createdAt) < DELETE_MS
      ? [{ label: 'Delete', icon: Trash2, danger: true, onChoose: () => setDeleting(message.id) }] : []),
    ...(message.isMine ? [] : [{ label: 'Report', icon: Flag, danger: true, onChoose: () => setReporting(message.id) }]),
  ];

  const write = (body: string, answering: QuotedMessage | null = replyTo, pictures: File[] = images) => {
    setDraft(body);
    setReplyTo(answering);
    setImages(pictures);
    if (body || answering || pictures.length) drafts.set(target.key, { body, replyTo: answering, images: pictures }); else drafts.delete(target.key);
  };

  const attach = (files: File[]) => {
    const usable = files.filter(file => IMAGE_TYPES.includes(file.type) && file.size > 0 && file.size <= MAX_IMAGE_MB * 1024 ** 2);
    const next = [...images, ...usable].slice(0, MAX_IMAGES);
    if (usable.length < files.length) toast.error('Some pictures were not added', `Choose JPG, PNG or WebP pictures up to ${MAX_IMAGE_MB} MB each.`);
    else if (images.length + usable.length > MAX_IMAGES) toast.error('Some pictures were not added', `You can send ${MAX_IMAGES} pictures in one message.`);
    write(draft, replyTo, next);
    box.current?.focus();
  };

  const onPaste = (event: ClipboardEvent) => {
    const files = [...event.clipboardData.files].filter(file => file.type.startsWith('image/'));
    // Copying from Word or Excel carries a picture of the text as well: then the text is what is wanted.
    if (!files.length || event.clipboardData.getData('text/plain')) return;
    event.preventDefault();
    attach(files);
  };

  const reply = ({ id, body, deleted, images: pictures, voice, sender, isMine }: ChatMessage) => {
    write(draft, { id, body, deleted, imageCount: pictures.length, voice, sender, isMine });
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
    if (!body && !images.length) return;
    setAtEnd(true);
    toEnd();
    write('', null, []);
    void sendMessage(target, { body, replyTo, images });
  };

  const sendVoice = async () => {
    const voice = await recorder.finish();
    if (!voice) return;
    setAtEnd(true);
    toEnd();
    write(draft, null);
    void sendMessage(target, { body: '', replyTo, voice });
  };

  const onKeyDown = (event: KeyboardEvent) => {
    if (event.key === 'Escape' && replyTo) { write(draft, null); return; }
    if (event.key !== 'Enter' || event.shiftKey || event.nativeEvent.isComposing) return;
    event.preventDefault();
    submit();
  };

  const held = new Set(messages.map(message => message.id));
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
        {muted && <span title="Muted" className="text-foreground-500"><BellOff size={16} aria-hidden="true" /><span className="sr-only">Muted</span></span>}
        <ChatMenu label={`Options for ${name}`} trigger={<MoreVertical size={19} aria-hidden="true" />} actions={actions}
          triggerClassName={`${styles.round} text-foreground-600 hover:bg-primary-50`} />
        {asking && !blocked && <BlockLearner target={target} name={name} onClose={() => setAsking(false)} />}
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

          <ol ref={content}>
            {messages.map((message, index) => {
              const above = messages[index - 1];
              const heading = dayOf(message.createdAt);
              const first = !follows(above, message);
              const other = Boolean(target.groupId) && !message.isMine;
              const options = actionsFor(message);
              const read = message.isMine && message.id <= (thread?.seenThrough ?? 0);
              return <Fragment key={message.id}>
                {(!above || dayOf(above.createdAt) !== heading) && <li className="flex justify-center py-3"><span className={`${styles.day} text-foreground-600`}>{heading}</span></li>}
                <li data-message={message.id} className={`flex flex-col ${message.isMine ? 'items-end' : 'items-start'} ${first ? 'mt-3' : 'mt-0.5'}`}>
                  <div className={`${styles.line} flex max-w-[90%] items-start gap-2 md:max-w-[75%] ${message.isMine ? 'flex-row-reverse' : ''}`}>
                    {other && (first ? <Avatar name={message.sender} small /> : <span className="w-[1.9rem] shrink-0" />)}
                    <div className={`${styles.bubble} ${message.isMine ? styles.mine : 'text-foreground-900'} ${first ? styles.first : ''} ${message.images.length ? styles.framed : ''} ${found === message.id ? styles.found : ''}`}>
                      {other && first
                        ? <p dir="auto" className={`${styles.name} ${toneOf(message.sender)} w-full truncate`}>{message.sender}{message.senderRole === 'coach' && ' · Coach'}</p>
                        : <span className="sr-only">{message.isMine ? 'You' : message.sender}</span>}
                      {message.replyTo && <Quote message={message.replyTo} onOpen={held.has(message.replyTo.id) ? () => goTo(message.replyTo!.id) : undefined} />}
                      {message.images.length > 0 && <Pictures images={message.images} sender={message.isMine ? 'you' : message.sender} urlOf={imageUrl} />}
                      {message.voice && <VoiceMessage url={voiceUrl(message.id)} seconds={message.voice.seconds} sender={message.isMine ? 'you' : message.sender} />}
                      {message.deleted
                        ? <p className="flex min-w-0 items-center gap-1.5 italic opacity-80"><Ban size={14} aria-hidden="true" />{DELETED}</p>
                        : message.body && <p dir="auto" className="min-w-0 whitespace-pre-wrap [overflow-wrap:anywhere]">{message.body}</p>}
                      <span className={styles.meta}><time dateTime={message.createdAt}>{timeOf(message.createdAt)}</time>
                        {message.isMine && !message.deleted && (read
                          ? <span title={target.groupId ? 'Read by everyone' : 'Read'}><CheckCheck size={14} aria-hidden="true" className={styles.read} /><span className="sr-only">Read</span></span>
                          : <span title="Sent"><Check size={13} aria-hidden="true" /><span className="sr-only">Sent</span></span>)}</span>
                    </div>
                    {options.length > 0 && <ChatMenu label={message.isMine ? 'Options for your message' : `Options for this message from ${message.sender}`} actions={options}
                      trigger={<ChevronDown size={17} aria-hidden="true" />} triggerClassName={`${styles.round} ${styles.tiny} ${styles.onHover} self-center text-foreground-500 hover:bg-primary-50 hover:text-primary-700`} />}
                  </div>
                  {deleting === message.id && !message.deleted && threadId && <DeleteMessage threadId={threadId} message={message} onClose={() => setDeleting(null)} />}
                  {reporting === message.id && <ReportMessage message={message} onClose={() => setReporting(null)} />}
                </li>
              </Fragment>;
            })}
            {waiting.map(item => <li key={item.clientId} className="mt-0.5 flex flex-col items-end">
              <div className={`${styles.bubble} ${styles.mine} max-w-[90%] md:max-w-[70%]`}>
                {item.replyTo && <Quote message={item.replyTo} />}
                {item.images.length > 0 && <div className="flex flex-wrap gap-1 py-1">{item.images.map((file, index) => <LocalPicture key={index} file={file} className={styles.chosen} />)}</div>}
                {item.voice && <p>{previewText({ ...item, deleted: false, imageCount: 0 })}</p>}
                {item.body && <p dir="auto" className="min-w-0 whitespace-pre-wrap [overflow-wrap:anywhere]">{item.body}</p>}
                {item.failed === null && <span className={styles.meta}><Clock size={12} aria-hidden="true" /><span className="sr-only">Sending…</span></span>}
              </div>
              {item.failed !== null && <p role="alert" className="mt-1 text-right text-xs text-red-700">Not sent. {item.failed}{' '}
                <button type="button" className={link} onClick={() => void sendMessage(target, item)}>Try again</button>{' '}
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
          <Quote message={messages.some(message => message.id === replyTo.id && message.deleted) ? { ...replyTo, deleted: true } : replyTo} />
          <button type="button" aria-label="Cancel reply" title="Cancel reply" onClick={() => { write(draft, null); box.current?.focus(); }}
            className={`${styles.round} ${styles.tiny} text-foreground-600 hover:bg-primary-50`}><X size={16} aria-hidden="true" /></button>
        </div>}
        {images.length > 0 && canSend && <ul aria-label="Pictures to send" className="mb-1.5 flex flex-wrap gap-2">
          {images.map((file, index) => <li key={index} className="relative">
            <LocalPicture file={file} className={styles.chosen} />
            <button type="button" aria-label={`Remove picture ${index + 1}`} title="Remove" onClick={() => write(draft, replyTo, images.filter((_, other) => other !== index))}
              className={`${styles.round} ${styles.remove} absolute -right-1.5 -top-1.5 bg-black/70 text-white hover:bg-black`}><X size={13} aria-hidden="true" /></button>
          </li>)}
        </ul>}
        {recorder.state !== 'idle' && canSend ? <div role="group" aria-label="Voice recording" className="flex items-center gap-2">
          <button type="button" onClick={recorder.cancel} aria-label="Discard recording" title="Discard" className={`${styles.round} text-red-700 hover:bg-primary-50`}><Trash2 size={20} aria-hidden="true" /></button>
          {recorder.state === 'recording' && <span aria-hidden="true" className={styles.recording} />}
          <span className="text-sm tabular-nums text-foreground-900">{clock(recorder.seconds)}</span>
          <span role="status" className="min-w-0 flex-1 truncate text-sm text-foreground-600">{recorder.state === 'starting' ? 'Allow the microphone to start…'
            : recorder.state === 'full' ? 'Recording stopped. Send it or discard it.' : `Recording… up to ${MAX_VOICE_SECONDS / 60} minutes`}</span>
          <button type="button" disabled={recorder.state === 'starting'} onClick={() => void sendVoice()} aria-label="Send voice message" title="Send"
            className={`${styles.round} bg-primary-700 text-white hover:bg-primary-800 disabled:opacity-60`}><Send size={18} aria-hidden="true" /></button>
        </div> : <div className="flex items-end gap-1">
          <EmojiButton disabled={!canSend} onPick={addEmoji} />
          <input ref={picker} type="file" multiple hidden accept={IMAGE_TYPES.join(',')} aria-label="Choose pictures"
            onChange={event => { attach([...(event.target.files ?? [])]); event.target.value = ''; }} />
          <button type="button" disabled={!canSend || images.length >= MAX_IMAGES} aria-label="Add pictures" title="Add pictures" onClick={() => picker.current?.click()}
            className={`${styles.round} text-foreground-600 hover:bg-primary-50 disabled:opacity-60`}><ImagePlus size={21} aria-hidden="true" /></button>
          <textarea ref={box} dir="auto" rows={1} maxLength={MAX_BODY} value={draft} onChange={event => write(event.target.value)} onKeyDown={onKeyDown} onPaste={onPaste}
            disabled={!canSend} aria-label={`Message to ${name}`} placeholder="Write a message"
            className={`${styles.box} min-w-0 flex-1 border border-[var(--kbc-border)] bg-[var(--kbc-surface)] text-foreground-900`} />
          {!draft.trim() && !images.length && canRecord() ? <button type="button" disabled={!canSend} onClick={() => void recorder.start()} aria-label="Record a voice message" title="Record a voice message"
            className={`${styles.round} bg-primary-700 text-white hover:bg-primary-800 disabled:opacity-60`}><Mic size={19} aria-hidden="true" /></button> : <button type="submit" disabled={(!draft.trim() && !images.length) || !canSend} aria-label="Send" title="Send"
            className={`${styles.round} bg-primary-700 text-white hover:bg-primary-800 disabled:cursor-not-allowed disabled:opacity-60`}>
            <Send size={18} aria-hidden="true" /></button>}
        </div>}
        {(!canSend || draft.length > MAX_BODY - 200) && <p role="status" className="mt-1 px-2 text-xs text-foreground-600">{!canSend
          ? (blocked ? <>You blocked {name}. <button type="button" disabled={busy} onClick={unblock} className={link}>Unblock</button> to send messages.</> : 'Messages cannot be sent in this conversation.')
          : `${MAX_BODY - draft.length} characters left`}</p>}
      </form>
    </section>
  );
}
