import { memo, useState } from 'react';
import { Ban, Check, CheckCheck, ChevronDown, Flag, Reply, Trash2 } from 'lucide-react';
import { useToast } from '@/hooks/useToast';
import { reactTo } from '@/lib/messagingStore';
import { fileUrl, imageUrl, voiceUrl, type ChatMessage } from '@/api/messaging';
import { Avatar } from './Avatar';
import styles from './Chat.module.css';
import { ChatMenu, type ChatAction } from './ChatMenu';
import { timeOf } from './dates';
import { DeleteMessage } from './DeleteMessage';
import { Pictures } from './Pictures';
import { DELETED } from './preview';
import { Quote } from './Quote';
import { ReactionChoices, Reactions } from './Reactions';
import { ReportMessage } from './ReportMessage';
import { toneOf } from './tones';
import { FileCard } from './FileCard';
import { VoiceMessage } from './VoiceMessage';

/** The server decides; this only hides a choice that would be refused. */
const DELETE_MS = 60 * 60_000;
const recent = (message: ChatMessage) => Date.now() - Date.parse(message.createdAt) < DELETE_MS;

/** One saved message. Drawn again only when something about it changes: a conversation can have hundreds. */
export const MessageRow = memo(function MessageRow({ message, old, first, group, threadId, canReply, marked, read, onReply, onGoTo }: {
  message: ChatMessage;
  /** Far enough up that the browser may leave it out until it is scrolled to. */
  old: boolean;
  /** Starts a run of messages from one person. */
  first: boolean;
  group: boolean;
  threadId: string | undefined;
  canReply: boolean;
  marked: boolean;
  read: boolean;
  onReply: (message: ChatMessage) => void;
  onGoTo: (id: number) => void;
}) {
  const [asking, setAsking] = useState<'delete' | 'report' | null>(null);
  const toast = useToast();
  const react = (emoji: string | null) => {
    if (threadId) reactTo(threadId, message.id, emoji).catch((reason: unknown) => toast.error('Reaction not saved', reason instanceof Error ? reason.message : 'Please try again.'));
  };
  const other = group && !message.isMine;
  const options = (): ChatAction[] => [
    ...(canReply && !message.deleted ? [{ label: 'Reply', icon: Reply, onChoose: () => onReply(message) }] : []),
    ...(message.isMine && !message.deleted && recent(message) ? [{ label: 'Delete', icon: Trash2, danger: true, onChoose: () => setAsking('delete') }] : []),
    ...(message.isMine ? [] : [{ label: 'Report', icon: Flag, danger: true, onChoose: () => setAsking('report') }]),
  ];
  const hasOptions = options().length > 0;

  return (
    <li data-message={message.id} className={`${old ? styles.old : ''} flex flex-col ${message.isMine ? 'items-end' : 'items-start'} ${first ? 'mt-3' : 'mt-0.5'}`}>
      <div className={`${styles.line} flex max-w-[90%] items-start gap-2 md:max-w-[75%] ${message.isMine ? 'flex-row-reverse' : ''}`}>
        {other && (first ? <Avatar name={message.sender} photo={message.senderPhoto} small /> : <span className="w-[1.9rem] shrink-0" />)}
        <div className={`${styles.bubble} ${message.isMine ? styles.mine : 'text-foreground-900'} ${first ? styles.first : ''} ${message.images.length ? styles.framed : ''} ${marked ? styles.found : ''}`}>
          {other && first
            ? <p dir="auto" className={`${styles.name} ${toneOf(message.sender)} w-full truncate`}>{message.sender}{message.senderRole === 'coach' && ' · Coach'}</p>
            : <span className="sr-only">{message.isMine ? 'You' : message.sender}</span>}
          {message.replyTo && <Quote message={message.replyTo} onOpen={() => onGoTo(message.replyTo!.id)} />}
          {message.images.length > 0 && <Pictures images={message.images} sender={message.isMine ? 'you' : message.sender} urlOf={imageUrl} />}
          {message.voice && <VoiceMessage url={voiceUrl(message.id)} seconds={message.voice.seconds} sender={message.isMine ? 'you' : message.sender} />}
          {message.file && <FileCard file={message.file} url={fileUrl(message.id)} />}
          {message.deleted
            ? <p className="flex min-w-0 items-center gap-1.5 italic opacity-80"><Ban size={14} aria-hidden="true" />{DELETED}</p>
            : message.body && <p dir="auto" className={`${message.file ? 'w-full' : ''} min-w-0 whitespace-pre-wrap [overflow-wrap:anywhere]`}>{message.body}</p>}
          <span className={styles.meta}><time dateTime={message.createdAt}>{timeOf(message.createdAt)}</time>
            {message.isMine && !message.deleted && (read
              ? <span title={group ? 'Read by everyone' : 'Read'}><CheckCheck size={14} aria-hidden="true" className={styles.read} /><span className="sr-only">Read</span></span>
              : <span title="Sent"><Check size={13} aria-hidden="true" /><span className="sr-only">Sent</span></span>)}</span>
        </div>
        {hasOptions && <ChatMenu label={message.isMine ? 'Options for your message' : `Options for this message from ${message.sender}`} actions={options}
          top={canReply && !message.deleted ? close => <ReactionChoices chosen={message.reactions.find(({ mine }) => mine)?.emoji} onChoose={emoji => { close(); react(emoji); }} /> : undefined}
          trigger={<ChevronDown size={17} aria-hidden="true" />} triggerClassName={`${styles.round} ${styles.tiny} ${styles.onHover} self-center text-foreground-500 hover:bg-primary-50 hover:text-primary-700`} />}
      </div>
      {message.reactions.length > 0 && <div className={other ? 'pl-[2.4rem]' : ''}><Reactions reactions={message.reactions} onRemove={() => react(null)} /></div>}
      {asking === 'delete' && !message.deleted && threadId && <DeleteMessage threadId={threadId} message={message} onClose={() => setAsking(null)} />}
      {asking === 'report' && <ReportMessage message={message} onClose={() => setAsking(null)} />}
    </li>
  );
});
