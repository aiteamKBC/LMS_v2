import { StudioRequiredBadge } from '../shared/StudioRequiredBadge';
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
import type { StudioLearnerIdentity } from './useStudioLearning';
import {
  formatStudioWeekRange,
  studioActivityHref,
  studioActivityType,
  studioStatusLabel,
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
  compact = false,
}: {
  programme: string;
  moduleTitle: string;
  week: CanonicalWeek;
  action?: { label: string; to: string };
  headingLevel?: 'h1' | 'h2';
  compact?: boolean;
}) {
  const percent = Math.max(0, Math.min(100, week.progress));
  const Heading = headingLevel;
  return (
    <section className={[styles.hero, compact ? styles.heroCompact : ''].filter(Boolean).join(' ')} aria-labelledby="studio-week-title">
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
        <strong>{activity.title}</strong><StudioRequiredBadge hours={activity.expectedHours} />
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
