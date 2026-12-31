import { StudioRequiredBadge } from '../shared/StudioRequiredBadge';
import { ArrowLeft, ArrowRight, BookOpen, CalendarDays, Check, Clock3, Headphones, Music2 } from 'lucide-react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { lazy, Suspense, useEffect, useRef, useState } from 'react';
import type { CanonicalSelectedWeek, CanonicalWeek, WeeklyLearningResponse } from '@/api/weeklyLearning';
import { studentWeekId } from '@/api/weeklyLearning';
import { fetchStudioHome } from './studioHomeRead';
import type { WebPointPlan } from '@/api/webWeekPoints';
import { StudioLearningEmpty, StudioLearningError, StudioLearningLoading } from '../learning/StudioLearning';
import { adjacentStudioWeeks, formatStudioWeekRange, studioActivityStudioHref, studioPointHref, studioSelectedWeek, studioWeekHref } from '../learning/model';
import type { StudioLearnerIdentity } from '../learning/useStudioLearning';
import { useStudioHome } from './useStudioHome';
import styles from './studioHome.module.css';
import { partitionHomeResources } from './weeklyResources';
import { pointTopicTitle } from '../week/presentation';
import { StudioWeekLiveSession } from './StudioWeekLiveSession';
import { assignedWeeklyPoster } from './weeklyPoster';

const StudioWeeklyPoster = lazy(() => import('./StudioWeeklyPoster'));

const weekNavigationCard = 'group !flex min-h-24 min-w-0 !items-center !gap-4 rounded-2xl border border-[var(--studio-border-strong)] bg-[var(--studio-surface)] p-4 text-[var(--studio-text)] shadow-sm transition-colors hover:border-[var(--studio-accent-strong)] hover:bg-[var(--studio-accent-surface)] focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-[var(--studio-focus)] sm:p-5';

export default function StudioHomePage() {
  const { moduleId, weekId } = useParams<{ moduleId?: string; weekId?: string }>();
  // The route identity resets hook-owned state before an explicit week changes.
  return <StudioWeekRoute key={`${moduleId ?? ''}:${weekId ?? ''}`} />;
}

function StudioWeekRoute() {
  const { moduleId, weekId } = useParams<{ moduleId?: string; weekId?: string }>();
  const { identity, weekly, points } = useStudioHome();
  const retry = () => { weekly.refresh(); points.refresh(); };
  if (!identity) return <StudioLearningError message="We could not verify the learner linked to this account." onRetry={retry} />;
  if (weekly.loading && !weekly.real) return <StudioLearningLoading />;
  if (weekly.loadError) {
    return <StudioLearningError message={weekly.loadError} onRetry={retry} />;
  }
  if (!weekly.real) return <StudioLearningEmpty />;
  const selected = studioSelectedWeek(weekly.real);
  if (weekId && (!selected || selected.moduleId !== moduleId || (studentWeekId(selected) !== weekId && selected.id !== weekId))) {
    return <StudioLearningEmpty title="This assigned week is not available" />;
  }
  // Remount selection state at the identity boundary; never retain another learner's module.
  return <HomeWeek key={`${identity.kind}:${identity.id}`} identity={identity} plan={weekly.real} points={points} />;
}

