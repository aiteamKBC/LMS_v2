import {
  ArrowRight,
  BookOpen,
  Check,
  Circle,
  Clock3,
  FileText,
  HelpCircle,
  Layers3,
  Play,
} from 'lucide-react';
import type { CSSProperties } from 'react';
import { Link } from 'react-router-dom';
import type { CanonicalSelectedWeek, CanonicalWeek } from '@/api/weeklyLearning';
import type { WebPointPlan } from '@/api/webWeekPoints';
import type { StudioLearnerIdentity } from './useStudioLearning';
import {
  formatStudioWeekRange,
  studioActivityHref,
  studioActivityType,
  studioPointHref,
  studioStatusLabel,
  studioWeekGroups,
  studioWeekHref,
} from './model';
import styles from './studioLearning.module.css';

export function StudioLearningLoading() {
  return (
    <div className={styles.loading} role="status" aria-label="Loading your Studio learning">
      <span /><span /><span />
      <p>Loading your assigned learning…</p>
    </div>
  );
}

export function StudioLearningError({ message, onRetry }: { message: string; onRetry: () => void }) {
  return (
    <section className={styles.notice} role="alert">
      <HelpCircle aria-hidden="true" />
      <div><h2>We could not load your Studio learning</h2><p>{message}</p></div>
      <button type="button" onClick={onRetry}>Try again</button>
    </section>
  );
}

export function StudioLearningEmpty({ title = 'No learning week is available yet' }: { title?: string }) {
  return (
    <section className={styles.empty}>
      <Layers3 aria-hidden="true" />
      <h2>{title}</h2>
      <p>Your assigned learning will appear here when it is available in your Training Plan.</p>
    </section>
  );
}

export function StudioWeekHero({
  programme,
  moduleTitle,
  week,
  action,
  headingLevel = 'h1',
}: {
  programme: string;
  moduleTitle: string;
  week: CanonicalWeek;
  action?: { label: string; to: string };
  headingLevel?: 'h1' | 'h2';
}) {
  const percent = Math.max(0, Math.min(100, week.progress));
  const Heading = headingLevel;
  return (
    <section className={styles.hero} aria-labelledby="studio-week-title">
      <div className={styles.heroCopy}>
        <p className={styles.eyebrow}>{week.status === 'current' ? 'Current learning week' : 'Learning week'}</p>
        <Heading id="studio-week-title">{week.title}</Heading>
        <p className={styles.context}>{moduleTitle}{programme && programme !== moduleTitle ? ` · ${programme}` : ''}</p>
        <p className={styles.dates}><Clock3 aria-hidden="true" />{formatStudioWeekRange(week.startDate, week.endDate)}</p>
      </div>
      <div className={styles.heroProgress}>
        <div className={styles.progressLabel}>
          <span>Weekly progress</span>
          <strong>{week.completedActivities} of {week.totalActivities} complete</strong>
        </div>
        <div className={styles.progressTrack} role="progressbar" aria-label="Weekly progress"
          aria-valuemin={0} aria-valuemax={100} aria-valuenow={percent}>
          <span style={{ '--studio-progress': `${percent}%` } as CSSProperties} />
        </div>
        <span className={styles.progressPercent}>{percent}%</span>
        {action && <Link className={styles.primaryAction} to={action.to}>{action.label}<ArrowRight aria-hidden="true" /></Link>}
      </div>
    </section>
  );
}

export function StudioWeekContent({ selected }: { selected: CanonicalSelectedWeek }) {
  const introduction = selected.introduction?.trim() ?? '';
  const outcomes = (selected.learningOutcomes ?? []).map(outcome => outcome.trim()).filter(Boolean);
  if (!introduction && !outcomes.length) return null;
  return (
    <section className={styles.weekContent} aria-labelledby="studio-week-content-title">
      <div className={styles.sectionHeading}>
        <div><p>Week content</p><h2 id="studio-week-content-title">Start here</h2></div>
      </div>
      <div className={styles.weekContentGrid}>
        {introduction && <div className={styles.weekIntroduction}><BookOpen aria-hidden="true" /><div><h3>Week introduction</h3><p>{introduction}</p></div></div>}
        {!!outcomes.length && (
          <div className={styles.weekOutcomes}>
            <h3>Learning outcomes</h3>
            <ul>{outcomes.map(outcome => <li key={outcome}><Check aria-hidden="true" /><span>{outcome}</span></li>)}</ul>
          </div>
        )}
      </div>
    </section>
  );
}

