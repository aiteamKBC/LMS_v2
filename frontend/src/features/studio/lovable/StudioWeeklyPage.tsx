import { StudioLoading } from '../shared/StudioLoading';
import { useAuth } from '@/hooks/useAuth';
import { useEffect, useRef, useState } from 'react';
import { useLocation, useNavigate, useParams, useSearchParams } from 'react-router-dom';
import { ArrowUp, Briefcase, CalendarDays, CheckCircle2, Clock } from 'lucide-react';
import { studioSelectedWeek, studioWeekHref, formatStudioWeekRange } from '../learning/model';
import { partitionHomeResources } from '../home/weeklyResources';
import { assignedReadingWeekCover, assignedWeeklyPoster } from '../home/weeklyPoster';
import { StudioWeekLiveSession } from '../home/StudioWeekLiveSession';
import { matchesWeeklySession, weeklySessionIdentity } from '../home/weeklyLiveSession';
import { useReferenceStudio } from './context';
import { isReadingRoomAudio, referenceActivity, referencePoint, weekMatches, type Activity, type Point } from './model';
import { Topo } from './Art';
import { ProgressBar } from './common';
import { ReferencePoster } from './ReferencePoster';
import { StudioPageTimer } from './StudioPageTimer';
import { StudioWeeklyReadingTimer } from './StudioWeeklyReadingTimer';
import { StudioWeekCompletion } from './StudioWeekCompletion';
import { StudioWeeklyActions } from './StudioWeeklyActions';
import { canPreviewCompletedWeek, completedWeekPresentation, localCompletionPreview } from './completionPreview';
import { EssentialTile, type Resource } from './EssentialTile';
import { ActivityCard, PointSection, type ActivityHandlers } from './PointSection';
import { StudioActivityHost } from './StudioActivityHost';
import { isRiskModule, isStudioNavigationOnly } from '../week/presentation';
import { StudioGuidance, StudioGuidanceProvider } from './StudioGuidance';
import { tutorConversationActivities } from './tutorConversationMapping';
import { requiredWeekProgress } from './requiredWeekProgress';

