import { LoadingSkeleton } from '@/components/feature/LoadingSkeleton';
import { lazy, Suspense, useEffect, useMemo, useState } from 'react';
import { Navigate, useLocation, useNavigate } from 'react-router-dom';
import { ArrowRight, BookOpen, CheckCircle2, ChevronLeft, ChevronRight, FileText, Headphones, HelpCircle, Layers3, Loader2, PenLine, Presentation, Sparkles, Video } from 'lucide-react';
import { fetchLearnerFreeCourse, fetchLearnerFreeCourses, markFreeCourseActivityComplete, peekLearnerFreeCourses, type FreeCourse, type FreeCourseActivity, type FreeCourseKsbAchievement, type FreeCourseSummary } from '@/api/freeCourses';
import type { LearnerKind } from '@/api/learnerDetail';
import type { MyLearningCard, MyLearningCatalogue } from '@/api/myLearning';
import type { LiveLearnerReadResult } from '@/hooks/useLiveLearnerRead';
import { fetchLearnerCertificateTemplate, type CertificateTemplateSummary } from '@/api/learnerCertificates';
import { computeLocks, hasContent, isQuiz, isFreeCourseActivityCompleted } from './freeCourseAccess';
import { Panel } from '@/components/ui/Panel';
import { EmptyState, EmptyStateAction } from '@/components/ui/EmptyState';
import { Cover, SubjectCertificateAction } from './SubjectWorkspace';
import styles from './SubjectWorkspace.module.css';
import { nextFreeCourse, nextFreeCourseActivity } from './freeCourseResume';
import { allocatedActivityHours } from '@/utils/activityPlan';

// Download the material players / quiz engine only when a learner opens an
// activity, exactly as the ordinary module workspace does via DeferredStudentMaterial.
const FreeCourseMaterial = lazy(() => import('./FreeCourseMaterial').then((module) => ({ default: module.FreeCourseMaterial })));
const FreeCourseQuiz = lazy(() => import('./FreeCourseQuiz').then((module) => ({ default: module.FreeCourseQuiz })));

const CARD_TONES = ['purple', 'navy', 'green', 'gold', 'blue', 'rose'] as const;

/** Icon + label per activity type — mirrors the normal sidebar's type styling. */
function typeMeta(type: string): { label: string; Icon: typeof BookOpen } {
  switch ((type || '').toLowerCase()) {
    case 'video': return { label: 'Video', Icon: Video };
    case 'powerpoint': return { label: 'Slides', Icon: Presentation };
    case 'podcast': return { label: 'Podcast', Icon: Headphones };
    case 'quiz': case 'monthly-ksb-quiz': return { label: 'Quiz', Icon: HelpCircle };
    case 'assignment': return { label: 'Assignment', Icon: FileText };
    case 'reflection': return { label: 'Reflection', Icon: PenLine };
    default: return { label: 'Reading', Icon: BookOpen };
  }
}

/** Completed vs completable. Anything with content counts — materials (marked
 *  complete) and linked quizzes (passed); empty placeholders and unlinked
 *  quizzes are excluded so the bar reflects what a learner can actually finish. */
function courseProgress(course: FreeCourse, isDone: (activity: FreeCourseActivity) => boolean) {
  let completable = 0;
  let done = 0;
  for (const week of course.weeks) {
    for (const activity of week.activities) {
      if (!hasContent(activity)) continue;
      completable += 1;
      if (isDone(activity)) done += 1;
    }
  }
  return { done, completable, percent: completable ? Math.round((done / completable) * 10000) / 100 : 0 };
}

/** A compact progress bar matching the normal SubjectCard's `Progress compact`
 *  (that component isn't exported, so its markup is mirrored here). */
function CourseProgressBar({ done, total, label }: { done: number; total: number; label: string }) {
  const percent = total ? Math.round((done / total) * 10000) / 100 : 0;
  return (
    <div className="space-y-2">
      <div className="flex items-center justify-between gap-2 text-xs">
        <span className="text-slate-500">{done} of {total} completed</span>
        <strong className={`shrink-0 tabular-nums ${percent === 100 ? 'text-emerald-700' : 'text-primary-700'}`}>{percent}%</strong>
      </div>
      <div role="progressbar" aria-label={label} aria-valuemin={0} aria-valuemax={100} aria-valuenow={percent} className="h-1.5 overflow-hidden rounded-full bg-slate-100">
        <div className={`h-full rounded-full motion-safe:transition-[width] ${percent === 100 ? 'bg-emerald-500' : 'bg-gradient-to-r from-primary-500 to-violet-400'}`} style={{ width: `${percent}%` }} />
      </div>
    </div>
  );
}

