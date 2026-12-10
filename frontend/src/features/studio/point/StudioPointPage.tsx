import { StudioRequiredBadge } from '../shared/StudioRequiredBadge';
import { StudioActivityNavigation } from '../shared/StudioActivityNavigation';
import { ArrowLeft, ArrowRight, BookOpen, CheckCircle2, Layers3 } from 'lucide-react';
import { useRef, type ReactElement, type ReactNode, type KeyboardEvent } from 'react';
import { Link, useParams, useSearchParams } from 'react-router-dom';
import { studentWeekId } from '@/api/weeklyLearning';
import { componentContentKind } from '@/utils/learnerJourney';
import { useStudioHome } from '../home/useStudioHome';
import { partitionHomeResources } from '../home/weeklyResources';
import { pointTopicTitle } from '../week/presentation';
import { StudioLearningEmpty, StudioLearningError, StudioLearningLoading } from '../learning/StudioLearning';
import { adjacentStudioPoints, studioActivityHref, studioPointHref, studioSelectedWeek, studioWeekHref } from '../learning/model';
import type { StudioLearnerIdentity } from '../learning/useStudioLearning';
import { StudioReadingRoom, type StudioReadingNavigation } from '../reading/StudioReadingRoom';
import { StudioMediaRoom } from '../media/StudioMediaRoom';
import { StudioQuizRoom } from '../assessment/StudioQuizRoom';
import { StudioReflectionRoom } from '../assessment/StudioReflectionRoom';
import { PointOrientation } from './PointOrientation';
import { PointActivityCard } from './PointActivityCard';
import { PointActivitySidebar } from './PointActivitySidebar';
import { pointResourceTitle } from './presentation';
import { pointResources, pointTabHref, readingCompanions, type PointActivity, type PointTab } from './workspace';

const card = 'rounded-2xl border border-[var(--studio-border)] bg-[var(--studio-surface)] p-4 sm:p-5';
const pointNavigationCard = 'group !flex min-h-24 min-w-0 !items-center !gap-4 rounded-2xl border border-[var(--studio-border-strong)] bg-[var(--studio-surface)] p-4 text-[var(--studio-text)] shadow-sm transition-colors hover:border-[var(--studio-accent-strong)] hover:bg-[var(--studio-accent-surface)] focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-[var(--studio-focus)] sm:p-5';
const tabs = [{ id: 'overview', label: 'Overview' }, { id: 'reading', label: 'Reading Room' }, { id: 'activities', label: 'Activities' }] as const;

export default function StudioPointPage() {
  const { moduleId, weekId, pointId } = useParams();
  return <PointWorkspace key={`${moduleId}:${weekId}:${pointId}`} />;
}

