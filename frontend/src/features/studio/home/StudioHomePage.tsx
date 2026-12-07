import { ArrowRight, BookOpen, CalendarDays, Check, Circle, Headphones, Layers3 } from 'lucide-react';
import { Link } from 'react-router-dom';
import type { CanonicalSelectedWeek, CanonicalWeek } from '@/api/weeklyLearning';
import type { UpcomingSchedule } from '@/api/learnerOverview';
import type { WebPointPlan } from '@/api/webWeekPoints';
import { StudioPageHeader } from '../shared/StudioPageHeader';
import {
  StudioLearningEmpty,
  StudioLearningError,
  StudioLearningLoading,
  StudioWeekHero,
} from '../learning/StudioLearning';
import {
  studioActivityHref,
  studioPointHref,
  studioWeekGroups,
  studioSelectedWeek,
  studioWeekHref,
} from '../learning/model';
import type { StudioLearnerIdentity } from '../learning/useStudioLearning';
import { formatStudioUpcomingDate, studioContinueState, studioHomeResources, studioUpcomingType } from './model';
import { useStudioHome } from './useStudioHome';
import styles from './studioHome.module.css';

function firstName(displayName: string | null | undefined): string | null {
  return displayName?.trim().split(/\s+/)[0] || null;
}

export default function StudioHomePage() {
  const { identity, summary, weekly, points, upcoming } = useStudioHome();
  const learnerName = firstName(summary.real?.name);
  const retry = () => {
    summary.refresh();
    weekly.refresh();
    points.refresh();
    upcoming.refresh();
  };

  if (!identity) {
    return <StudioLearningError message="We could not verify the learner linked to this account." onRetry={retry} />;
  }
  if ((summary.loading && !summary.real) || (weekly.loading && !weekly.real)) return <StudioLearningLoading />;
  if (summary.loadError || weekly.loadError) {
    return <StudioLearningError message={summary.loadError || weekly.loadError || 'Please try again.'} onRetry={retry} />;
  }

  const plan = weekly.real;
  const week = studioSelectedWeek(plan);
  const selected = plan?.selectedWeek ?? null;
  const moduleTitle = plan?.modules.find(module => module.id === week?.moduleId)?.title ?? '';

  return (
    <div className={styles.home}>
      <StudioPageHeader
        eyebrow="Transformation Studio"
        title={learnerName ? `Welcome back, ${learnerName}.` : 'Welcome to Transformation Studio.'}
        description={summary.real?.programme || 'Your focused Kent Business College learning workspace.'}
      />

      {!plan || !week || !selected ? <StudioLearningEmpty /> : (
        <>
          <StudioWeekHero
            programme={summary.real?.programme ?? ''}
            moduleTitle={moduleTitle}
            week={week}
            headingLevel="h2"
          />

          <div className={styles.homeGrid}>
            <div className={styles.learningColumn}>
              <WeekIntroduction introduction={selected.introduction} />
              <ResourceStrip selected={selected} identity={identity} week={week} />
              <HomePoints week={week} selected={selected} points={points.data}
                pointsError={points.error} pointsLoading={points.loading} />
            </div>

            <aside className={styles.sideColumn} aria-label="Current learning summary">
              <ContinueLearning week={week} />
              <UpcomingLearning upcoming={upcoming} />
            </aside>
          </div>

          <AssignedModules modules={plan.modules} currentModuleId={week.moduleId} />
        </>
      )}
    </div>
  );
}

function WeekIntroduction({ introduction }: { introduction?: string }) {
  const text = introduction?.trim();
  if (!text) return null;
  return (
    <section className={styles.introduction} aria-labelledby="studio-home-introduction-title">
      <span><BookOpen aria-hidden="true" /></span>
      <div><p>Current week</p><h2 id="studio-home-introduction-title">Week introduction</h2><p>{text}</p></div>
    </section>
  );
}

function ResourceStrip({ selected, identity, week }: {
  selected: CanonicalSelectedWeek;
  identity: StudioLearnerIdentity;
  week: CanonicalWeek;
}) {
  const resources = studioHomeResources(selected);
  if (!resources.length) return null;
  return (
    <section className={styles.resources} aria-labelledby="studio-home-resources-title">
      <div className={styles.sectionHeading}>
        <div><p>Week essentials</p><h2 id="studio-home-resources-title">Reading and audio</h2></div>
        <span>{resources.length} {resources.length === 1 ? 'resource' : 'resources'}</span>
      </div>
      <div className={styles.resourceGrid}>
        {resources.map(resource => {
          const href = studioActivityHref(identity.kind, identity.id, resource, week.title);
          const Icon = resource.typeLabel === 'Reading' ? BookOpen : Headphones;
          return href && (
            <Link key={resource.id} to={href} target="_blank" rel="noopener noreferrer"
              aria-label={`Open ${resource.title} in Tab View (opens in a new tab)`}>
              <span><Icon aria-hidden="true" /></span>
              <div><small>{resource.typeLabel}</small><strong>{resource.title}</strong></div>
              <ArrowRight aria-hidden="true" />
            </Link>
          );
        })}
      </div>
    </section>
  );
}

