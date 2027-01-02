import type { QuotedMessage } from '@/api/messaging';
import styles from './Chat.module.css';
import { previewText } from './preview';
import { toneOf } from './tones';

/** The message being answered, above a reply or above the message box. */
export function Quote({ message, onOpen }: { message: QuotedMessage; onOpen?: () => void }) {
  const text = <>
    <span dir="auto" className={`${styles.name} ${toneOf(message.sender)} block truncate`}>{message.isMine ? 'You' : message.sender}</span>
    <span dir="auto" className="line-clamp-2 text-xs [overflow-wrap:anywhere]">{message.deleted ? <em>{previewText(message)}</em> : previewText(message)}</span>
  </>;
  const look = `${styles.quote} ${toneOf(message.sender)}`;
  return onOpen
    ? <button type="button" title="Go to this message" onClick={onOpen} className={look}><span className="sr-only">In reply to </span>{text}</button>
    : <div className={look}><span className="sr-only">In reply to </span>{text}</div>;
}