function PointWorkspace() {
  const { moduleId, weekId, pointId, activityId } = useParams();
  const [query] = useSearchParams();
  const learning = useStudioHome();
  const identity = learning.identity;
  const retained = useRef<{ key: string; element: ReactElement } | null>(null);
  const identityKey = `${identity?.kind}:${identity?.id}:${query.toString()}:${activityId ?? ''}`;
  const pending = learning.weekly.loading && !learning.weekly.real || learning.points.loading && !learning.points.data;
  const error = learning.weekly.loadError || learning.points.error;
  const retry = () => { learning.weekly.refresh(); learning.points.refresh(); };
  if (!identity) return <StudioLearningError message="We could not verify the learner linked to this account." onRetry={retry} />;
  // Revalidation must not remount the same active resource and start a second timer.
  if (pending || error) {
    if (!error && retained.current?.key === identityKey) return <>{null}{retained.current.element}</>;
    return error ? <StudioLearningError message={error} onRetry={retry} /> : <StudioLearningLoading />;
  }
  const plan = learning.weekly.real;
  const week = plan && studioSelectedWeek(plan);
  const selected = plan?.selectedWeek;
  if (!plan || !week || !selected || week.moduleId !== moduleId || studentWeekId(week) !== weekId) return <StudioLearningEmpty title="This assigned learning point is not available" />;
  const groups = partitionHomeResources(week, selected, learning.points.data).groups;
  const index = groups.findIndex(group => group.point?.id === pointId);
  const group = groups[index];
  if (!group?.point) return <StudioLearningEmpty title="This assigned learning point is not available" />;
  const title = pointTopicTitle(group);
  const base = studioPointHref(week, group.point.id);
  const resources = pointResources(group.activities);
  const direct = activityId ? group.activities.find(item => item.id === activityId) : undefined;
  const tab: PointTab = activityId && direct ? resources.readings.some(item => item.id === activityId) ? 'reading' : 'activities'
    : query.get('tab') === 'reading' ? 'reading' : query.get('tab') === 'activities' ? 'activities' : 'overview';
  const resourceId = activityId ?? query.get('resource');
  const active = resourceId ? group.activities.find(item => item.id === resourceId) : tab === 'reading'
    ? resources.readings.find(item => !resources.guides.includes(item)) ?? resources.readings[0] : undefined;
  const validResource = !resourceId || !!active && (tab === 'reading' ? resources.readings.includes(active) : tab === 'activities' && !resources.readings.includes(active));
  const complete = group.activities.filter(item => item.status === 'completed').length;
  const adjacent = adjacentStudioPoints(groups, group.point.id);
  const key = `${identity.kind}:${identity.id}:${group.point.id}`;
  const navigation: StudioReadingNavigation = { weekHref: studioWeekHref(week), pointHref: pointTabHref(base, 'overview'), pointLabel: title, eyebrow: `Point ${String(index + 1).padStart(2, '0')} · ${tab === 'reading' ? 'Reading Room' : 'Activities'}`, completionHref: active ? studioActivityHref(identity.kind, identity.id, active, week.title) : null, embedded: true };
  const videoUrls = group.activities.filter(item => item.contentAvailable && componentContentKind(item.type) === 'video' && !item.isQuiz).flatMap(item => item.videoUrl ? [item.videoUrl] : []);
  const showActivitySidebar = active && !active.isQuiz && ['video', 'audio'].includes(componentContentKind(active.type));
  const element = <div data-studio-tone="learning" className="mx-auto max-w-[86rem] space-y-4" key={key}>
    {active && validResource && tab !== 'overview' && <StudioActivityNavigation navigation={navigation} />}
    {(!active || !validResource || tab === 'overview') && <Link className="inline-flex min-h-10 items-center gap-2 text-sm font-semibold" to={studioWeekHref(week)}><ArrowLeft size={16} aria-hidden="true" />Back to Week Overview</Link>}
    <header className="flex flex-wrap items-center gap-4 rounded-2xl border border-[var(--studio-border)] bg-[var(--studio-blue-surface)] p-5 sm:p-6">
      <span className="grid h-12 w-12 shrink-0 place-items-center rounded-xl bg-[var(--studio-surface)] text-lg font-semibold" aria-label={`Point ${index + 1}`}>{String(index + 1).padStart(2, '0')}</span>
      <div className="min-w-0 flex-1"><p className="mb-1 text-xs text-[var(--studio-text-muted)]">{plan.modules.find(module => module.id === moduleId)?.title} · {week.title}</p><h1 className="text-xl font-semibold tracking-tight sm:text-2xl">{title}</h1></div>
      <div className="w-full text-xs sm:w-44"><p className="flex justify-between gap-3"><span>{complete} of {group.activities.length} activities complete</span><strong>{Math.round(complete / (group.activities.length || 1) * 100)}%</strong></p><div role="progressbar" aria-label="Point completion" aria-valuemin={0} aria-valuemax={group.activities.length || 1} aria-valuenow={complete} className="mt-2 h-1.5 overflow-hidden rounded-full bg-[var(--studio-surface)]"><div className="h-full rounded-full bg-[var(--studio-accent-strong)]" style={{ width: `${complete / (group.activities.length || 1) * 100}%` }} /></div></div>
    </header>
    <div role="tablist" aria-label="Point workspace" className="grid grid-cols-3 gap-1 border-b border-[var(--studio-border)] pb-3 sm:flex sm:gap-3" onKeyDown={tabKeys}>
      {tabs.map(item => <Link key={item.id} id={`point-tab-${item.id}`} role="tab" aria-selected={tab === item.id} aria-controls="point-workspace-panel" tabIndex={tab === item.id ? 0 : -1}
        className={`flex min-h-11 items-center justify-center rounded-xl px-2 py-3 text-center text-sm font-semibold sm:px-6 ${tab === item.id ? 'bg-[var(--studio-accent-surface)]' : 'hover:bg-[var(--studio-surface)]'}`}
        to={pointTabHref(base, item.id)}>{item.label}</Link>)}
    </div>
    <section id="point-workspace-panel" role="tabpanel" aria-labelledby={`point-tab-${tab}`}>
      {!validResource || activityId && !direct ? <StudioLearningEmpty title="This resource is not assigned to the selected Point" />
        : tab === 'overview' ? <div className="grid gap-5 lg:grid-cols-[minmax(0,1.65fr)_minmax(16rem,1fr)]">
          <article className={card}><div className="mb-4 flex items-center gap-3"><BookOpen className="h-9 w-9 rounded-xl bg-[var(--studio-content-surface)] text-[var(--studio-content-ink)] p-2" aria-hidden="true" /><h2 className="text-lg font-semibold">Introduction and learning guidance</h2></div>
            {resources.guides.map(guide => <div key={`${key}:${guide.id}`}><StudioRequiredBadge hours={guide.expectedHours} /><PointOrientation identity={identity} guide={guide} moduleId={week.moduleId} weekId={week.weekId} videoUrls={videoUrls} /><Link className="mt-4 !inline-flex min-h-10 items-center gap-2 text-sm font-semibold underline underline-offset-4" to={pointTabHref(base, 'reading', guide.id)}>Read the original Section Guide<ArrowRight size={14} aria-hidden="true" /></Link></div>)}
          </article>
          <div className="space-y-3"><EntryCard href={pointTabHref(base, 'reading')} title="Reading Room" text={`${resources.readings.length} readings · Your notebook and reading tools`} Icon={BookOpen} /><EntryCard href={pointTabHref(base, 'activities')} title="Activities" text={`${group.activities.length - resources.readings.length} activities · Watch, listen and check your understanding`} Icon={Layers3} /></div>
        </div>
        : tab === 'reading' ? <div className="space-y-5">
          {resources.readings.length ? active && <PointRoom key={`${key}:${active.id}`} activity={active} identity={identity} title={title} navigation={navigation} companions={readingCompanions(group.activities, active.id).map(item => ({ id: item.id, title: pointResourceTitle(item, title), expectedHours: item.expectedHours }))} resourceNavigation={<nav aria-label="Point reading resources" className="mb-5">
            <ul className="flex list-none flex-wrap gap-2 p-0">{resources.readings.map(item => <li key={item.id} data-component-id={item.id}><Link title={item.title} className={`inline-flex min-h-11 items-center gap-2 rounded-lg border border-[var(--studio-border)] px-3 py-2 text-sm ${active?.id === item.id ? 'bg-[var(--studio-accent-surface)]' : 'bg-[var(--studio-surface)]'}`} aria-current={active?.id === item.id ? 'page' : undefined} to={pointTabHref(base, 'reading', item.id)}>{pointResourceTitle(item, title)}<StudioRequiredBadge hours={item.expectedHours} />{item.status === 'completed' && <CheckCircle2 size={15} aria-label="Completed" />}</Link></li>)}</ul></nav>
            } />
            : <StudioLearningEmpty title="No reading resources are assigned to this Point" />}
        </div>
        : active ? <div className={showActivitySidebar ? 'grid min-w-0 items-start gap-5 xl:grid-cols-[minmax(0,1fr)_19rem]' : 'space-y-4'}>
          <div className="min-w-0"><PointRoom key={`${key}:${active.id}`} activity={active} identity={identity} title={title} navigation={navigation} /></div>
          {showActivitySidebar && <PointActivitySidebar resources={resources} activeId={active.id} base={base} topic={title} />}
        </div>
        : <div className="space-y-6">{resources.groups.map(section => <section key={section.title} aria-label={section.title}><h2 className="mb-3 text-base font-semibold">{section.title}</h2><div className={`grid gap-3 ${section.items.every(item => !item.isQuiz && componentContentKind(item.type) === 'video') ? 'lg:grid-cols-2' : ''}`}>{section.items.map(item => <PointActivityCard key={item.id} activity={item} topic={title} href={pointTabHref(base, 'activities', item.id)} />)}</div></section>)}
          {!resources.groups.length && <StudioLearningEmpty title="No other activities are assigned to this Point" />}</div>}
    </section>
    {!group.activities.length && <StudioLearningEmpty title="No activities are assigned to this Point" />}
    <nav className="grid grid-cols-1 gap-3 border-t border-[var(--studio-border)] pt-5 sm:grid-cols-2 sm:gap-4" aria-label="Learning point navigation">
      {adjacent.previous?.point ? <Link className={pointNavigationCard} to={studioPointHref(week, adjacent.previous.point.id)} aria-label={`Previous point: ${pointTopicTitle(adjacent.previous)}`}>
        <span className="grid h-10 w-10 shrink-0 place-items-center rounded-full bg-[var(--studio-accent-surface)] text-[var(--studio-accent-ink)] group-hover:bg-[var(--studio-surface)]"><ArrowLeft size={20} aria-hidden="true" /></span>
        <span className="min-w-0 flex-1"><span className="block text-xs font-semibold tracking-wide text-[var(--studio-accent-ink)]">Previous Point</span><span className="mt-1 block break-words text-base font-semibold leading-snug sm:text-lg">{pointTopicTitle(adjacent.previous)}</span></span>
      </Link> : <span className="hidden sm:block" aria-hidden="true" />}
      {adjacent.next?.point && <Link className={`${pointNavigationCard} text-right`} to={studioPointHref(week, adjacent.next.point.id)} aria-label={`Next point: ${pointTopicTitle(adjacent.next)}`}>
        <span className="min-w-0 flex-1"><span className="block text-xs font-semibold tracking-wide text-[var(--studio-accent-ink)]">Next Point</span><span className="mt-1 block break-words text-base font-semibold leading-snug sm:text-lg">{pointTopicTitle(adjacent.next)}</span></span>
        <span className="grid h-10 w-10 shrink-0 place-items-center rounded-full bg-[var(--studio-accent-surface)] text-[var(--studio-accent-ink)] group-hover:bg-[var(--studio-surface)]"><ArrowRight size={20} aria-hidden="true" /></span>
      </Link>}
    </nav>
  </div>;
  retained.current = { key: identityKey, element };
  return <>{null}{element}</>;
}

