import { EmptyState } from '@/components/ui/EmptyState';
import type { ChatAccess } from '@/hooks/useMessaging';
import { ChatWorkspace } from './ChatWorkspace';

/** The chat, or why this person does not have it. */
export function ChatGate({ viewer, access }: { viewer: 'coach' | 'learner'; access: ChatAccess }) {
  if (access === 'open') return <ChatWorkspace viewer={viewer} />;
  if (access === 'checking') return <p role="status" className="py-10 text-center text-sm text-foreground-500">Loading messages…</p>;
  if (access === 'private') return <EmptyState icon="ri-lock-line" title="These messages are private" description={`Only the ${viewer} can read and send messages from their own account.`} />;
  if (access === 'failed') return <EmptyState icon="ri-error-warning-line" title="Messages could not be opened" description="Refresh the page to try again." />;
  return <EmptyState icon="ri-chat-3-line" title="Messages are not open yet" description="They will appear in your menu when they are ready." />;
}
