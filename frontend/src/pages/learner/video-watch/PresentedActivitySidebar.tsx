import { useMyLearningModule, type MyLearningModule } from '@/api/myLearning';
import type { LiveLearnerReadResult } from '@/hooks/useLiveLearnerRead';
import { LearnerLoadError } from '@/components/feature/LearnerLoadError';
import { RowsSkeleton } from '@/components/feature/Skeletons';
import { isComponentComplete, type JourneyComponent } from '@/utils/learnerJourney';
import { ActivitySidebar, type ActivitySidebarProps } from './ActivitySidebar';

/** Standalone players keep their activity data, but navigation obeys admin presentation settings. */
export function PresentedActivitySidebar({ presentation, ...props }: ActivitySidebarProps & {
  presentation?: LiveLearnerReadResult<MyLearningModule>;
}) {
  const kind = props.kind === 'commercial' || props.kind === 'apprenticeship' ? props.kind : undefined;
  const moduleId = props.weekComponents.find(component => component.moduleId)?.moduleId
    || props.weeks.flatMap(week => week.components).find(component => component.moduleId)?.moduleId;
  const subject = moduleId ? `current:${moduleId}` : props.moduleTitle ? `unlinked:${props.moduleTitle}` : undefined;
  const ownRead = useMyLearningModule(kind, presentation ? undefined : props.id, subject, false, true, true);
  const read = presentation ?? ownRead;
  if (read.error) return <LearnerLoadError title="Could not load module activities" error={read.error} onRetry={read.refresh} />;
  if (!read.data) return <RowsSkeleton rows={4} avatar={false} />;
  if (!read.data.showRequiredActivitiesOnly) return <ActivitySidebar {...props} />;

  const identity = (component: Pick<JourneyComponent, 'componentId' | 'quizMeta' | 'moduleId' | 'weekId'>) =>
    JSON.stringify([component.moduleId, component.weekId, component.componentId || `quiz:${component.quizMeta?.quizId}`]);
  const allowed = new Set([...read.data.detail.components, ...(read.data.detail.retiredQuizComponents ?? [])].map(identity));
  const visible = (components: JourneyComponent[]) => components.filter(component => allowed.has(identity(component)));
  const weeks = props.weeks.map(week => {
    const components = visible(week.components);
    return { ...week, components, count: components.length,
      completed: components.filter(component => isComponentComplete(component, props.completedIds)).length };
  });
  return <ActivitySidebar {...props} requiredActivitiesOnly weekComponents={visible(props.weekComponents)} weeks={weeks} />;
}