export function StudioPointCards({
  week,
  selected,
  points,
  pointsError,
  identity,
  detail = false,
}: {
  week: CanonicalWeek;
  selected: CanonicalSelectedWeek;
  points: WebPointPlan | null;
  pointsError?: string;
  identity: StudioLearnerIdentity;
  detail?: boolean;
}) {
  const groups = studioWeekGroups(week, selected, pointsError ? null : points);
  const weekHref = studioWeekHref(week);

  return (
    <section className={styles.pointsSection} aria-labelledby="studio-points-title">
      <div className={styles.sectionHeading}>
        <div><p>Week overview</p><h2 id="studio-points-title">Your learning points</h2></div>
        <span>{selected.activities.length} assigned {selected.activities.length === 1 ? 'activity' : 'activities'}</span>
      </div>
      {pointsError && (
        <p className={styles.inlineNotice} role="status">
          Point grouping is temporarily unavailable. All assigned activities are still shown below.
        </p>
      )}
      {!groups.length ? <StudioLearningEmpty title="No activities are assigned to this week" /> : (
        <div className={detail ? styles.pointDetails : styles.pointGrid}>
          {groups.map((group, index) => {
            const pointId = group.point?.id ?? 'ungrouped';
            const heading = group.point?.title ?? 'Other assigned activities';
            const complete = group.activities.filter(activity => activity.status === 'completed').length;
            return (
              <article className={styles.pointCard} key={pointId} id={`point-${pointId}`}>
                <div className={styles.pointHeader}>
                  <span className={styles.pointNumber}>{group.point ? String(index + 1).padStart(2, '0') : '＋'}</span>
                  <div><p>{group.point ? `Learning point ${String(index + 1).padStart(2, '0')}` : 'Assigned learning'}</p><h3>{heading}</h3></div>
                  <span className={styles.pointCount}>{complete}/{group.activities.length} complete</span>
                </div>
                {detail ? (
                  <StudioActivityList activities={group.activities} identity={identity} weekTitle={week.title} />
                ) : (
                  <>
                    <ul className={styles.activityPreview}>
                      {group.activities.slice(0, 3).map(activity => (
                        <li key={activity.id}><StatusIcon status={activity.status} /><span>{activity.title}</span><small>{studioStatusLabel(activity.status)}</small></li>
                      ))}
                    </ul>
                    <Link className={styles.pointAction} to={group.point ? studioPointHref(week, pointId) : `${weekHref}#point-${pointId}`}>
                      View {group.point ? 'learning point' : 'activities'}<ArrowRight aria-hidden="true" />
                    </Link>
                  </>
                )}
              </article>
            );
          })}
        </div>
      )}
    </section>
  );
}

export function StudioActivityList({
  activities,
  identity,
  weekTitle,
}: {
  activities: CanonicalSelectedWeek['activities'];
  identity: StudioLearnerIdentity;
  weekTitle: string;
}) {
  return (
    <ul className={styles.activityList}>
      {activities.map(activity => (
        <StudioActivityRow key={activity.id} activity={activity} identity={identity} weekTitle={weekTitle} />
      ))}
    </ul>
  );
}

export function StudioActivityRow({
  activity,
  identity,
  weekTitle,
}: {
  activity: CanonicalSelectedWeek['activities'][number];
  identity: StudioLearnerIdentity;
  weekTitle: string;
}) {
  const href = studioActivityHref(identity.kind, identity.id, activity, weekTitle);
  const Icon = activity.isQuiz ? FileText : activity.type === 'video' ? Play : BookOpen;
  const body = (
    <>
      <span className={styles.activityIcon}><Icon aria-hidden="true" /></span>
      <span className={styles.activityCopy}>
        <small>{studioActivityType(activity.type, activity.isQuiz)}</small>
        <strong>{activity.title}</strong>
      </span>
      <span className={styles.activityStatus} data-status={activity.status}><StatusIcon status={activity.status} />{studioStatusLabel(activity.status)}</span>
      <span className={styles.activityAction}>{href ? <>Open in Tab View (new tab)<ArrowRight aria-hidden="true" /></> : 'Not available'}</span>
    </>
  );
  return <li>{href ? <Link to={href} target="_blank" rel="noopener noreferrer"
    aria-label={`Open ${activity.title} in Tab View (opens in a new tab)`}>{body}</Link> : <div>{body}</div>}</li>;
}

function StatusIcon({ status }: { status: CanonicalSelectedWeek['activities'][number]['status'] }) {
  return status === 'completed' ? <Check aria-hidden="true" /> : <Circle aria-hidden="true" />;
}
