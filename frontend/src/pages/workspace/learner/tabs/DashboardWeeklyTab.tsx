import type { DashboardTabsProps } from '../DashboardTabs';
import { DashboardWeeklyLearningPlan } from '../WeeklyLearningPlan';
import { Panel } from '@/components/ui/Panel';
import { EmptyState } from '@/components/ui/EmptyState';
import { RowsSkeleton } from '@/components/feature/Skeletons';

type WeeklyContentProps = Pick<DashboardTabsProps, 'kind' | 'learnerId' | 'plan' | 'pageError' | 'initialWeeklyModuleId' | 'active' | 'currentWeeklyModules'> & {
  canOpenActivities?: boolean;
};

export function DashboardWeeklyContent({ kind, learnerId, pageError, initialWeeklyModuleId, active, canOpenActivities = true, currentWeeklyModules }: WeeklyContentProps) {
  if (pageError) return null;
  if (currentWeeklyModules?.error) return <div role="alert"><Panel>
    <EmptyState variant="error" title="Could not load your current module" description={currentWeeklyModules.error}
      action={<button type="button" onClick={currentWeeklyModules.refresh}>Try again</button>} />
  </Panel></div>;
  if (currentWeeklyModules && currentWeeklyModules.modules === undefined) return <Panel>
    <div role="status" aria-label="Loading current module"><RowsSkeleton /></div>
  </Panel>;
  const moduleIds = currentWeeklyModules?.modules?.map(module => module.id);
  if (moduleIds && !moduleIds.length) return <Panel>
    <EmptyState title="No current module" description="You don't have a module running at the moment. Weekly learning will appear when your next module starts." />
  </Panel>;
  const initialModuleId = moduleIds
    ? moduleIds.find(id => id === initialWeeklyModuleId) || moduleIds[0] : initialWeeklyModuleId;
  return <DashboardWeeklyLearningPlan kind={kind} learnerId={learnerId} canOpenActivities={canOpenActivities}
    initialModuleId={initialModuleId} allowedModuleIds={moduleIds} active={active} />;
}

export default function DashboardWeeklyTab(props: DashboardTabsProps) {
  return <DashboardWeeklyContent {...props} />;
}
