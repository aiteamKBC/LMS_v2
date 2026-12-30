// The learner's group, coach and classmates. The same conversations as the Kent Learner app.
import { WorkspaceShell } from '@/components/feature/WorkspaceShell';
import { ChatWorkspace } from '@/components/messaging/ChatWorkspace';
import { EmptyState } from '@/components/ui/EmptyState';
import { PageContainer } from '@/components/ui/PageContainer';
import { useHasLearnerMessages } from '@/hooks/useMessaging';
import { roleNavMap } from '@/mocks/navigation';

const nav = roleNavMap.learner;

export default function LearnerChatPage() {
  const allowed = useHasLearnerMessages();
  return (
    <WorkspaceShell role="learner" roleLabel={nav.label} navItems={nav.items} workspaceLabel={nav.workspaceLabel}
      pageTitle="Messages" pageSubtitle="Your group, coach and classmates">
      <PageContainer className="flex h-full min-h-[440px] flex-col">
        {allowed ? <ChatWorkspace viewer="learner" /> : <EmptyState icon="ri-lock-line" title="These messages are private" description="Only the learner can read and send messages from their own account." />}
      </PageContainer>
    </WorkspaceShell>
  );
}
