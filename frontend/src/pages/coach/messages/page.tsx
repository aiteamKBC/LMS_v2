// The coach's groups and learners. Learners write from the Kent Learner app or /learner/messages.
import { WorkspaceShell } from '@/components/feature/WorkspaceShell';
import { ChatGate } from '@/components/messaging/ChatGate';
import { PageContainer } from '@/components/ui/PageContainer';
import { useCoachChat } from '@/hooks/useMessaging';
import { roleNavMap } from '@/mocks/navigation';

const nav = roleNavMap.coach;

export default function CoachMessagesPage() {
  const access = useCoachChat();
  return (
    <WorkspaceShell role="coach" roleLabel={nav.label} navItems={nav.items} workspaceLabel={nav.workspaceLabel}
      pageTitle="Messages" pageSubtitle="Your groups and learners">
      <PageContainer className="flex h-full min-h-[440px] flex-col">
        <ChatGate viewer="coach" access={access} />
      </PageContainer>
    </WorkspaceShell>
  );
}
