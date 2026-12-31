import type { DashboardTabsProps } from '../DashboardTabs';
import { DashboardWeeklyLearningPlan } from '../WeeklyLearningPlan';

type WeeklyContentProps = Pick<DashboardTabsProps, 'kind' | 'learnerId' | 'plan' | 'pageError' | 'initialWeeklyModuleId' | 'active'> & {
  canOpenActivities?: boolean;
};

export function DashboardWeeklyContent({ kind, learnerId, pageError, initialWeeklyModuleId, active, canOpenActivities = true }: WeeklyContentProps) {
  if (pageError) return null;
  // Weekly learning owns its available modules, including historical weeks.
  // An empty current-module card must not hide the learner's existing plan.
  return <DashboardWeeklyLearningPlan kind={kind} learnerId={learnerId} canOpenActivities={canOpenActivities}
    initialModuleId={initialWeeklyModuleId} active={active} />;
}

export default function DashboardWeeklyTab(props: DashboardTabsProps) {
  return <DashboardWeeklyContent {...props} />;
}