function formatFreeCourseHours(hours: number): string {
  if (!Number.isFinite(hours) || hours <= 0) return '0h';
  if (hours < 0.01) return '<0.01h';
  return `${Number.isInteger(hours) ? hours : hours.toFixed(2).replace(/0+$/, '').replace(/\.$/, '')}h`;
}

function FreeCourseKsbSummary({ achievement }: { achievement?: FreeCourseKsbAchievement }) {
  if (!achievement?.evidenceCount) return null;
  const definitionCount = achievement.definitions.length;
  return (
    <section aria-label="Free Course KSB achievement" className="rounded-xl border border-violet-100 bg-violet-50/60 px-4 py-3 text-sm text-foreground-700">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <strong>Free Course KSB achievement</strong>
        <span className="tabular-nums">{achievement.achievedDefinitionCount} of {definitionCount} achieved</span>
      </div>
      <p className="mt-1 text-xs text-foreground-500">
        {achievement.achievedEvidenceCount} of {achievement.evidenceCount} evidence records achieved. Kept separate from programme KSB achievement.
      </p>
      <ul className="mt-2 flex flex-wrap gap-2">
        {achievement.definitions.map((definition, index) => (
          <li key={definition.standardKsbId ?? `${definition.code}:${index}`}
            className={`rounded-full px-2 py-1 text-xs font-semibold ${definition.achieved ? 'bg-emerald-100 text-emerald-800' : 'bg-white text-foreground-600'}`}>
            {definition.code || 'Historical KSB'}: {definition.achieved ? 'Achieved' : 'Evidence retained'}
          </li>
        ))}
      </ul>
    </section>
  );
}

type CertificateConfig = { template: CertificateTemplateSummary | null; csrfToken: string };

function FreeCourseCertificate({ course, isDone, certificate, kind, learnerId }: {
  course: FreeCourse | FreeCourseSummary; isDone: (activity: FreeCourseActivity) => boolean;
  certificate: CertificateConfig; kind?: LearnerKind; learnerId?: string;
}) {
  const hasFull = 'weeks' in course;
  const progress = hasFull ? courseProgress(course, isDone) : {
    completable: course.activityCount, done: course.completedActivities, percent: course.activityCount ? Math.round(course.completedActivities / course.activityCount * 10000) / 100 : 0,
  };
  // Count the Required badge, not the sidebar's navigation-only exceptions.
  // Unavailable Required content stays unfinished rather than shrinking the total.
  // Only available when the full course detail (with weeks) is loaded.
  const required = hasFull ? [...new Map(course.weeks.flatMap(week => week.activities)
    .filter(activity => allocatedActivityHours(activity.expectedOtjh) != null)
    .map(activity => [activity.componentId, activity])).values()] : null;
  return <SubjectCertificateAction subject={{ id: `free:${course.freeCourseId}`, title: course.courseName, source: 'current', activities: [],
    card: { activityCount: progress.completable, completedActivityCount: progress.done, progress: progress.percent,
      requiredActivityCount: required?.length,
      completedRequiredActivityCount: required?.filter(isDone).length,
      status: progress.percent === 100 ? 'Completed' : 'In progress', finalTestPassed: false } }}
    template={certificate.template} csrfToken={certificate.csrfToken} kind={kind} learnerId={learnerId} />;
}

type FreeCourseListItem = FreeCourseSummary & { history?: MyLearningCard };