function tabKeys(event: KeyboardEvent<HTMLDivElement>) {
  if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
  const links = [...event.currentTarget.querySelectorAll<HTMLAnchorElement>('[role="tab"]')];
  const index = links.findIndex(link => link === document.activeElement);
  const target = event.key === 'Home' ? 0 : event.key === 'End' ? links.length - 1 : (index + (event.key === 'ArrowRight' ? 1 : -1) + links.length) % links.length;
  event.preventDefault(); links[target]?.focus(); links[target]?.click();
}

function EntryCard({ href, title, text, Icon }: { href: string; title: string; text: string; Icon: typeof BookOpen }) {
  return <Link data-studio-tone={title === 'Reading Room' ? 'reading' : 'learning'} to={href} className={`${card} !flex !items-start !gap-3 hover:border-[var(--studio-border-strong)]`}><Icon className="h-10 w-10 shrink-0 rounded-xl bg-[var(--studio-content-surface)] text-[var(--studio-content-ink)] p-2" aria-hidden="true" /><div className="min-w-0"><h2 className="text-base font-semibold">{title}</h2><p className="mt-1 text-sm leading-6 text-[var(--studio-text-muted)]">{text}</p><span className="mt-2 inline-flex items-center gap-2 text-sm font-semibold">Open {title}<ArrowRight size={16} aria-hidden="true" /></span></div></Link>;
}

