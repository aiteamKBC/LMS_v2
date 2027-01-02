// ============================================================================
// Coach messages: the coach's groups and learners on the left, one conversation
// on the right. Learners write from the Kent Learner app.
// ============================================================================
import { useEffect, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { Search, User, Users } from 'lucide-react';
import type { ChatDirectory, ChatThread } from '@/api/messaging';
import { WorkspaceShell } from '@/components/feature/WorkspaceShell';
import { EmptyState } from '@/components/ui/EmptyState';
import { PageContainer } from '@/components/ui/PageContainer';
import { useHasCoachMessages, useMessaging } from '@/hooks/useMessaging';
import { formatSystemTimestamp } from '@/lib/format';
import { refreshDirectory, refreshMessaging, targetKey, type ChatTarget } from '@/lib/messagingStore';
import { roleNavMap } from '@/mocks/navigation';
import { Conversation } from './Conversation';

const nav = roleNavMap.coach;

interface Chat extends ChatTarget { name: string; detail: string; thread?: ChatThread }

/** Everyone the coach can write to, whether or not a conversation has started. Unread first, then newest. */
function listChats(directory: ChatDirectory, threads: ChatThread[]): Chat[] {
  const started = new Map(threads.map(thread => [targetKey(thread), thread]));
  const chats: Chat[] = [
    ...directory.groups.map(group => ({ key: `group:${group.id}`, groupId: group.id, name: group.name, detail: `Group · ${group.memberCount} members` })),
    ...directory.people.map(person => ({ key: `learner:${person.id}`, recipientId: person.id, name: person.name, detail: 'Learner' })),
  ].map(chat => ({ ...chat, thread: started.get(chat.key) }));
  const when = ({ thread }: Chat) => (thread?.lastMessage ? Date.parse(thread.updatedAt) : 0);
  return chats.sort((a, b) => Number(Boolean(b.thread?.unread)) - Number(Boolean(a.thread?.unread))
    || when(b) - when(a) || a.name.localeCompare(b.name));
}

const today = () => formatSystemTimestamp(new Date(), { dateStyle: 'short' });
const when = (value: string) => formatSystemTimestamp(value, formatSystemTimestamp(value, { dateStyle: 'short' }) === today()
  ? { hour: '2-digit', minute: '2-digit' } : { day: 'numeric', month: 'short' });

function Messages() {
  const { threads, threadsError, directory, directoryError, status, outbox } = useMessaging();
  const [params, setParams] = useSearchParams();
  // The address follows the choice, not the other way round: the router updates
  // later, and text typed meanwhile would go to the previous conversation.
  const [key, setKey] = useState(params.get('chat'));
  const choose = (next: string | null) => { setKey(next); setParams(next ? { chat: next } : {}, { replace: true }); };
  const [search, setSearch] = useState('');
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

  const chats = listChats(directory, threads);
  if (!chats.length) return <EmptyState icon="ri-chat-3-line" title="No learners to message" description="Your groups and learners appear here once learners are assigned to you." />;

  const wanted = search.trim().toLocaleLowerCase();
  const matches = chats.filter(chat => chat.name.toLocaleLowerCase().includes(wanted));
  const open = chats.find(chat => chat.key === key);

  return (
    <div className="flex min-h-0 flex-1 flex-col overflow-hidden rounded-2xl border border-[var(--kbc-border)] bg-[var(--kbc-surface)]">
      {(status !== 'live' || error) && <div role="status" className="flex flex-wrap items-center gap-3 border-b border-[var(--kbc-border)] bg-primary-50 px-4 py-2 text-xs text-foreground-700">
        <span className="flex-1">{error ? `The list may be out of date. ${error}`
          : status === 'off' ? 'New messages will not appear by themselves. Refresh to check.' : 'Connecting to live updates…'}</span>
        {refreshButton('Refresh')}
      </div>}
      <div className="flex min-h-0 flex-1">
        <div className={`${open ? 'hidden lg:flex' : 'flex'} min-h-0 w-full flex-col border-[var(--kbc-border)] lg:w-80 lg:shrink-0 lg:border-r`}>
          <div className="relative p-3">
            <Search size={16} aria-hidden="true" className="pointer-events-none absolute left-6 top-1/2 -translate-y-1/2 text-foreground-500" />
            <input type="search" value={search} onChange={event => setSearch(event.target.value)} aria-label="Search groups and learners" placeholder="Search groups and learners"
              className="min-h-10 w-full rounded-full border border-[var(--kbc-border)] bg-[var(--kbc-surface)] pl-9 pr-3 text-sm text-foreground-900" />
          </div>
          {!matches.length && <p role="status" className="px-4 py-6 text-center text-sm text-foreground-500">No group or learner matches “{search.trim()}”.</p>}
          <ul aria-label="Conversations" className="min-h-0 flex-1 overflow-y-auto px-2 pb-2">
            {matches.map(chat => {
              const Icon = chat.groupId ? Users : User;
              const last = chat.thread?.lastMessage;
              const unread = chat.thread?.unread ?? 0;
              return <li key={chat.key}>
                <button type="button" aria-current={chat.key === key ? 'true' : undefined} onClick={() => choose(chat.key)}
                  className={`flex w-full items-center gap-3 rounded-xl px-3 py-2.5 text-left hover:bg-primary-50 ${chat.key === key ? 'bg-primary-100' : ''}`}>
                  <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-primary-100 text-primary-700"><Icon size={17} aria-hidden="true" /></span>
                  <span className="min-w-0 flex-1">
                    <span className="flex items-baseline gap-2">
                      <span dir="auto" className={`min-w-0 flex-1 truncate text-sm text-foreground-900 ${unread ? 'font-bold' : 'font-medium'}`}>{chat.name}</span>
                      {last && <span className="shrink-0 text-[11px] text-foreground-500">{when(last.createdAt)}</span>}
                    </span>
                    <span className="flex items-center gap-2">
                      <span className="flex min-w-0 flex-1 gap-1 text-xs text-foreground-500">
                        {last && (last.isMine || chat.groupId) && <span className="max-w-[50%] shrink-0 truncate">{last.isMine ? 'You' : last.sender}:</span>}
                        <span dir="auto" className="min-w-0 truncate">{last ? last.body : chat.detail}</span>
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
          ? <Conversation key={open.key} target={open} name={open.name} detail={open.detail} thread={open.thread} outgoing={outbox[open.key] ?? []} onBack={() => choose(null)} />
          : <div className="hidden flex-1 items-center justify-center p-6 lg:flex"><p className="text-sm text-foreground-500">{key ? 'This conversation is no longer available. Choose another one.' : 'Choose a group or learner to read and reply.'}</p></div>}
      </div>
    </div>
  );
}

export default function CoachMessagesPage() {
  const allowed = useHasCoachMessages();
  return (
    <WorkspaceShell role="coach" roleLabel={nav.label} navItems={nav.items} workspaceLabel={nav.workspaceLabel}
      pageTitle="Messages" pageSubtitle="Your groups and learners">
      <PageContainer className="flex h-full min-h-[440px] flex-col">
        {allowed ? <Messages /> : <EmptyState icon="ri-lock-line" title="These messages are private" description="Only the coach can read and send messages from their own account." />}
      </PageContainer>
    </WorkspaceShell>
  );
}