function HomeWeek({ identity, plan, points }: {
  identity: StudioLearnerIdentity;
  plan: WeeklyLearningResponse;
  points: ReturnType<typeof useStudioHome>['points'];
}) {
  const navigate = useNavigate();
  const { weekId } = useParams<{ weekId?: string }>();
  const [selection, setSelection] = useState<WeeklyLearningResponse | null>(null);
  const [pending, setPending] = useState('');
  const [error, setError] = useState('');
  const request = useRef(0);
  useEffect(() => () => { request.current += 1; }, []);
  const active = selection ?? plan;
  const week = studioSelectedWeek(active);
  const selected = active.selectedWeek;

  async function chooseModule(moduleId: string) {
    const sequence = ++request.current;
    setPending(moduleId); setError('');
    try {
      const next = await fetchStudioHome(identity.kind, identity.id, { moduleId, moduleNavigation: true, preferCurrent: true });
      if (sequence !== request.current) return;
      if (studioSelectedWeek(next)?.moduleId !== moduleId) {
        setError('No learning week is available for this module yet.');
        return;
      }
      setSelection(next);
      const selectedWeek = studioSelectedWeek(next);
      if (weekId && selectedWeek) navigate(studioWeekHref(selectedWeek));
    } catch (failure) {
      if (sequence === request.current) setError(failure instanceof Error ? failure.message : 'This module could not be loaded. Please try again.');
    } finally { if (sequence === request.current) setPending(''); }
  }

  if (!week || !selected) return <StudioLearningEmpty />;
  const moduleTitle = plan.modules.find(module => module.id === week.moduleId)?.title ?? '';
  const progress = Math.max(0, Math.min(100, week.progress));
  const outcomes = selected.learningOutcomes?.map(outcome => outcome.trim()).filter(Boolean) ?? [];
  const adjacent = adjacentStudioWeeks(active.weeks, week.moduleId, studentWeekId(week));
  const poster = assignedWeeklyPoster(selected);

  return (
    <div className={styles.home}>
      <section className={styles.weekHero} aria-labelledby="studio-home-week-title" aria-busy={Boolean(pending)}>
        <div className={poster ? 'grid items-center gap-6 lg:grid-cols-[minmax(0,1fr)_minmax(14rem,32%)]' : ''}>
        <div className="min-w-0">
        <div className={styles.weekHeading}>
          <div>
            <p className={styles.eyebrow}>{week.status === 'current' ? 'Current week' : 'Learning week'}</p>
            <h1 id="studio-home-week-title">{week.title}</h1>
            <p className={styles.moduleTitle}>{moduleTitle}</p>
            {!poster && selected.liveSession && <StudioWeekLiveSession key={`${identity.kind}:${identity.id}:${week.id}:${selected.liveSession.id}`} week={week} session={selected.liveSession} identity={identity} />}
          </div>
          <div className="flex w-full shrink-0 flex-col gap-3 sm:w-auto sm:min-w-60">
            <span className={styles.date}><CalendarDays aria-hidden="true" />{formatStudioWeekRange(week.startDate, week.endDate)}</span>
            <section aria-label="Weekly learning hours" className="rounded-xl border border-[var(--studio-border-strong)] bg-[var(--studio-surface)] p-4">
              <div className="mb-2 flex items-center gap-2 text-xs font-semibold text-[var(--studio-accent-ink)]"><Clock3 size={16} aria-hidden="true" />Weekly learning hours</div>
              <div className="flex items-baseline gap-2 tabular-nums">
                <strong className="text-2xl font-semibold text-[var(--studio-accent-ink)]">{selected.summary.otjhHours == null ? '—' : selected.summary.otjhHours.toLocaleString('en-GB', { maximumFractionDigits: 2 })}</strong>
                <span className="text-sm text-[var(--studio-text-muted)]">/ {selected.summary.plannedOtjhHours.toLocaleString('en-GB', { maximumFractionDigits: 2 })} hrs</span>
              </div>
              <p className="!mt-1 text-xs text-[var(--studio-text-muted)]">{selected.summary.otjhHours == null ? 'Achieved hours unavailable' : 'Achieved / planned for this week'}</p>
              {selected.summary.untimedActivities > 0 && <p className="!mt-2 max-w-64 text-xs text-[var(--studio-text-muted)]">Some activities have no planned duration.</p>}
            </section>
          </div>
        </div>
        {poster && selected.liveSession && <StudioWeekLiveSession key={`${identity.kind}:${identity.id}:${week.id}:${selected.liveSession.id}`} week={week} session={selected.liveSession} identity={identity} />}
        <div className={styles.progress}>
          <span>Weekly progress</span>
          <progress aria-label="Weekly progress" max={100} value={progress} />
          <strong>{progress}%</strong>
          <small>{week.completedActivities} of {week.totalActivities} activities complete</small>
        </div>
        </div>
        {poster && <Suspense fallback={null}><StudioWeeklyPoster key={`${identity.kind}:${identity.id}:${week.id}:${poster.componentId}:${poster.url}:${poster.version}`}
          poster={poster} scope={`${identity.kind}:${identity.id}:${week.moduleId}:${week.id}:${poster.componentId}`} /></Suspense>}
        </div>
      </section>

      <nav className={styles.moduleNavigation} aria-label="Learning modules">
        <label><span>Module</span><select aria-label="Choose a module" value={pending || week.moduleId} disabled={Boolean(pending)} onChange={event => { void chooseModule(event.target.value); }}>
          {plan.modules.map(module => <option key={module.id} value={module.id}>{module.title}</option>)}
        </select></label>
        <label><span>Week</span><select aria-label="Choose a week" value={studentWeekId(week)} disabled={Boolean(pending)} onChange={event => {
          const next = active.weeks.find(candidate => candidate.moduleId === week.moduleId && studentWeekId(candidate) === event.target.value);
          if (next) navigate(studioWeekHref(next));
        }}>
          {active.weeks.filter(candidate => candidate.moduleId === week.moduleId).map(candidate => <option key={candidate.id} value={studentWeekId(candidate)}>{candidate.title}</option>)}
        </select></label>
        {pending && <span role="status">Loading module…</span>}
        {error && <p role="alert">{error}</p>}
      </nav>

      <div className={styles.weekContent}>
        <section aria-labelledby="studio-home-introduction-title">
          <p className={styles.eyebrow}>Explore this week</p>
          <h2 id="studio-home-introduction-title">Week introduction</h2>
          <p className={styles.introduction}>{selected.introduction?.trim() || 'A week introduction is not available yet.'}</p>
        </section>
        <section className={styles.outcomes} aria-labelledby="studio-home-outcomes-title">
          <h2 id="studio-home-outcomes-title">Learning outcomes</h2>
          {outcomes.length ? <ul>{outcomes.map((outcome, index) => <li key={`${index}:${outcome}`}><Check aria-hidden="true" /><span>{outcome}</span></li>)}</ul>
            : <p>Learning outcomes are not available for this week yet.</p>}
        </section>
      </div>

      <WeeklyResources week={week} selected={selected} points={points.data} pending={points.loading && !points.data} error={points.error} />
      <HomePoints week={week} selected={selected} points={points.data} pointsError={points.error} pointsLoading={points.loading} retry={points.refresh} />
      <nav className="mt-8 grid grid-cols-1 gap-3 border-t border-[var(--studio-border)] pt-5 sm:grid-cols-2 sm:gap-4" aria-label="Learning week navigation">
        {adjacent.previous ? <Link className={weekNavigationCard} to={studioWeekHref(adjacent.previous)} aria-label={`Previous week: ${adjacent.previous.title}`}>
          <span className="grid h-10 w-10 shrink-0 place-items-center rounded-full bg-[var(--studio-accent-surface)] text-[var(--studio-accent-ink)] group-hover:bg-[var(--studio-surface)]"><ArrowLeft size={20} aria-hidden="true" /></span>
          <span className="min-w-0 flex-1"><span className="block text-xs font-semibold tracking-wide text-[var(--studio-accent-ink)]">Previous week</span><strong className="mt-1 block break-words text-base font-semibold leading-snug sm:text-lg">{adjacent.previous.title}</strong></span>
        </Link> : <span className="hidden sm:block" aria-hidden="true" />}
        {adjacent.next && <Link className={`${weekNavigationCard} text-right`} to={studioWeekHref(adjacent.next)} aria-label={`Next week: ${adjacent.next.title}`}>
          <span className="min-w-0 flex-1"><span className="block text-xs font-semibold tracking-wide text-[var(--studio-accent-ink)]">Next week</span><strong className="mt-1 block break-words text-base font-semibold leading-snug sm:text-lg">{adjacent.next.title}</strong></span>
          <span className="grid h-10 w-10 shrink-0 place-items-center rounded-full bg-[var(--studio-accent-surface)] text-[var(--studio-accent-ink)] group-hover:bg-[var(--studio-surface)]"><ArrowRight size={20} aria-hidden="true" /></span>
        </Link>}
      </nav>
    </div>
  );
}