/** URL activity selection retains week state without mounting a hidden overview. */
export default function StudioWeeklyPage() {
  const { auth } = useAuth();
  const { identity, weekly, points, moduleId, weekId, scrollPositions: scroll, pageTimes } = useReferenceStudio();
  const params = useParams<{ pointId?: string; activityId?: string }>();
  const [query] = useSearchParams();
  const navigate = useNavigate();
  const location = useLocation();
  const developmentPreview = localCompletionPreview(location.search, window.location.hostname);
  const snapshot = useRef<{ route: string; plan: typeof weekly.real } | null>(null);
  const route = `${identity?.kind ?? ''}:${identity?.id ?? ''}:${moduleId ?? ''}:${weekId ?? ''}`;
  if (weekly.real) snapshot.current = { route, plan: weekly.real };
  // A save invalidates the overview cache. Keep the active engine and its result
  // mounted during that background refresh, within this account and route only.
  const plan = weekly.real ?? (!weekly.loadError && snapshot.current?.route === route ? snapshot.current.plan : null);
  const week = plan && studioSelectedWeek(plan);
  const selected = plan?.selectedWeek;
  const presented = selected && developmentPreview ? completedWeekPresentation(selected) : selected;
  const requestedActivity = query.get('activity') || params.activityId || query.get('resource');
  const [showTop, setShowTop] = useState(false);
  const filterScope = JSON.stringify([identity?.kind, identity?.id, moduleId, weekId]);
  const [filter, setFilter] = useState({ scope: filterScope, requiredOnly: false });
  const forcedRequiredOnly = plan?.showRequiredActivitiesOnly === true;
  const requiredOnly = forcedRequiredOnly || (filter.scope === filterScope && filter.requiredOnly);
  const setRequiredOnly = (value: boolean) => setFilter({ scope: filterScope, requiredOnly: value });
  const routeReady = weekMatches(week, moduleId, weekId);
  const partition = week && presented ? partitionHomeResources(week, presented, points.data) : null;
  const legacyPoint = partition?.groups.find(g => g.point?.id === params.pointId);
  const legacyReading = params.pointId && query.get('tab') === 'reading' && !requestedActivity
    ? legacyPoint?.activities.find(a => a.type === 'reading' && a.contentAvailable) : null;
  const activeId = requestedActivity || legacyReading?.id;
  const active = !developmentPreview && routeReady && selected?.activities.find(a => a.id === activeId && !isStudioNavigationOnly(a));
  const navigationRequested = selected?.activities.some(a => a.id === activeId && isStudioNavigationOnly(a));
  const reading = active && (referenceActivity(active).type === 'reading' || isReadingRoomAudio(referenceActivity(active)));

  useEffect(() => {
    const listener = () => setShowTop(window.scrollY > 900);
    window.addEventListener('scroll', listener, { passive: true });
    return () => window.removeEventListener('scroll', listener);
  }, []);
  useEffect(() => {
    if (!week || !routeReady) return;
    if (params.pointId && points.loading && !points.data) return;
    if (params.pointId || params.activityId || query.has('tab') || query.has('resource')) {
      const next = `${studioWeekHref(week)}${developmentPreview ? '?previewCompletedWeek=1' : activeId ? `?activity=${encodeURIComponent(activeId)}` : params.pointId ? `#${encodeURIComponent(params.pointId)}` : ''}`;
      navigate(next, { replace: true });
    }
  }, [week, routeReady, params.pointId, params.activityId, activeId, query, navigate, points.loading, points.data, developmentPreview]);
  useEffect(() => {
    if (!routeReady || !week || reading) return;
    const saved = scroll.current[week.id];
    const frame = requestAnimationFrame(() => {
      if (saved != null) window.scrollTo({ top: saved });
      else if (location.hash) {
        let pointId = location.hash.slice(1);
        try { pointId = decodeURIComponent(pointId); } catch { /* Keep malformed historical fragments literal. */ }
        document.getElementById(pointId)?.scrollIntoView();
      }
    });
    return () => cancelAnimationFrame(frame);
  }, [reading, routeReady, week, location.hash, scroll]);

  const retry = () => { weekly.refresh(); points.refresh(); };
  if (!identity) return <section className="p-8" role="alert">This learner identity could not be verified.</section>;
  if (weekly.loadError) return <section className="p-8" role="alert"><p>{weekly.loadError}</p><button className="mt-4 border px-4 py-2" onClick={retry}>Try again</button></section>;
  if (weekly.loading && (!plan || !routeReady)) return <StudioLoading label="Loading your assigned week…" />;
  if (!routeReady) return <section role="alert" className="p-8">This assigned week could not be loaded. <button onClick={retry}>Retry week</button></section>;
  if (!plan || !week || !selected || !partition) return <section className="p-8"><h1 className="font-display text-3xl">No assigned learning week is available</h1></section>;
  const groups = partition.groups.map(referencePoint);
  const caseStudies = partition.caseStudies.map(referencePoint);
  const activityPoster = assignedWeeklyPoster(selected);
  const decorativeCover = week.kind === 'reading-week' || isRiskModule(week.moduleId) ? assignedReadingWeekCover(selected) : null;
  const poster = activityPoster ?? decorativeCover;
  const posterLabel = week.kind === 'reading-week' ? 'Reading Week' : !activityPoster ? decorativeCover?.title : undefined;
  const timerScope = `${identity.kind}:${identity.id}:${week.moduleId}:${week.id}`;
  const pageTimer = auth.account?.role === 'learner' && week.weekId && !developmentPreview
    ? <StudioWeeklyReadingTimer key={timerScope} kind={identity.kind} learnerId={String(identity.id)} moduleId={week.moduleId} weekId={week.weekId} paused={!!activeId} />
    : <StudioPageTimer key={timerScope} accountId={auth.account?.id} memory={pageTimes} scope={timerScope} paused={!!activeId} />;
  // Weekly slide decks belong in Essentials; authored Point membership wins.
  const weeklySlides = partition.other.filter(a => !partition.editorial && a.type.toLowerCase() === 'powerpoint'
    && !(a.pointNumber && a.pointNumber > 0) && !a.sourceContentType?.startsWith('point_'));
  const slideIds = new Set(weeklySlides.map(a => a.id));
  const extras = partition.other.filter(a => a.id !== activityPoster?.componentId && !slideIds.has(a.id));
  const other: Point | null = extras.length ? { id: 'studio-other-assigned', number: null, title: 'Other assigned activities', activities: extras.map(referenceActivity), group: { point: null, activities: [] } } : null;
  const resourceTypes = { song: 'song', podcast: 'podcast', chapter_reading: 'book', teaching_slides: 'slides' } as const;
  const resources: Resource[] = (['song', 'podcast', 'chapter_reading', 'teaching_slides'] as const).flatMap(role => partition.resources[role].map(a => ({ ...referenceActivity(a), kind: resourceTypes[role], subtitle: '' })));
  resources.push(...weeklySlides.map(a => ({ ...referenceActivity(a), kind: 'slides' as const, subtitle: '' })));
  const counts = forcedRequiredOnly && plan?.requiredActivityIds && plan.requiredActivityProgress
    ? { ...plan.requiredActivityProgress, requiredIds: new Set(plan.requiredActivityIds) }
    : requiredWeekProgress(presented ?? selected, [...partition.groups, ...partition.caseStudies], activityPoster?.componentId);
  const { requiredIds } = counts;
  const visibleIds = requiredOnly ? new Set([...requiredIds, ...(!forcedRequiredOnly && active ? [active.id] : [])]) : undefined;
  const isVisible = (a: { id: string }) => !visibleIds || visibleIds.has(a.id);
  const pointVisible = (p: Point) => !visibleIds || p.activities.some(isVisible);
  const shownGroups = groups.filter(pointVisible);
  const shownCases = caseStudies.filter(pointVisible);
  const shownResources = resources.filter(isVisible);
  const shownOverview = partition.overview.filter(isVisible);
  const sessionActivities = selected.activities.filter(a => matchesWeeklySession(a, selected.liveSession, week.moduleId));
  const recordingActivity = sessionActivities.find(a => a.contentAvailable && weeklySessionIdentity(a)?.recordingReady && isVisible(a));
  // A scheduled session without an activity has no allocated-hours classification.
  const showSession = !sessionActivities.length || sessionActivities.some(isVisible);
  const moduleTitle = plan.modules.find(m => m.id === week.moduleId)?.title ?? '';
  // The authored week can differ from its scheduled slot; only the heading
  // follows the title. Canonical navigation and learning records keep their IDs.
  const authoredWeekNumber = Number(week.title.match(/^\s*week\s+(\d+)(?=\s|$|[|:–—-])/i)?.[1]);
  const displayWeekNumber = Number.isSafeInteger(authoredWeekNumber) && authoredWeekNumber > 0 ? authoredWeekNumber : week.weekNumber;
  const open = (a: Activity) => { if (developmentPreview || isStudioNavigationOnly(a.canonical)) return; if (!reading) scroll.current[week.id] = window.scrollY; navigate(`${studioWeekHref(week)}?activity=${encodeURIComponent(a.id)}`); if (a.type === 'reading' || isReadingRoomAudio(a)) window.scrollTo({ top: 0 }); };
  const close = () => navigate(studioWeekHref(week), { replace: true });
  const inlineAudio = !!active && !isReadingRoomAudio(referenceActivity(active)) && ['podcast', 'narrated'].includes(referenceActivity(active).type)
    && [...groups, ...caseStudies, ...(other ? [other] : [])].some(p => p.activities.some(a => a.id === active.id));
  const handlers: ActivityHandlers = { onVideo: open, onAudio: open, onReading: open, onQuiz: open, onReflection: open, onOther: open,
    renderAudio: a => inlineAudio && a.id === active?.id ? <StudioActivityHost activity={a} week={week} onClose={close} readings={[]} onOpen={open} inline /> : null };
  const pointActivities = [...groups, ...caseStudies, ...(other ? [other] : [])].find(p => p.activities.some(a => a.id === activeId))?.activities;
  const readingScope = partition.editorial ? selected.activities.map(referenceActivity) : undefined;
  const roomActivities = readingScope && activeId ? tutorConversationActivities(readingScope, activeId, pointActivities) : pointActivities;
  const jump = (id: string) => document.getElementById(id)?.scrollIntoView({ behavior: 'smooth' });
  const outcomes = selected.learningOutcomes?.filter(Boolean) ?? [];
  const actionable = selected.activities.filter(a => !isStudioNavigationOnly(a));
  const requiredProgress = counts.progress;
  const moduleWeeks = plan.weeks.filter(item => item.moduleId === week.moduleId);
  const nextWeek = moduleWeeks[moduleWeeks.findIndex(item => item.id === week.id) + 1];
  const exitPreview = () => { const next = new URLSearchParams(query); next.delete('previewCompletedWeek'); navigate({ pathname: location.pathname, search: next.toString() }, { replace: true }); };

  return <StudioGuidanceProvider week={week} selected={selected}>
    {!active && !developmentPreview && canPreviewCompletedWeek(window.location.hostname) && <aside className="border-b border-primary/15 bg-sage px-5 py-3 text-sm"><div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-3"><p>Local development: preview the completed week and sample certificate without changing learner progress.</p><button type="button" className="shrink-0 font-semibold underline" onClick={() => navigate(`${studioWeekHref(week)}?previewCompletedWeek=1`)}>Preview completed week</button></div></aside>}
    {developmentPreview && <aside role="status" className="border-b border-amber-700/30 bg-quiz px-5 py-4 text-sm"><div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-3"><p><strong>Development preview: completed week.</strong> Visual sample only. Activity actions are disabled; progress, KSB and OTJH are unchanged.</p><button className="shrink-0 font-semibold underline" onClick={exitPreview}>Exit preview</button></div></aside>}
    {!reading && <main className="pb-24" data-reference-week={week.id}>
      <section className="relative overflow-hidden border-b">
        <div className="pattern-grid absolute inset-0 [mask-image:linear-gradient(to_bottom,black,transparent_92%)]" aria-hidden="true" /><Topo className="absolute -left-40 -top-32 h-[560px] w-[560px]" />
        <div className={`studio-week-hero relative mx-auto grid max-w-7xl items-start gap-10 px-4 py-6 sm:px-6 lg:gap-16 ${poster ? 'lg:grid-cols-[minmax(0,1.25fr)_minmax(0,0.75fr)]' : ''}`}>
          <div className="studio-week-introduction min-w-0 animate-rise"><p className="flex items-center gap-3 text-sm font-semibold text-primary"><span className="h-px w-10 bg-primary" />{moduleTitle}<span className="text-muted-foreground">· Week {String(displayWeekNumber).padStart(2, '0')}</span></p>
            <h1 id="studio-home-week-title" className="mt-5 max-w-3xl font-display text-4xl font-medium leading-[1.02] tracking-tight sm:text-5xl lg:text-[4.25rem]">{week.title}</h1>
            {selected.introduction && <p className="mt-5 max-w-2xl text-lg leading-relaxed text-foreground/75">{selected.introduction}</p>}
            {!poster && <div className="mt-5 max-w-sm">{pageTimer}</div>}
            {!isRiskModule(week.moduleId) && !!partition.guidance.length && <div className="mt-5 max-w-2xl"><StudioGuidance ids={partition.guidance.map(guide => guide.id)} title={week.title} /></div>}
            <dl className="mt-8 grid max-w-2xl grid-cols-3 divide-x divide-border border-y py-4">
              <div className="pr-4"><dt className="flex items-center gap-1.5 text-xs text-muted-foreground"><CalendarDays size={14} />Dates</dt><dd className="mt-1 text-sm font-semibold">{formatStudioWeekRange(week.startDate, week.endDate)}</dd></div>
              <div className="px-4"><dt className="flex items-center gap-1.5 text-xs text-muted-foreground"><Clock size={14} />Learning hours</dt><dd className="mt-1 text-sm font-semibold">{selected.summary.otjhHours == null ? 'Unavailable' : selected.summary.otjhHours.toLocaleString('en-GB', { maximumFractionDigits: 2 })} / {selected.summary.plannedOtjhHours} h</dd></div>
              <div className="pl-4"><dt className="text-xs text-muted-foreground">Weekly progress</dt><dd className="mt-1 flex items-center gap-2"><span className="font-display text-xl leading-none">{requiredProgress}%</span><ProgressBar value={requiredProgress} className="h-1" /></dd></div>
            </dl><p className="mt-2 text-xs text-muted-foreground">{counts.completed} of {counts.total} required learning activities · {groups.length} Learning Points</p>
            {!!outcomes.length && <div className="mt-7"><h2 className="font-display text-lg italic text-primary">This week you will</h2><ol className="mt-3 grid gap-x-8 gap-y-2 sm:grid-cols-2">{outcomes.map((o, i) => <li key={`${i}:${o}`} className="flex gap-3 text-sm leading-relaxed"><span className="font-display text-base text-primary/70">{String(i + 1).padStart(2, '0')}</span><span>{o}</span></li>)}</ol></div>}
          </div>
          {poster && <div className="studio-week-cover-column min-w-0"><div className="studio-week-cover-timer relative z-10 mx-auto mb-4 max-w-sm lg:max-w-none">{pageTimer}</div><ReferencePoster key={`${identity.id}:${poster.componentId}:${poster.version}`} poster={poster} weekNumber={displayWeekNumber} weekLabel={posterLabel} /></div>}
        </div>
      </section>
      <div className="studio-week-content mx-auto max-w-7xl space-y-14 px-4 pt-12 sm:px-6">
        {!partition.editorial && selected.liveSession && showSession && <StudioWeekLiveSession week={week} session={selected.liveSession} identity={identity} onRecording={recordingActivity ? () => open(referenceActivity(recordingActivity)) : undefined} />}
        <section className="studio-week-essentials" aria-label={resources.length ? undefined : 'Weekly activity filters'} aria-labelledby={resources.length ? 'essentials' : undefined}>
          <div className="flex flex-col gap-4 sm:flex-row sm:items-end sm:justify-between">
            {!!resources.length && <h2 id="essentials" className="font-display text-3xl font-medium">Week <span className="italic text-primary">Essentials</span></h2>}
            <div className="studio-week-filter flex flex-col gap-3">
              {!forcedRequiredOnly && <div role="group" aria-label="Activity filter" className="flex rounded-full border border-[#ded2f1] bg-[#fcfaff] p-1">
                {[false, true].map(value => <button key={String(value)} type="button" aria-pressed={requiredOnly === value} onClick={() => setRequiredOnly(value)}
                  className={`min-h-11 min-w-0 flex-1 rounded-full px-4 py-2 text-sm font-semibold transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#70509a] sm:min-w-36 ${requiredOnly === value ? 'bg-[#f0e9f8] text-[#37245c]' : 'text-[#38516e] hover:bg-[#f5f0fa]'}`}>
                  {value ? 'Required only' : 'All activities'}
                </button>)}
              </div>}
              {!!resources.length && <p className="text-sm text-muted-foreground">Companions for the week</p>}
            </div>
          </div>
          {forcedRequiredOnly && <p role="status" className="mt-4 text-sm text-muted-foreground">{requiredIds.size ? 'Showing required activities and related quizzes.' : 'No required activities in this week.'}</p>}
          {requiredOnly && !forcedRequiredOnly && <p role="status" className="mt-4 text-sm text-muted-foreground">{requiredIds.size ? 'Showing required activities and related quizzes. Your open activity stays visible.' : 'No required activities in this week.'} <button type="button" className="min-h-11 font-semibold text-primary underline" onClick={() => setRequiredOnly(false)}>Show all activities</button></p>}
          {!!shownResources.length && <div className="studio-week-essentials-grid mt-6 grid auto-rows-[minmax(190px,auto)] gap-4 md:grid-cols-6">{shownResources.map(r => <EssentialTile key={r.id} r={r} done={r.canonical.status === 'completed'} onOpen={() => open(r)} weeklyLayout={partition.editorial} />)}</div>}
        </section>
        {partition.editorial && selected.liveSession && showSession && <div data-component-id={sessionActivities[0]?.id}><StudioWeekLiveSession week={week} session={selected.liveSession} identity={identity} onRecording={recordingActivity ? () => open(referenceActivity(recordingActivity)) : undefined} /></div>}
        {partition.live.filter(isVisible).filter(a => !matchesWeeklySession(a, selected.liveSession, week.moduleId)).map(a => <section key={a.id} data-component-id={a.id} aria-label="Weekly live session" className="flex flex-wrap items-center justify-between gap-4 rounded-xl border bg-card p-4">
          <div className="min-w-0"><p className="text-xs font-semibold text-primary">Live session</p><h2 className="mt-1 text-sm font-semibold">{a.title}</h2></div>
          <button className="shrink-0 border-b border-primary text-sm font-semibold text-primary" disabled={!a.contentAvailable} onClick={() => open(referenceActivity(a))}>{a.contentAvailable ? 'View session' : 'Unavailable'}</button>
        </section>)}
        {!!shownOverview.length && <section aria-labelledby="week-overview-video"><h2 id="week-overview-video" className="font-display text-3xl font-medium">Week Overview Video</h2><div className="mt-6 grid gap-6 md:grid-cols-2">{shownOverview.map(a => <ActivityCard key={a.id} a={referenceActivity(a)} pointId="week-overview-video" handlers={handlers} />)}</div></section>}
        {points.error && <p role="alert">Point grouping could not be loaded. All assigned resources remain available below. <button onClick={points.refresh}>Retry grouping</button></p>}
        {points.loading && !points.data && <StudioLoading compact label="Loading assigned Points…" />}
        <nav aria-label="Points this week" className="-mx-4 overflow-x-auto px-4"><ol className="flex min-w-max items-center border-y py-3">{shownGroups.map(p => <li key={p.id} className="flex items-center"><a href={`#${encodeURIComponent(p.id)}`} onClick={event => { event.preventDefault(); jump(p.id); }} className="group inline-flex items-center gap-2 px-3 py-1 text-sm transition hover:text-primary"><span className="font-display text-lg text-primary/60">{p.number == null ? '•' : String(p.number).padStart(2, '0')}</span><span className="max-w-[12rem] truncate">{p.title}</span>{!!p.activities.length && p.activities.every(a => a.canonical.status === 'completed') && <CheckCircle2 size={16} />}</a><span className="h-px w-4 bg-border" /></li>)}{!!shownCases.length && <li><button className="inline-flex items-center gap-1.5 px-3 py-1 text-sm font-semibold text-primary" onClick={() => jump(shownCases[0].id)}><Briefcase size={16} />Case study</button></li>}</ol></nav>
        <div className="relative">{shownGroups.map((p, index) => <PointSection key={p.id} point={p} index={index} handlers={handlers} readingScope={readingScope} visibleActivityIds={visibleIds} progressActivityIds={requiredOnly ? requiredIds : undefined} />)}{shownCases.map((p, index) => <PointSection key={p.id} point={p} index={groups.length + index} handlers={handlers} readingScope={readingScope} visibleActivityIds={visibleIds} progressActivityIds={requiredOnly ? requiredIds : undefined} label="Week's case study" feature />)}{other && pointVisible(other) && <PointSection point={other} index={groups.length + caseStudies.length} handlers={handlers} readingScope={readingScope} visibleActivityIds={visibleIds} progressActivityIds={requiredOnly ? requiredIds : undefined} label="Assigned resources" />}</div>
        <StudioWeekCompletion key={`${identity.kind}:${identity.id}:${week.moduleId}:${week.weekId}:${developmentPreview}`} week={week} nextWeek={nextWeek} developmentPreview={developmentPreview} />
      </div>
      {!active && !developmentPreview && auth.account?.role === 'learner' && String(auth.account.subjectId) === identity.id && auth.account.learnerType === identity.kind && <div className="mx-auto mt-5 max-w-7xl px-4 sm:px-6"><StudioWeeklyActions key={`${identity.kind}:${identity.id}`} /></div>}
    </main>}
    {!developmentPreview && activeId && !active && <section className="p-6" role="alert">{navigationRequested ? 'This is navigation guidance. Read it in the weekly introduction or Point summary.' : 'This resource is not assigned to the selected week.'} <button onClick={close}>Back to Week</button></section>}
    {active && !inlineAudio && <StudioActivityHost key={reading ? `reading:${identity.kind}:${identity.id}:${week.id}` : active.id} activity={referenceActivity(active)} week={week} onClose={close} readings={actionable.map(referenceActivity).filter(a => a.type === 'reading')} roomActivities={roomActivities ?? actionable.filter(a => a.id === active.id || a.sourceReadingComponentIds?.includes(active.id) || active.sourceReadingComponentIds?.includes(a.id)).map(referenceActivity)} onOpen={open} />}
    {showTop && !active && <button className="fixed bottom-5 right-5 z-30 grid h-12 w-12 place-items-center rounded-full bg-primary text-primary-foreground shadow-soft" onClick={() => window.scrollTo({ top: 0, behavior: 'smooth' })} aria-label="Back to top"><ArrowUp size={20} /></button>}
  </StudioGuidanceProvider>;
}