function FreeCourseCard({ course, tone, onOpen, isDone, certificate, kind, learnerId, readOnly }: { course: FreeCourseListItem; tone: string; onOpen: () => void; isDone: (activity: FreeCourseActivity) => boolean; certificate: CertificateConfig; kind?: LearnerKind; learnerId?: string; readOnly: boolean }) {
  const activities = course.activityCount ?? 0;
  const weeks = course.weekCount ?? 0;
  const done = course.completedActivities ?? 0;
  const completable = activities;
  // Status mirrors SubjectCard, using pre-computed summary fields.
  const isComplete = completable > 0 && done === completable;
  const status = completable === 0 ? 'No activities yet'
    : isComplete ? 'Completed'
    : done > 0 ? 'In progress'
    : 'Not started';
  const actionLabel = course.history ? 'Open course' : isComplete ? 'Review course' : done > 0 || course.lastActivityAt ? 'Continue learning' : 'Open course';
  return (
    <article className={`group ${styles.card} ${styles.freeCard} ${styles.subjectTheme}`} data-tone={tone}>
      <button type="button" onClick={onOpen} className={styles.cardButton}>
        <div className="relative w-full">
          <Cover title={course.courseName} url={course.coverImageUrl || undefined} large />
          <span className={styles.status} data-state={isComplete ? 'complete' : done > 0 ? 'started' : 'new'}>
            <span aria-hidden="true" className={styles.statusDot} />{status}
          </span>
        </div>
        <div className={styles.cardBody}>
          <div className={styles.cardMetaRow}>
            <p className={styles.cardEyebrow}><Layers3 size={13} aria-hidden="true" />{!course.history && `${weeks} ${weeks === 1 ? 'week' : 'weeks'} · `}{activities} {activities === 1 ? 'activity' : 'activities'}</p>
            <span className={styles.freeBadge}><Sparkles size={12} aria-hidden="true" />Free</span>
          </div>
          <h3 className={styles.cardTitle}>{course.courseName || 'Free course'}</h3>
          <p className={styles.cardDescription}>{course.description || 'Explore this free course and its activities.'}</p>
          <div className={styles.cardProgress}><CourseProgressBar done={done} total={completable} label={`${course.courseName || 'Free course'} progress`} /></div>
          {course.acceptedActualSeconds != null && Number.isFinite(course.acceptedActualSeconds) && course.acceptedActualSeconds > 0 && <p className="mt-2 text-xs text-foreground-500">
            Actual: {formatFreeCourseHours(course.acceptedActualSeconds / 3600)}
          </p>}
          <span className={styles.nextActivity}>
            {isComplete ? <CheckCircle2 size={20} /> : <BookOpen size={20} />}
            <span>
              <small>{isComplete ? 'Well done' : done > 0 ? 'Keep going' : 'Get started'}</small>
              <strong>{isComplete ? 'All activities complete' : actionLabel}</strong>
            </span>
            <ChevronRight size={16} />
          </span>
          <span className={styles.cardAction}>{actionLabel}<ArrowRight size={16} aria-hidden="true" /></span>
        </div>
      </button>
      {!readOnly && !course.history && <FreeCourseCertificate course={course} isDone={isDone} certificate={certificate} kind={kind} learnerId={learnerId} />}
    </article>
  );
}

/** Content on the left, the activity list on the right — the same master/detail
 * shape as the normal module player. Completion stays isolated from programme
 * progress, KSBs and OTJ hours. */