function WeeklyResources({ week, selected, points, pending, error }: {
  week: CanonicalWeek; selected: CanonicalSelectedWeek; points: WebPointPlan | null; pending: boolean; error: string;
}) {
  const { resources } = partitionHomeResources(week, selected, points);
  return (
    <section className={styles.resources} aria-labelledby="studio-home-resources-title">
      <div className={styles.sectionHeading}><h2 id="studio-home-resources-title">Week essentials</h2><p>Listen, read and explore</p></div>
      <div className="grid grid-cols-1 gap-3 min-[760px]:grid-cols-2 xl:grid-cols-3">
        {[
          { role: 'song' as const, title: 'Song of the Week', Icon: Music2, action: 'Play' },
          { role: 'podcast' as const, title: 'Podcast of the Week', Icon: Headphones, action: 'Listen' },
          { role: 'chapter_reading' as const, title: 'Book Chapter', Icon: BookOpen, action: 'Read' },
        ].map(({ role, title, Icon, action }) => (
          <section key={title} data-studio-tone={role === 'chapter_reading' ? 'reading' : 'audio'} className={`${styles.resourceCard} flex h-full min-w-0 flex-col gap-4 rounded-xl border border-[var(--studio-border)] bg-[var(--studio-surface)] p-4`} aria-label={title}>
            <div className="flex items-start gap-3"><span className={styles.resourceIcon}><Icon aria-hidden="true" /></span><h3>{title}</h3></div>
            <div className="flex min-w-0 flex-1 flex-col">{pending ? <p role="status">Loading weekly resources…</p>
              : error ? <p>Weekly resource grouping could not be verified. Please retry Learning Points below.</p>
              : resources[role].length ? resources[role].map(resource => <div key={resource.id} className={`${styles.resourceItem} flex flex-1 flex-col gap-4`}>
                <p>{resource.title}</p><StudioRequiredBadge hours={resource.expectedHours} />
                {resource.contentAvailable ? <Link className="mt-auto !flex w-full items-center !justify-between gap-3 rounded-lg px-3 py-2 text-xs font-semibold" to={studioActivityStudioHref(week, resource.id)} aria-label={`${action}: ${resource.title}`}>{action}<ArrowRight className="h-4 w-4 shrink-0" aria-hidden="true" /></Link>
                  : <span>Content unavailable</span>}
              </div>) : <p>No resource is mapped to this weekly section yet.</p>}</div>
          </section>
        ))}
      </div>
    </section>
  );
}

