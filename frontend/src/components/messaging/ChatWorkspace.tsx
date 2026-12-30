// ============================================================================
// Conversations on the left, one conversation on the right. Shared by the coach
// and learner Messages pages.
// ============================================================================
import { useEffect, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { Search } from 'lucide-react';
import type { ChatDirectory, ChatThread } from '@/api/messaging';
import { EmptyState } from '@/components/ui/EmptyState';
import { useMessaging } from '@/hooks/useMessaging';
import { refreshDirectory, refreshMessaging, targetKey, type ChatTarget } from '@/lib/messagingStore';
import { Avatar } from './Avatar';
import styles from './Chat.module.css';
import { Conversation } from './Conversation';
import { whenOf } from './dates';
import { previewText } from './preview';

type Viewer = 'coach' | 'learner';

const TEXT = {
  coach: { search: 'Search groups and learners', none: 'No group or learner matches', choose: 'Choose a group or learner to read and reply.',
    emptyTitle: 'No learners to message', empty: 'Your groups and learners appear here once learners are assigned to you.' },
  learner: { search: 'Search conversations', none: 'Nobody matches', choose: 'Choose your group, your coach or a classmate.',
    emptyTitle: 'Nobody to message yet', empty: 'Your group and coach appear here once they are assigned to you.' },
};

interface Chat extends ChatTarget { name: string; detail: string; thread?: ChatThread }

/**
 * Everyone this person can write to, whether or not a conversation has started.
 * Unread first, then newest, then groups, the learner's coach and people by name.
 */
function listChats(viewer: Viewer, directory: ChatDirectory, threads: ChatThread[]): Chat[] {
  const started = new Map(threads.map(thread => [targetKey(thread), thread]));
  const chats: Chat[] = [
    ...directory.groups.map(group => ({ key: `group:${group.id}`, kind: 'group' as const, groupId: group.id, name: group.name, detail: `Group · ${group.memberCount} members` })),
    ...(directory.coach ? [{ key: 'coach', kind: 'coach' as const, name: directory.coach.name, detail: 'Your coach' }] : []),
    ...directory.people.map(person => ({ key: `learner:${person.id}`, kind: viewer === 'coach' ? 'coach' as const : 'peer' as const,
      recipientId: person.id, name: person.name, detail: viewer === 'coach' ? 'Learner' : 'Classmate' })),
  ].map((chat: Chat) => ({ ...chat, thread: started.get(chat.key) }));
  const rank = ({ key }: Chat) => ['group', 'coach', 'learner'].indexOf(key.split(':')[0]);
  const when = ({ thread }: Chat) => (thread?.lastMessage ? Date.parse(thread.updatedAt) : 0);
  return chats.sort((a, b) => Number(Boolean(b.thread?.unread)) - Number(Boolean(a.thread?.unread))
    || when(b) - when(a) || rank(a) - rank(b) || a.name.localeCompare(b.name));
}

type Filter = 'all' | 'unread' | 'groups';
const FILTERS: [Filter, string][] = [['all', 'All'], ['unread', 'Unread'], ['groups', 'Groups']];

export function ChatWorkspace({ viewer }: { viewer: Viewer }) {
  const text = TEXT[viewer];
  const { threads, threadsError, directory, directoryError, status, outbox } = useMessaging();
  const [params, setParams] = useSearchParams();
  // The address follows the choice, not the other way round: the router updates
  // later, and text typed meanwhile would go to the previous conversation.
  const [key, setKey] = useState(params.get('chat'));
  const choose = (next: string | null) => { setKey(next); setParams(next ? { chat: next } : {}, { replace: true }); };
  const [search, setSearch] = useState('');
  const [filter, setFilter] = useState<Filter>('all');
  const [refreshing, setRefreshing] = useState(false);
  useEffect(() => { void refreshDirectory(); }, []);

  const refresh = async () => { setRefreshing(true); await refreshMessaging(); setRefreshing(false); };
  const refreshButton = (label: string) => <button type="button" disabled={refreshing} onClick={() => void refresh()}
    className="min-h-9 rounded-full border border-primary-300 px-4 text-xs font-semibold text-primary-700 hover:bg-primary-50 disabled:opacity-60">{label}</button>;

  const error = threadsError || directoryError;
  if (!threads || !directory) {
    return error
      ? <EmptyState variant="error" title="Messages could not be loaded" description={error} action={refreshButton('Try again')} />
      : <p role="status" className="py-16 text-center text-sm text-foreground-500">Loading conversations…</p>;
  }

  const chats = listChats(viewer, directory, threads);
  if (!chats.length) return <EmptyState icon="ri-chat-3-line" title={text.emptyTitle} description={text.empty} />;

  const wanted = search.trim().toLocaleLowerCase();
  const matches = chats.filter(chat => chat.name.toLocaleLowerCase().includes(wanted)
    // The open one stays under Unread after it is read, rather than vanishing.
    && (filter === 'all' || (filter === 'groups' ? Boolean(chat.groupId) : Boolean(chat.thread?.unread) || chat.key === key)));
  const open = chats.find(chat => chat.key === key);

  return (
    <div className={`${styles.chat} flex min-h-0 flex-1 flex-col overflow-hidden rounded-2xl border border-[var(--kbc-border)] bg-[var(--kbc-surface)]`}>
      {(status !== 'live' || error) && <div role="status" className="flex flex-wrap items-center gap-3 border-b border-[var(--kbc-border)] bg-primary-50 px-4 py-2 text-xs text-foreground-700">
        <span className="flex-1">{error ? `The list may be out of date. ${error}`
          : status === 'off' ? 'New messages will not appear by themselves. Refresh to check.' : 'Connecting to live updates…'}</span>
        {refreshButton('Refresh')}
      </div>}
      <div className="flex min-h-0 flex-1">
        <div className={`${open ? 'hidden lg:flex' : 'flex'} min-h-0 w-full flex-col border-[var(--kbc-border)] lg:w-[22rem] lg:shrink-0 lg:border-r`}>
          <div className="relative p-3">
            <Search size={16} aria-hidden="true" className="pointer-events-none absolute left-6 top-1/2 -translate-y-1/2 text-foreground-500" />
            <input type="search" value={search} onChange={event => setSearch(event.target.value)} aria-label={text.search} placeholder={text.search}
              className="min-h-10 w-full rounded-full border border-[var(--kbc-border)] bg-[var(--kbc-surface)] pl-9 pr-3 text-sm text-foreground-900" />
          </div>
          <div role="group" aria-label="Show" className="flex gap-1.5 px-3 pb-2">
            {FILTERS.filter(([value]) => viewer === 'coach' || value !== 'groups').map(([value, label]) => <button key={value} type="button" aria-pressed={filter === value} onClick={() => setFilter(value)}
              className={`${styles.chip} text-foreground-700`}>{label}</button>)}
          </div>
          {!matches.length && <p role="status" className="px-4 py-6 text-center text-sm text-foreground-500">{wanted ? `${text.none} “${search.trim()}”.` : filter === 'unread' ? 'No unread messages.' : 'No groups yet.'}</p>}
          <ul aria-label="Conversations" className="min-h-0 flex-1 overflow-y-auto px-2 pb-2">
            {matches.map(chat => {
              const last = chat.thread?.lastMessage;
              const unread = chat.thread?.unread ?? 0;
              return <li key={chat.key}>
                <button type="button" aria-current={chat.key === key ? 'true' : undefined} onClick={() => choose(chat.key)}
                  className={styles.row}>
                  <Avatar name={chat.name} group={Boolean(chat.groupId)} />
                  <span className="min-w-0 flex-1">
                    <span className="flex items-baseline gap-2">
                      <span dir="auto" className={`min-w-0 flex-1 truncate text-sm text-foreground-900 ${unread ? 'font-bold' : 'font-medium'}`}>{chat.name}</span>
                      {last && <span className="shrink-0 text-[11px] text-foreground-500">{whenOf(last.createdAt)}</span>}
                    </span>
                    <span className="flex items-center gap-2">
                      <span className="flex min-w-0 flex-1 gap-1 text-xs text-foreground-500">
                        {last && (last.isMine || chat.groupId) && <span className="max-w-[50%] shrink-0 truncate">{last.isMine ? 'You' : last.sender}:</span>}
                        <span dir="auto" className="min-w-0 truncate">{last ? previewText(last) : chat.detail}</span>
                      </span>
                      {unread > 0 && <span className="shrink-0 rounded-full bg-[#4f2d7f] px-2 py-0.5 text-[11px] font-bold text-white">{unread}<span className="sr-only"> unread</span></span>}
                    </span>
                  </span>
                </button>
              </li>;
            })}
          </ul>
        </div>
        {open
          ? <Conversation key={open.key} target={open} name={open.name} detail={open.detail} thread={open.thread} outgoing={outbox[open.key] ?? []} onBack={() => choose(null)}
            canOpen={target => chats.some(chat => chat.key === target)} onOpen={choose} />
          : <div className="hidden flex-1 items-center justify-center p-6 lg:flex"><p className="text-sm text-foreground-500">{key ? 'This conversation is no longer available. Choose another one.' : text.choose}</p></div>}
      </div>
    </div>
  );
}