function FreeCourseDetail({ course, tone, kind, learnerId, activeId, isDone, onSelect, onComplete, onQuizPassed, completingId, completeError, onBack, readOnly, certificate }: {
  course: FreeCourse; tone: string; kind: LearnerKind; learnerId: string; activeId: string | null;
  isDone: (activity: FreeCourseActivity) => boolean;
  onSelect: (componentId: string) => void;
  onComplete: (componentId: string) => void;
  onQuizPassed: (componentId: string) => void;
  completingId: string | null;
  completeError: string;
  onBack: () => void;
  readOnly: boolean;
  certificate: CertificateConfig;
}) {
  const flat = useMemo(() => {
    if (course.activityOrder) {
      const byId = new Map(course.weeks.flatMap(week => week.activities).map(a => [a.componentId, a]));
      return [{ weekTitle: course.courseName, activities: course.activityOrder.flatMap(id => {
        const activity = byId.get(id); return activity ? [activity] : [];
      }) }];
    }
    return course.weeks.map((week) => ({
    weekTitle: week.weekTitle || `Week ${week.weekNumber || ''}`.trim(),
    activities: week.activities,
  }));
  }, [course]);
  const ordered = flat.flatMap((week) => week.activities);
  const locks = computeLocks(ordered);
  const isLocked = (activity: FreeCourseActivity) => locks.get(activity.componentId)?.locked ?? false;

  // Default to the URL activity if it's open, otherwise the next one to do.
  const openable = ordered.filter((activity) => !isLocked(activity));
  const current = ordered.find((activity) => activity.componentId === activeId && !isLocked(activity))
    ?? nextFreeCourseActivity(openable.map(activity => ({ ...activity, is_completed: isDone(activity) })))
    ?? openable[0]
    ?? ordered[0]
    ?? null;
  const progress = courseProgress(course, isDone);
  const currentDone = current ? isDone(current) : false;
  const nextActivity = openable.find(activity => activity.componentId !== current?.componentId && !activity.historyOnly && !isDone(activity));
  const completing = current != null && completingId === current.componentId;

  return (
    <section className={`${styles.workspace} space-y-5`} aria-label={`${course.courseName} free course`}>
      <button onClick={onBack} className="flex items-center gap-1.5 text-sm font-semibold text-primary-700"><ChevronLeft size={17} />All free courses</button>
      {readOnly && <p role="status" className="rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-800">Staff preview is read-only. Progress and quiz attempts cannot be changed.</p>}
      <div className={`${styles.subjectTheme} relative overflow-hidden rounded-2xl border bg-white`} data-tone={tone}>
        <Cover title={course.courseName} url={course.coverImageUrl || undefined} large />
        <div className="space-y-2 p-5">
          <span className={styles.freeBadge}><Sparkles size={12} aria-hidden="true" />Free course</span>
          <h2 className="text-2xl font-bold text-foreground-900">{course.courseName || 'Free course'}</h2>
          {course.description && <p className="text-sm text-foreground-600">{course.description}</p>}
          {progress.completable > 0 && (
            <div className="max-w-sm space-y-1 pt-1">
              <div className="flex items-center justify-between text-xs">
                <span className="text-foreground-500">{progress.done} of {progress.completable} completed</span>
                <strong className={`tabular-nums ${progress.percent === 100 ? 'text-emerald-700' : 'text-primary-700'}`}>{progress.percent}%</strong>
              </div>
              <div role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={progress.percent} className="h-1.5 overflow-hidden rounded-full bg-foreground-100">
                <div className={`h-full rounded-full motion-safe:transition-[width] ${progress.percent === 100 ? 'bg-emerald-500' : 'bg-primary-500'}`} style={{ width: `${progress.percent}%` }} />
              </div>
              <p className="text-[11px] text-foreground-400">Completing Free Course activities does not award additional programme hours.</p>
            </div>
          )}
          {course.acceptedActualSeconds !== undefined && <p className="text-sm text-foreground-600">
            Free Course Actual: {course.acceptedActualSeconds.toLocaleString('en-GB')} seconds. Tracked separately from your main programme hours.
          </p>}
          <FreeCourseKsbSummary achievement={course.ksbAchievement} />
        </div>
      </div>

      {!readOnly && <FreeCourseCertificate course={course} isDone={isDone} certificate={certificate} kind={kind} learnerId={learnerId} />}
      {ordered.length === 0 ? (
        <p className="rounded-xl border bg-white p-6 text-sm text-foreground-500">Activities will appear here when they are added to this course.</p>
      ) : (
        <div className="grid grid-cols-1 items-start gap-6 lg:grid-cols-[1fr_320px]">
          {/* Main — the selected activity's content. */}
          <div className="min-w-0 rounded-2xl border border-foreground-200 bg-white p-5">
            {current ? (
              <>
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div className="min-w-0">
                    <p className="text-[11px] font-semibold uppercase tracking-wider text-primary-600">{typeMeta(current.type).label}</p>
                    <h3 className="mt-1 text-xl font-bold text-foreground-900">{current.title}</h3>
                  </div>
                  {currentDone && <span className="inline-flex shrink-0 items-center gap-1 rounded-full bg-emerald-50 px-2.5 py-1 text-[12px] font-semibold text-emerald-700"><CheckCircle2 size={14} />Completed</span>}
                </div>
                {isQuiz(current) && (hasContent(current) || readOnly) ? (
                  <div className="mt-4">
                    {currentDone && <p className="text-sm text-emerald-700">You have passed this quiz.</p>}
                    <Suspense fallback={<p role="status" className="p-3 text-sm text-foreground-500">Loading quiz?</p>}>
                      <FreeCourseQuiz key={`${kind}:${learnerId}:${current.componentId}`} kind={kind} learnerId={learnerId} componentId={current.componentId} quizId={current.quizId ? Number(current.quizId) : undefined} completed={currentDone} readOnly={readOnly || currentDone || current.historyOnly} onPassed={() => onQuizPassed(current.componentId)} />
                    </Suspense>
                  </div>
                ) : (
                  <>
                    <div className="mt-4">
                      <Suspense fallback={<p  className="p-3 text-sm text-foreground-500"><LoadingSkeleton label="Loading activity…" variant="rows" /></p>}>
                        <FreeCourseMaterial activity={current} />
                      </Suspense>
                    </div>
                    {!readOnly && !isQuiz(current) && hasContent(current) && !currentDone && (
                      <div className="mt-5 border-t border-foreground-100 pt-4">
                        <button
                          type="button"
                          onClick={() => onComplete(current.componentId)}
                          disabled={completing}
                          className="inline-flex items-center gap-2 rounded-lg bg-primary-600 px-4 py-2 text-sm font-semibold text-white transition-colors hover:bg-primary-700 disabled:opacity-60"
                        >
                          {completing ? <Loader2 size={15} className="animate-spin" /> : <CheckCircle2 size={15} />}
                          {completing ? 'Saving…' : 'Mark as complete'}
                        </button>
                        {completeError && <p role="alert" className="mt-2 text-[12px] text-red-700">{completeError}</p>}
                      </div>
                    )}
                  </>
                )}
              </>
            ) : <p className="text-sm text-foreground-500">Choose an activity from the list.</p>}
            {currentDone && nextActivity && <button type="button" onClick={() => onSelect(nextActivity.componentId)}
              className="mt-4 rounded-lg border px-4 py-2 text-primary-700">Next activity: {nextActivity.title}</button>}
          </div>

          {/* Aside — every activity, grouped by week. */}
          <aside aria-label="Course activities" className="min-w-0 space-y-4 lg:sticky lg:top-4">
            {flat.map((week, weekIndex) => (
              <div key={weekIndex} className="overflow-hidden rounded-xl border border-background-300 bg-white">
                <div className="border-b border-background-300 px-4 py-3">
                  <p className="mb-0.5 text-[10px] font-semibold uppercase tracking-wider text-primary-600">Week {weekIndex + 1}</p>
                  <h4 className="text-sm font-bold text-foreground-800">{week.weekTitle || 'Week'}</h4>
                  <p className="mt-0.5 text-[11px] text-foreground-400">{week.activities.length} {week.activities.length === 1 ? 'activity' : 'activities'}</p>
                </div>
                <ul className="divide-y divide-background-300">
                  {week.activities.map((activity) => {
                    const { label, Icon } = typeMeta(activity.type);
                    const isCurrent = current?.componentId === activity.componentId;
                    const done = isDone(activity);
                    const lock = locks.get(activity.componentId);
                    const empty = lock?.reason === 'content'; // no content yet, still selectable
                    const muted = empty;
                    return (
                      <li key={activity.componentId}>
                        <button
                          type="button"
                          onClick={() => onSelect(activity.componentId)}
                          aria-current={isCurrent || undefined}
                          title={empty ? 'Content for this activity has not been added yet.' : undefined}
                          className={`flex w-full items-center gap-2.5 px-4 py-2.5 text-left transition-colors ${
                            isCurrent ? 'bg-primary-50' : 'hover:bg-background-50'
                          }`}
                        >
                          <span className={`flex h-7 w-7 shrink-0 items-center justify-center rounded-lg ${
                            done ? 'bg-emerald-100 text-emerald-700' : isCurrent ? 'bg-primary-100 text-primary-700' : 'bg-background-100 text-foreground-500'
                          }`}>
                            {done ? <CheckCircle2 size={14} /> : <Icon size={14} />}
                          </span>
                          <span className="min-w-0 flex-1">
                            <span className="block text-[9px] font-semibold uppercase tracking-wider text-foreground-400">{empty ? 'Not available yet' : !done && activity.activity_state === 'reading_viewed' ? `${label} (Viewed)` : label}</span>
                            <span className={`block truncate text-[13px] font-semibold leading-snug ${
                              done ? 'text-emerald-900' : isCurrent ? 'text-primary-700' : muted ? 'text-foreground-400' : 'text-foreground-800'
                            }`}>{activity.title}</span>
                          </span>
                          {done ? <CheckCircle2 size={15} className="shrink-0 text-emerald-600" /> : <ChevronRight size={15} className="shrink-0 text-foreground-400" />}
                        </button>
                      </li>
                    );
                  })}
                </ul>
              </div>
            ))}
          </aside>
        </div>
      )}
    </section>
  );
}