function HomePoints({ week, selected, points, pointsError, pointsLoading, retry }: {
  week: CanonicalWeek; selected: CanonicalSelectedWeek; points: WebPointPlan | null;
  pointsError: string; pointsLoading: boolean; retry: () => void;
}) {
  const partition = partitionHomeResources(week, selected, pointsError ? null : points);
  const groups = partition.groups;
  const ungrouped = pointsError ? [...partition.other, ...Object.values(partition.resources).flat(),
    ...partition.caseStudies.flatMap(group => group.activities)] : partition.other;
  return (
    <><section className={styles.points} aria-labelledby="studio-home-points-title">
      <div className={styles.sectionHeading}><h2 id="studio-home-points-title">This week's Learning Points</h2><p>{groups.length} {groups.length === 1 ? 'point' : 'points'}</p></div>
      {pointsError && <div className={styles.notice} role="alert">Learning Points could not be loaded. <button type="button" onClick={retry}>Try again</button></div>}
      {pointsLoading && !points ? <p role="status">Loading learning points…</p> : <>
        {groups.length ? <ol className="m-0 grid list-none grid-cols-1 gap-3 p-0 min-[760px]:grid-cols-2 xl:grid-cols-3">{groups.map((group, index) => {
          const complete = group.activities.filter(activity => activity.status === 'completed').length;
          const title = pointTopicTitle(group);
          return group.point && <li key={group.point.id}><Link className="flex h-full flex-col gap-4 rounded-xl border border-[var(--studio-border)] bg-[var(--studio-surface)] p-4 hover:border-[var(--studio-border-strong)]" to={studioPointHref(week, group.point.id)} aria-label={`Open ${title}`}>
            <span className="flex items-start gap-3"><span className={styles.pointNumber}>{String(index + 1).padStart(2, '0')}</span>
              <span className={styles.pointCopy}><strong>{title}</strong><small>{group.activities.length} {group.activities.length === 1 ? 'activity' : 'activities'}</small></span></span>
            <span className="mt-auto text-xs text-[var(--studio-text-muted)]">{complete}/{group.activities.length} activities complete</span>
            <span className="flex items-center justify-between rounded-lg bg-[var(--studio-accent-surface)] px-3 py-2 text-xs font-semibold">Open Point<ArrowRight className="h-4 w-4" aria-hidden="true" /></span>
          </Link></li>;
        })}</ol> : !pointsError && <div className={styles.empty} role="status"><BookOpen aria-hidden="true" /><div><strong>No authored Learning Points this week</strong><p>Your assigned Points will appear here when available.</p></div></div>}
      </>}
    </section>
    {!pointsError && partition.caseStudies.length > 0 && <section className="mt-7 rounded-xl border border-[var(--studio-border)] bg-[var(--studio-surface)] p-5" aria-labelledby="studio-week-case-title">
      <h2 id="studio-week-case-title">Weekly Case Study</h2>
      <p className="mt-2 text-sm text-[var(--studio-text-muted)]">Apply this week's learning to the assigned case.</p>
      <ul className="mt-4 grid list-none gap-3 p-0">{partition.caseStudies.flatMap(group => group.activities).map(activity => <li key={activity.id}>
        {activity.contentAvailable ? <Link className="flex items-center justify-between gap-3 text-sm underline" to={studioActivityStudioHref(week, activity.id)}>{activity.title}<ArrowRight className="h-4 w-4 shrink-0" aria-hidden="true" /></Link>
          : <span className="text-sm">{activity.title} — content unavailable</span>}<StudioRequiredBadge hours={activity.expectedHours} />
      </li>)}</ul>
    </section>}
    {!(pointsLoading && !points) && !!ungrouped.length && <details className={styles.otherActivities}><summary>{ungrouped.length} other assigned {ungrouped.length === 1 ? 'activity' : 'activities'}</summary>
          <p>{pointsError ? 'Point grouping is temporarily unavailable. Your assigned activities remain accessible.' : 'These activities are not currently grouped into a Learning Point.'}</p>
          <ul>{ungrouped.map(activity => <li key={activity.id}>{activity.contentAvailable
            ? <Link to={studioActivityStudioHref(week, activity.id)}>{activity.title}<ArrowRight aria-hidden="true" /></Link>
            : <span>{activity.title} — content unavailable</span>}<StudioRequiredBadge hours={activity.expectedHours} /></li>)}</ul>
        </details>}
    </>
  );
}
