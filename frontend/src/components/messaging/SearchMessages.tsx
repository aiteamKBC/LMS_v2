import { Fragment, useEffect, useRef, useState } from 'react';
import { Search, X } from 'lucide-react';
import { searchMessages, type FoundMessage } from '@/api/messaging';
import styles from './Chat.module.css';
import { whenOf } from './dates';
import { previewText } from './preview';

const TYPING_MS = 400;
const SHORTEST = 2;

/** The part of a long message around what was searched for, with that marked. */
function Match({ text, wanted }: { text: string; wanted: string }) {
  const at = text.toLocaleLowerCase().indexOf(wanted.toLocaleLowerCase());
  if (at < 0) return <>{text.slice(0, 160)}</>;
  const start = at > 60 ? at - 40 : 0;
  const end = at + wanted.length;
  return <>{start > 0 && '…'}{text.slice(start, at)}<mark>{text.slice(at, end)}</mark>{text.slice(end, end + 120)}</>;
}

/** Looks through the whole conversation, not only the messages already loaded. */
export function SearchMessages({ threadId, onChoose, onClose }: { threadId: string; onChoose: (id: number) => void; onClose: () => void }) {
  const [text, setText] = useState('');
  const [shown, setShown] = useState(true);
  const [found, setFound] = useState<{ wanted: string; messages: FoundMessage[]; before: number | null } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const latest = useRef(0); // an answer to an earlier search is dropped
  const wanted = text.trim();

  const search = async (before?: number) => {
    const mine = latest.current += 1;
    setBusy(true);
    setError(null);
    try {
      const page = await searchMessages(threadId, wanted, before);
      if (mine !== latest.current) return;
      setFound(current => ({ wanted, messages: before && current ? [...current.messages, ...page.messages] : page.messages, before: page.before }));
    } catch (failure) {
      if (mine === latest.current) setError(failure instanceof Error ? failure.message : 'Please try again.');
    } finally {
      if (mine === latest.current) setBusy(false);
    }
  };

  useEffect(() => {
    latest.current += 1;
    setFound(null);
    setError(null);
    setBusy(wanted.length >= SHORTEST);
    if (wanted.length < SHORTEST) return;
    const timer = window.setTimeout(() => void search(), TYPING_MS);
    return () => window.clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- a new search only when the words change
  }, [wanted]);
  useEffect(() => () => { latest.current += 1; }, []);

  const link = 'rounded font-semibold text-primary-700 underline underline-offset-2 disabled:opacity-60';
  return <div role="search" aria-label="Search this conversation" className="relative z-10 border-b border-[var(--kbc-border)] px-3 py-2"
    onKeyDown={event => { if (event.key === 'Escape') { event.stopPropagation(); onClose(); } }}>
    <div className="flex items-center gap-1"><div className="relative min-w-0 flex-1">
      <Search size={16} aria-hidden="true" className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-foreground-500" />
      <input type="text" autoFocus dir="auto" maxLength={100} value={text} onChange={event => { setText(event.target.value); setShown(true); }} onFocus={() => setShown(true)} onClick={() => setShown(true)}
        aria-label="Search messages" placeholder="Search messages" className="min-h-10 w-full rounded-full border border-[var(--kbc-border)] bg-[var(--kbc-surface)] pl-9 pr-3 text-sm text-foreground-900" />
    </div>
      <button type="button" onClick={onClose} aria-label="Close search" title="Close search" className={`${styles.round} text-foreground-600 hover:bg-primary-50`}><X size={18} aria-hidden="true" /></button>
    </div>
    {shown && wanted.length >= SHORTEST && <div className={styles.results}>
      {error ? <p role="alert" className="p-3 text-xs text-foreground-700">The search did not work. {error} <button type="button" onClick={() => void search()} className={link}>Try again</button></p>
        : !found ? <p role="status" className="p-3 text-xs text-foreground-500">Searching…</p>
          : <Fragment>
            <p role="status" className={found.messages.length ? 'sr-only' : 'p-3 text-xs text-foreground-500'}>{found.messages.length ? `${found.messages.length}${found.before ? ' or more' : ''} found` : `No messages with “${wanted}”.`}</p>
            <ul aria-label="Messages found">{found.messages.map(message => <li key={message.id}>
              <button type="button" onClick={() => { setShown(false); onChoose(message.id); }} className={styles.result}>
                <span className="flex items-baseline gap-2 text-xs text-foreground-500"><span dir="auto" className="min-w-0 flex-1 truncate font-semibold">{message.isMine ? 'You' : message.sender}</span>{whenOf(message.createdAt)}</span>
                <span dir="auto" className="line-clamp-2 text-sm text-foreground-900 [overflow-wrap:anywhere]"><Match text={previewText(message)} wanted={found.wanted} /></span>
              </button></li>)}</ul>
            {found.before && <p className="p-2 text-center text-xs"><button type="button" disabled={busy} onClick={() => void search(found.before!)} className={link}>{busy ? 'Searching…' : 'Show older results'}</button></p>}
          </Fragment>}
    </div>}
  </div>;
}