/** Placeholder cards shown while the free courses load — same shape as the
 *  programme catalogue's SubjectCardsSkeleton, using the bigger free grid. */
function FreeCoursesSkeleton() {
  return (
    <section className={`${styles.workspace} space-y-5`} role="status" aria-label="Loading your free courses">
      <header>
        <p className="text-xs font-semibold uppercase tracking-widest text-primary-600">My learning</p>
        <h2 className="mt-1 text-2xl font-bold text-foreground-900">Free courses</h2>
        <p className="mt-1 text-sm text-foreground-500">Getting your assigned courses ready…</p>
      </header>
      <div className={styles.freeGrid} aria-hidden="true">
        {[0, 1, 2].map((key) => (
          <div key={key} className={`${styles.card} ${styles.freeCard} ${styles.skeleton}`}>
            <div className={`${styles.cover} ${styles.coverLarge}`}><span className={styles.skeletonIcon} /><span className={styles.skeletonBadge} /></div>
            <div className={styles.cardBody}>
              <span className={`${styles.skeletonLine} ${styles.shortLine}`} />
              <div className={styles.cardTitle}><span className={styles.skeletonLine} /><span className={`${styles.skeletonLine} ${styles.mediumLine}`} /></div>
              <div className={styles.cardProgress}><span className={`${styles.skeletonLine} ${styles.mediumLine}`} /><span className={styles.skeletonTrack} /></div>
              <span className={styles.skeletonNext} />
              <span className={styles.skeletonAction} />
            </div>
          </div>
        ))}
      </div>
    </section>
  );
}

