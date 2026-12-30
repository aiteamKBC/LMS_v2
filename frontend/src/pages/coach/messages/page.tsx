// The coach's groups and learners. Learners write from the Kent Learner app or /learner/messages.
import { WorkspaceShell } from '@/components/feature/WorkspaceShell';
import { ChatWorkspace } from '@/components/messaging/ChatWorkspace';
import { EmptyState } from '@/components/ui/EmptyState';
import { PageContainer } from '@/components/ui/PageContainer';
import { useHasCoachMessages } from '@/hooks/useMessaging';
import { roleNavMap } from '@/mocks/navigation';

const nav = roleNavMap.coach;

export default function CoachMessagesPage() {
  const allowed = useHasCoachMessages();
  return (
    <WorkspaceShell role="coach" roleLabel={nav.label} navItems={nav.items} workspaceLabel={nav.workspaceLabel}
      pageTitle="Messages" pageSubtitle="Your groups and learners">
      <PageContainer className="flex h-full min-h-[440px] flex-col">
        {allowed ? <ChatWorkspace viewer="coach" /> : <EmptyState icon="ri-lock-line" title="These messages are private" description="Only the coach can read and send messages from their own account." />}
      </PageContainer>
    </WorkspaceShell>
  );
}
