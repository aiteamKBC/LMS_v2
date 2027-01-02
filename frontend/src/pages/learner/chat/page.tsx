// The learner's group, coach and classmates. The same conversations as the Kent Learner app.
import { WorkspaceShell } from '@/components/feature/WorkspaceShell';
import { ChatGate } from '@/components/messaging/ChatGate';
import { PageContainer } from '@/components/ui/PageContainer';
import { useLearnerChat } from '@/hooks/useMessaging';
import { roleNavMap } from '@/mocks/navigation';

const nav = roleNavMap.learner;

export default function LearnerChatPage() {
  const access = useLearnerChat();
  return (
    <WorkspaceShell role="learner" roleLabel={nav.label} navItems={nav.items} workspaceLabel={nav.workspaceLabel}
      pageTitle="Messages" pageSubtitle="Your group, coach and classmates">
      <PageContainer className="flex h-full min-h-[440px] flex-col">
        <ChatGate viewer="learner" access={access} />
      </PageContainer>
    </WorkspaceShell>
  );
}