export function FreeCoursesTab({ kind, id, readOnly = false, catalogue }: { kind?: LearnerKind; id?: string; readOnly?: boolean; catalogue?: LiveLearnerReadResult<MyLearningCatalogue> }) {
  const location = useLocation();
  const navigate = useNavigate();
  const params = new URLSearchParams(location.search);
  const selected = params.get('course');
  const activeActivity = params.get('activity');
  const subjectLocation = (subjectId: string) => {
    const next = new URLSearchParams(location.search);
    for (const key of ['mode', 'course', 'module', 'activity', 'week']) next.delete(key);
    next.set('tab', 'modules');
    next.set('subject', subjectId);
    return { pathname: location.pathname, search: next.toString() };
  };
  const linkedSubject = (course: FreeCourseListItem) =>
    course.history?.id ?? null;
  const select = (courseId?: string, componentId?: string) => {
    const next = new URLSearchParams(location.search);
    for (const key of ['subject', 'module', 'week']) next.delete(key);
    next.set('mode', 'free');
    if (courseId) next.set('course', courseId); else next.delete('course');
    if (componentId) next.set('activity', componentId); else next.delete('activity');
    navigate({ pathname: location.pathname, search: next.toString() });
  };

  const identity = `${kind}:${id}`;
  const [certificateState, setCertificateState] = useState<CertificateConfig & { identity: string }>({ identity, template: null, csrfToken: '' });
  useEffect(() => {
    let disposed = false;
    setCertificateState({ identity, template: null, csrfToken: '' });
    if (kind && id) void fetchLearnerCertificateTemplate(kind, id).then(value => {
      if (!disposed) setCertificateState({ identity, template: value.template, csrfToken: value.csrfToken || '' });
    }).catch(() => { /* Certificate configuration does not gate learning. */ });
    return () => { disposed = true; };
  }, [kind, id, identity]);
  const certificate: CertificateConfig = certificateState.identity === identity ? certificateState : { template: null, csrfToken: '' };
  const [state, setState] = useState<{ identity: string; courses: FreeCourseSummary[] | null; error: string }>(
    () => ({ identity, courses: (kind && id ? peekLearnerFreeCourses(kind, id) : undefined) ?? null, error: '' }),
  );
  const [retry, setRetry] = useState(0);
  const detailIdentity = `${identity}:${selected || ''}`;
  const [detailState, setDetailState] = useState<{ identity: string; course: FreeCourse | null; error: string }>({
    identity: detailIdentity, course: null, error: '',
  });
  const [detailRetry, setDetailRetry] = useState(0);

  useEffect(() => {
    if (!kind || !id) return;
    let cancelled = false;
    setState((previous) => (previous.identity === identity ? previous : { identity, courses: peekLearnerFreeCourses(kind, id) ?? null, error: '' }));
    fetchLearnerFreeCourses(kind, id, retry > 0)
      .then((courses) => { if (!cancelled) setState({ identity, courses, error: '' }); })
      .catch((failure) => { if (!cancelled) setState({ identity, courses: null, error: failure instanceof Error ? failure.message : 'Could not load your free courses.' }); });
    return () => { cancelled = true; };
  }, [kind, id, identity, retry]);

  const assignments = state.identity === identity ? state.courses : null;
  const assignmentError = state.identity === identity ? state.error : '';
  const courses = useMemo(() => {
    const items = new Map<string, FreeCourseListItem>(assignments?.map(course => [course.freeCourseId, course]));
    for (const history of catalogue?.data?.modules ?? []) {
      if (!history.freeCourseId) continue;
      const assigned = items.get(history.freeCourseId);
      if (assigned && assigned.activityCount > 0) continue;
      items.set(history.freeCourseId, {
        freeCourseId: history.freeCourseId, courseName: history.title, description: '',
        coverImageUrl: history.cover ?? '', weekCount: 0,
        activityCount: history.activityCount, completedActivities: history.completedActivityCount,
        acceptedActualSeconds: assigned?.acceptedActualSeconds ?? (history.actualHours == null ? undefined : history.actualHours * 3600),
        progressPercentage: history.activityCount ? history.completedActivityCount / history.activityCount * 100 : 0, history,
      });
    }
    return [...items.values()];
  }, [assignments, catalogue?.data?.modules]);
  const error = assignmentError || catalogue?.error;
  const loading = (assignments === null && !assignmentError) || catalogue?.loading;
  const retryLoad = () => {
    if (assignmentError) setRetry(value => value + 1);
    if (catalogue?.error) catalogue?.refresh();
  };
  useEffect(() => {
    if (!kind || !id || !selected) return;
    let cancelled = false;
    setDetailState((previous) => previous.identity === detailIdentity
      ? previous : { identity: detailIdentity, course: null, error: '' });
    fetchLearnerFreeCourse(kind, id, selected, detailRetry > 0)
      .then((course) => { if (!cancelled) setDetailState({ identity: detailIdentity, course, error: '' }); })
      .catch((failure) => { if (!cancelled) setDetailState({ identity: detailIdentity, course: null, error: failure instanceof Error ? failure.message : 'Could not load this free course.' }); });
    return () => { cancelled = true; };
  }, [detailIdentity, detailRetry, id, kind, selected]);

  const resume = params.get('resume') === '1';
  useEffect(() => {
    if (!resume || selected || !courses?.length || error) return;
    const course = nextFreeCourse(courses);
    if (!course) return;
    const next = new URLSearchParams(location.search);
    next.delete('resume'); next.delete('activity'); next.set('course', course.freeCourseId);
    navigate({ pathname: location.pathname, search: next.toString() }, { replace: true });
  }, [courses, error, location.pathname, location.search, navigate, resume, selected]);

  // Completion overlay: seeded from the server flags, so a just-marked activity
  // shows its tick without waiting for a refetch. Reset when the learner changes.
  const [done, setDone] = useState<{ identity: string; ids: Set<string> }>({ identity, ids: new Set() });
  const [completingId, setCompletingId] = useState<string | null>(null);
  const [completeError, setCompleteError] = useState('');
  const doneIds = done.identity === identity ? done.ids : null;
  const isDone = (activity: FreeCourseActivity) => isFreeCourseActivityCompleted(activity) || Boolean(doneIds?.has(activity.componentId));
  const complete = (componentId: string) => {
    if (!kind || !id || completingId || readOnly) return;
    setCompletingId(componentId);
    setCompleteError('');
    markFreeCourseActivityComplete(kind, id, componentId)
      .then(() => noteDone(componentId))
      .catch((failure) => setCompleteError(failure instanceof Error ? failure.message : 'Could not save. Please try again.'))
      .finally(() => setCompletingId((current) => (current === componentId ? null : current)));
  };
  // A passed quiz is already recorded server-side by the submit endpoint, so this
  // only needs to reflect it in the local overlay (no extra POST).
  const noteDone = (componentId: string) => {
    const serverDone = detailState.course?.weeks.some((week) => week.activities.some(
      (activity) => activity.componentId === componentId && isFreeCourseActivityCompleted(activity),
    ));
    const alreadyDone = Boolean(serverDone) || Boolean(doneIds?.has(componentId));
    setDone((previous) => {
      const ids = new Set(previous.identity === identity ? previous.ids : []);
      ids.add(componentId);
      return { identity, ids };
    });
    if (!alreadyDone && selected) {
      setState((previous) => ({
        ...previous,
        courses: previous.courses?.map((course) => course.freeCourseId === selected ? {
          ...course,
          completedActivities: Math.min(course.activityCount, course.completedActivities + 1),
          progressPercentage: course.activityCount
            ? Math.round((Math.min(course.activityCount, course.completedActivities + 1) / course.activityCount) * 10000) / 100
            : 0,
        } : course) ?? null,
      }));
    }
  };

  // Stable per-course colour, independent of display order.
  const tones = useMemo(() => new Map(
    [...courses].sort((a, b) => a.freeCourseId.localeCompare(b.freeCourseId))
      .map((course, index) => [course.freeCourseId, CARD_TONES[index % CARD_TONES.length]] as const),
  ), [courses]);

  const activeSummary = selected ? courses?.find((course) => course.freeCourseId === selected) : undefined;
  const active = detailState.identity === detailIdentity ? detailState.course : null;
  const detailError = detailState.identity === detailIdentity ? detailState.error : '';

  if (loading && (!courses.length || (selected && !active))) return <FreeCoursesSkeleton />;
  const errorPanel = error ? <Panel><EmptyState size="sm" variant="error" title={error} action={<EmptyStateAction label="Retry" onClick={retryLoad} />} /></Panel> : null;
  if (!courses.length) return errorPanel ?? <Panel><EmptyState size="sm" title="No free courses yet" description="Free courses assigned to you will appear here." /></Panel>;

  if (selected && !activeSummary) {
    return <Panel><EmptyState size="sm" title="Course not available" description="This free course is no longer assigned to you." action={<EmptyStateAction label="Show your free courses" onClick={() => select()} />} /></Panel>;
  }

  if (activeSummary?.history) return <Navigate to={subjectLocation(activeSummary.history.id)} replace />;

  if (activeSummary && detailError) {
    return <Panel><EmptyState size="sm" variant="error" title={detailError} action={<EmptyStateAction label="Retry" onClick={() => setDetailRetry((value) => value + 1)} />} /></Panel>;
  }

  if (activeSummary && !active) {
    return <Panel><p role="status" className="p-6 text-sm text-foreground-500">Loading course content…</p></Panel>;
  }

  if (activeSummary && active) {
    return (
      <FreeCourseDetail
        course={active}
        tone={tones.get(active.freeCourseId) ?? 'purple'}
        kind={kind as LearnerKind}
        learnerId={id as string}
        activeId={activeActivity}
        isDone={isDone}
        onSelect={(componentId) => select(active.freeCourseId, componentId)}
        onComplete={complete}
        onQuizPassed={noteDone}
        completingId={completingId}
        completeError={completeError}
        onBack={() => select()}
        readOnly={readOnly}
        certificate={certificate}
      />
    );
  }

  return (
    <section className={`${styles.workspace} space-y-5`} aria-label="Your free courses" aria-busy={loading}>
      <header>
        <p className="text-xs font-semibold uppercase tracking-widest text-primary-600">My learning</p>
        <h2 className="mt-1 text-2xl font-bold text-foreground-900">Free courses</h2>
        <p className="mt-1 text-sm text-foreground-500">Standalone courses assigned to you. Open a course to continue your learning.</p>
      </header>
      {errorPanel}
      <div className={styles.freeGrid}>
        {courses.map(course => {
          const subject = linkedSubject(course);
          return <FreeCourseCard key={course.freeCourseId} course={course} tone={tones.get(course.freeCourseId) ?? 'purple'} readOnly={readOnly} isDone={isDone}
            onOpen={() => subject ? navigate(subjectLocation(subject)) : select(course.freeCourseId)}
            certificate={certificate} kind={kind} learnerId={id} />;
        })}
      </div>
    </section>
  );
}
