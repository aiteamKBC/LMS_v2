import { ArrowLeft, ArrowRight } from 'lucide-react';
import { Link, useParams } from 'react-router-dom';
import { studentWeekId } from '@/api/weeklyLearning';
import {
  StudioLearningEmpty,
  StudioLearningError,
  StudioLearningLoading,
  StudioPointCards,
  StudioWeekContent,
  StudioWeekHero,
} from '../learning/StudioLearning';
import { adjacentStudioWeeks, studioWeekHref } from '../learning/model';
import { useStudioLearning, useStudioWeekDetail } from '../learning/useStudioLearning';
import styles from './studioWeek.module.css';

export default function StudioWeekPage() {
  const { moduleId, weekId } = useParams<{ moduleId: string; weekId: string }>();
  const learning = useStudioLearning();
  const detail = useStudioWeekDetail(learning.identity, moduleId, weekId, learning.weekly.real);
  const retry = () => {
    learning.summary.refresh();
    learning.weekly.refresh();
    detail.refresh();
  };

  if (!learning.identity) {
    return <StudioLearningError message="We could not verify the learner linked to this account." onRetry={retry} />;
  }
  if ((learning.summary.loading && !learning.summary.real)
    || (learning.weekly.loading && !learning.weekly.real)
    || (detail.loading && !detail.data)) return <StudioLearningLoading />;
  const error = learning.summary.loadError || learning.weekly.loadError || detail.error;
  if (error) return <StudioLearningError message={error} onRetry={retry} />;

  const plan = learning.weekly.real;
  const navigationWeek = plan?.weeks.find(week => week.moduleId === moduleId && studentWeekId(week) === weekId) ?? null;
  const selected = detail.data?.selectedWeek ?? null;
  if (!plan || !navigationWeek || !selected) {
    return <StudioLearningEmpty title="This assigned week is not available" />;
  }
  const moduleTitle = plan.modules.find(module => module.id === navigationWeek.moduleId)?.title ?? '';
  const adjacent = adjacentStudioWeeks(plan.weeks, navigationWeek.moduleId, studentWeekId(navigationWeek));

  return (
    <div className={styles.page}>
      <div className={styles.backRow}>
        <Link to="/studio"><ArrowLeft aria-hidden="true" />Studio Home</Link>
        <span>{moduleTitle}</span>
      </div>
      <StudioWeekHero
        programme={learning.summary.real?.programme ?? ''}
        moduleTitle={moduleTitle}
        week={navigationWeek}
      />
      <StudioWeekContent selected={selected} />
      <StudioPointCards
        week={navigationWeek}
        selected={selected}
        points={learning.points.data}
        pointsError={learning.points.error}
        identity={learning.identity}
      />
      <nav className={styles.weekNavigation} aria-label="Learning week navigation">
        {adjacent.previous ? (
          <Link to={studioWeekHref(adjacent.previous)} aria-label={`Previous week: ${adjacent.previous.title}`}><ArrowLeft aria-hidden="true" /><span><small>Previous week</small>{adjacent.previous.title}</span></Link>
        ) : <span />}
        {adjacent.next && (
          <Link to={studioWeekHref(adjacent.next)} aria-label={`Next week: ${adjacent.next.title}`}><span><small>Next week</small>{adjacent.next.title}</span><ArrowRight aria-hidden="true" /></Link>
        )}
      </nav>
    </div>
  );
}