function HomePoints({ week, selected, points, pointsError, pointsLoading }: {
  week: CanonicalWeek;
  selected: CanonicalSelectedWeek;
  points: WebPointPlan | null;
  pointsError: string;
  pointsLoading: boolean;
}) {
  const groups = studioWeekGroups(week, selected, pointsError ? null : points);
  return (
    <section className={styles.points} aria-labelledby="studio-home-points-title">
      <div className={styles.sectionHeading}>
        <div><p>Current week</p><h2 id="studio-home-points-title">Your learning points</h2></div>
        <span>{selected.activities.length} assigned {selected.activities.length === 1 ? 'activity' : 'activities'}</span>
      </div>
      {pointsError && <p className={styles.inlineNotice} role="status">Point grouping is temporarily unavailable. Your assigned activities remain available.</p>}
      {pointsLoading && !points ? (
        <div className={styles.pointLoading} role="status">Loading learning points…</div>
      ) : groups.length ? (
        <ol className={styles.pointList}>
          {groups.map((group, index) => {
            const complete = group.activities.filter(activity => activity.status === 'completed').length;
            const completed = group.activities.length > 0 && complete === group.activities.length;
            const started = complete > 0 || group.activities.some(activity => activity.status === 'in-progress');
            const status = completed ? 'Completed' : started ? 'In progress' : 'Not started';
            const pointId = group.point?.id ?? 'ungrouped';
            const href = group.point ? studioPointHref(week, pointId) : `${studioWeekHref(week)}#point-${pointId}`;
            return (
              <li key={pointId}>
                <Link to={href} aria-label={`Open ${group.point?.title ?? 'other assigned activities'}`}>
                  <span className={styles.pointNumber}>{group.point ? String(index + 1).padStart(2, '0') : '+'}</span>
                  <span className={styles.pointCopy}>
                    <small>{group.point ? 'Learning point' : 'Assigned learning'}</small>
                    <strong>{group.point?.title ?? 'Other assigned activities'}</strong>
                    <em>{group.activities.length} {group.activities.length === 1 ? 'activity' : 'activities'}</em>
                  </span>
                  <span className={styles.pointStatus} data-status={status.toLowerCase().replace(' ', '-')}>
                    {completed ? <Check aria-hidden="true" /> : <Circle aria-hidden="true" />}{status}
                  </span>
                  <ArrowRight className={styles.pointArrow} aria-hidden="true" />
                </Link>
              </li>
            );
          })}
        </ol>
      ) : <StudioLearningEmpty title="No activities are assigned to this week" />}
    </section>
  );
}

function ContinueLearning({ week }: { week: CanonicalWeek }) {
  const state = studioContinueState(week);
  return (
    <section className={styles.continueCard} aria-labelledby="studio-continue-title">
      <p>Continue Learning</p>
      <h2 id="studio-continue-title">{state.label}</h2>
      <span>{state.message}</span>
      <strong>{week.completedActivities} of {week.totalActivities} complete</strong>
      <Link to={studioWeekHref(week)}>{state.label}<ArrowRight aria-hidden="true" /></Link>
    </section>
  );
}

function UpcomingLearning({ upcoming }: {
  upcoming: { data: UpcomingSchedule | null; loading: boolean; error: string; refresh: () => void };
}) {
  if (!upcoming.loading && !upcoming.error && !upcoming.data?.events.length) return null;
  return (
    <section className={styles.upcoming} aria-labelledby="studio-upcoming-title">
      <div className={styles.upcomingHeading}>
        <div><p>Coming up</p><h2 id="studio-upcoming-title">Upcoming learning</h2></div>
        <CalendarDays aria-hidden="true" />
      </div>
      {upcoming.loading && !upcoming.data ? (
        <div className={styles.upcomingLoading} role="status"><span /><span /><span />Loading upcoming learning…</div>
      ) : upcoming.error && !upcoming.data ? (
        <div className={styles.upcomingError} role="alert">Some upcoming learning could not be loaded.<button type="button" onClick={upcoming.refresh}>Try again</button></div>
      ) : (
        <ul>{upcoming.data?.events.map(event => (
          <li key={`${event.type}:${event.id}`}>
            <span>{event.type === 'session' ? <CalendarDays aria-hidden="true" /> : <BookOpen aria-hidden="true" />}</span>
            <div><strong>{event.title}</strong><small>{studioUpcomingType(event)} · {formatStudioUpcomingDate(event.date)}</small></div>
          </li>
        ))}</ul>
      )}
      {upcoming.data?.events.length ? <Link to="/studio/calendar">Open Studio calendar<ArrowRight aria-hidden="true" /></Link> : null}
    </section>
  );
}

function AssignedModules({ modules, currentModuleId }: {
  modules: { id: string; title: string }[];
  currentModuleId: string;
}) {
  return (
    <section className={styles.modules} aria-labelledby="studio-modules-title">
      <div className={styles.sectionHeading}>
        <div><p>Your programme</p><h2 id="studio-modules-title">Assigned modules</h2></div>
        <span>{modules.length} {modules.length === 1 ? 'module' : 'modules'}</span>
      </div>
      <ul>{modules.map(module => (
        <li key={module.id} data-current={module.id === currentModuleId || undefined}>
          <span>{module.id === currentModuleId ? <Layers3 aria-hidden="true" /> : <BookOpen aria-hidden="true" />}</span>
          <div><strong>{module.title}</strong>{module.id === currentModuleId && <small>Current module</small>}</div>
        </li>
      ))}</ul>
    </section>
  );
}
