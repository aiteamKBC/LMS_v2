import { ArrowLeft, ArrowRight, Check, Circle, Layers3 } from 'lucide-react';
import { Link, useParams } from 'react-router-dom';
import { studentWeekId } from '@/api/weeklyLearning';
import {
  StudioActivityList,
  StudioLearningEmpty,
  StudioLearningError,
  StudioLearningLoading,
} from '../learning/StudioLearning';
import {
  adjacentStudioPoints,
  studioPointHref,
  studioWeekGroups,
  studioWeekHref,
} from '../learning/model';
import { useStudioLearning, useStudioWeekDetail } from '../learning/useStudioLearning';
import styles from './studioPoint.module.css';

export default function StudioPointPage() {
  const { moduleId, weekId, pointId } = useParams<{ moduleId: string; weekId: string; pointId: string }>();
  const learning = useStudioLearning();
  const detail = useStudioWeekDetail(learning.identity, moduleId, weekId, learning.weekly.real);
  const retry = () => {
    learning.summary.refresh();
    learning.weekly.refresh();
    learning.points.refresh();
    detail.refresh();
  };

  if (!learning.identity) {
    return <StudioLearningError message="We could not verify the learner linked to this account." onRetry={retry} />;
  }
  if ((learning.summary.loading && !learning.summary.real)
    || (learning.weekly.loading && !learning.weekly.real)
    || (detail.loading && !detail.data)
    || (learning.points.loading && !learning.points.data)) return <StudioLearningLoading />;
  const error = learning.summary.loadError || learning.weekly.loadError || detail.error || learning.points.error;
  if (error) return <StudioLearningError message={error} onRetry={retry} />;

  const plan = learning.weekly.real;
  const navigationWeek = plan?.weeks.find(week => week.moduleId === moduleId && studentWeekId(week) === weekId) ?? null;
  const selected = detail.data?.selectedWeek ?? null;
  if (!plan || !navigationWeek || !selected || !pointId) {
    return <StudioLearningEmpty title="This assigned learning point is not available" />;
  }
  const groups = studioWeekGroups(navigationWeek, selected, learning.points.data);
  const pointGroups = groups.filter(group => group.point);
  const pointIndex = pointGroups.findIndex(group => group.point?.id === pointId);
  const group = pointGroups[pointIndex];
  if (!group?.point) return <StudioLearningEmpty title="This assigned learning point is not available" />;

  const moduleTitle = plan.modules.find(module => module.id === navigationWeek.moduleId)?.title ?? '';
  const complete = group.activities.filter(activity => activity.status === 'completed').length;
  const started = group.activities.some(activity => activity.status === 'in-progress' || activity.status === 'completed');
  const status = group.activities.length > 0 && complete === group.activities.length
    ? 'Completed' : started ? 'In progress' : 'Not started';
  const adjacent = adjacentStudioPoints(pointGroups, pointId);

  return (
    <div className={styles.page}>
      <div className={styles.backRow}>
        <Link to={studioWeekHref(navigationWeek)}><ArrowLeft aria-hidden="true" />Week Overview</Link>
        <span>{moduleTitle}</span>
      </div>

      <section className={styles.hero} aria-labelledby="studio-point-title">
        <span className={styles.pointNumber}>{String(pointIndex + 1).padStart(2, '0')}</span>
        <div className={styles.heroCopy}>
          <p>Learning point</p>
          <h1 id="studio-point-title">{group.point.title}</h1>
          <span>{navigationWeek.title}</span>
        </div>
        <span className={styles.status} data-status={status.toLowerCase().replace(' ', '-')}>
          {status === 'Completed' ? <Check aria-hidden="true" /> : <Circle aria-hidden="true" />}{status}
        </span>
      </section>

      <div className={styles.contentGrid}>
        <section className={styles.activities} aria-labelledby="studio-point-activities-title">
          <div className={styles.sectionHeading}>
            <div><p>Assigned learning</p><h2 id="studio-point-activities-title">Key activities</h2></div>
            <span>{complete} of {group.activities.length} complete</span>
          </div>
          {group.activities.length ? (
            <StudioActivityList activities={group.activities} identity={learning.identity} weekTitle={navigationWeek.title} />
          ) : (
            <div className={styles.emptyPoint}>
              <Layers3 aria-hidden="true" />
              <h3>No activities are assigned to this Point</h3>
              <p>The Point remains in its authored position and will show activities when they are assigned.</p>
            </div>
          )}
        </section>

        <aside className={styles.summary} aria-label="Learning point summary">
          <p>Point progress</p>
          <strong>{complete} of {group.activities.length} complete</strong>
          <div className={styles.progressTrack} role="progressbar" aria-label="Point progress"
            aria-valuemin={0} aria-valuemax={group.activities.length} aria-valuenow={complete}>
            <span style={{ width: `${group.activities.length ? complete / group.activities.length * 100 : 0}%` }} />
          </div>
          <small>{status}</small>
        </aside>
      </div>

      <nav className={styles.pointNavigation} aria-label="Learning point navigation">
        {adjacent.previous?.point ? (
          <Link to={studioPointHref(navigationWeek, adjacent.previous.point.id)} aria-label={`Previous point: ${adjacent.previous.point.title}`}>
            <ArrowLeft aria-hidden="true" /><span><small>Previous point</small>{adjacent.previous.point.title}</span>
          </Link>
        ) : <span />}
        {adjacent.next?.point && (
          <Link to={studioPointHref(navigationWeek, adjacent.next.point.id)} aria-label={`Next point: ${adjacent.next.point.title}`}>
            <span><small>Next point</small>{adjacent.next.point.title}</span><ArrowRight aria-hidden="true" />
          </Link>
        )}
      </nav>
    </div>
  );
}