function PointRoom(props: Parameters<typeof PointRoomContent>[0]) {
  return <><StudioRequiredBadge hours={props.activity.expectedHours} /><PointRoomContent {...props} /></>;
}

function PointRoomContent({ activity, identity, title, navigation: workspaceNavigation, resourceNavigation, companions }: {
  activity: PointActivity; identity: StudioLearnerIdentity; title: string; navigation: StudioReadingNavigation;
  resourceNavigation?: ReactNode;
  companions?: { id: string; title: string; expectedHours?: number | null }[];
}) {
  const navigation = { ...workspaceNavigation, navigationProvidedByParent: true };
  if (!activity.contentAvailable) return <><StudioActivityNavigation navigation={navigation} />{resourceNavigation}<StudioLearningEmpty title="This assigned resource is not available" /></>;
  const props = { kind: identity.kind, learnerId: identity.id, componentId: activity.id, title: pointResourceTitle(activity, title), navigation };
  const kind = componentContentKind(activity.type);
  if (activity.isQuiz) return <StudioQuizRoom {...props} quizId={activity.quizId} />;
  if (kind === 'reading') return <StudioReadingRoom {...props} resourceNavigation={resourceNavigation} companions={companions} />;
  if (kind === 'video' || kind === 'audio') return <StudioMediaRoom {...props} />;
  if (kind === 'reflection') return <StudioReflectionRoom {...props} />;
  return <><StudioActivityNavigation navigation={navigation} /><p className={card}>This assigned {activity.type} activity has no Studio-native player yet. Its identity and completion requirement remain unchanged.</p></>;
}
