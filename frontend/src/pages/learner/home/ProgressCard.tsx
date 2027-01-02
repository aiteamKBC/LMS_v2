import type { CSSProperties } from 'react';
import { Link } from 'react-router-dom';
import { BarChart3, BookOpen, CalendarCheck2, FileText, ListChecks } from 'lucide-react';
import type { HomeProgress, HomeProgressCount } from '@/api/learnerOverview';
import { SkeletonBlock } from '@/components/feature/Skeletons';
import styles from './studentHome.module.css';
import type { useLectureProgress } from '@/hooks/useLectureProgress';
import { lectureProgressBreakdown } from '../attendance/lectureProgress';
import { FreeCourseProgressSummary } from '@/components/feature/FreeCourseProgressSummary';
import { formatProgrammePlannedHours, programmePlannedHoursLabel } from '../programmePlannedHours';

const numeric = new Intl.NumberFormat('en-GB', { maximumFractionDigits: 2 });
const hours = (value: number | null | undefined) => value == null ? '—' : `${numeric.format(value)} h`;
const day = (value: string) => new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC' }).format(new Date(`${value}T12:00:00Z`));

export function ProgressCard({ data, loading, error, refresh, dashboardHref, link = href => href, lectureRead }: {
  data?: HomeProgress; loading: boolean; error: string; refresh: () => void; dashboardHref: string;
  /** Names the learner in each row's URL (see homeData.withLearner). */
  link?: (href: string) => string;
  lectureRead: ReturnType<typeof useLectureProgress>;
}) {
  const progress = error ? undefined : data;
  // Until the first read lands, placeholders stand in for every figure rather than dashes.
  const pending = loading && !progress;
  const figure = (value: string, width = 'w-8') => pending
    ? <span aria-hidden="true" className={`kbc-skeleton inline-block h-3 ${width} rounded bg-background-200 animate-pulse align-middle`}/> : value;
  const otjh = progress?.otjh;
  const percent = otjh?.percent ?? null;
  const actualArc = Math.min(100, Math.max(0, percent ?? 0));
  const submittedArc = otjh?.planned && otjh.submitted != null ? Math.min(100 - actualArc, otjh.submitted / otjh.planned * 100) : 0;
  const count = (value: HomeProgressCount | null | undefined) => value ? `${numeric.format(value.completed)} of ${numeric.format(value.total)}` : '—';
  const lectures = lectureRead.progress;
  const rows = [
    { icon: ListChecks, value: progress?.activities, label: 'Activities completed', href: '/learner/my-learning' },
    { icon: FileText, value: progress?.assignments, label: 'Assignments completed', href: '/learner/monthly-submission' },
    { icon: CalendarCheck2, value: lectures ? { completed: lectures.attended, total: lectures.total } : null, label: 'Lectures attended', href: '/learner/attendance' },
    { icon: BookOpen, value: progress?.modules, label: 'Modules completed', href: '/learner/my-learning' },
  ];
  return <aside className={`${styles.card} ${styles.progress}`} aria-labelledby="home-progress-heading" aria-busy={loading}>
    <div className={styles.cardHeading}><h2 id="home-progress-heading"><BarChart3 aria-hidden="true"/>My Progress</h2><Link to={dashboardHref} aria-label="View all progress">View all</Link></div>
    <div className={styles.progressBody}>
      <div className={styles.progressSummary}>
        <div key={`${actualArc}:${submittedArc}`} className={`${styles.ring} kbc-animated-conic-ring ${pending ? 'animate-pulse' : ''}`} style={{ '--kbc-ring-target': `${actualArc}%`, '--kbc-ring-submitted-target': `${actualArc + submittedArc}%` } as CSSProperties}
          role={percent == null ? undefined : 'progressbar'} aria-label="OTJ progress"
          aria-valuenow={percent == null ? undefined : Math.min(100, percent)} aria-valuemin={0} aria-valuemax={100}
          aria-valuetext={`Completed (Actual): ${hours(otjh?.actual)}; Submitted: ${hours(otjh?.submitted)}; ${programmePlannedHoursLabel}: ${formatProgrammePlannedHours(otjh?.planned)}`}>
          <span><span>{pending ? null : percent == null ? '—' : <>{numeric.format(percent)}<small>%</small></>}</span></span>
        </div>
        <strong>OTJ Progress</strong>
        <dl className={styles.hourLegend}>
          <div><dt><i className={styles.actualDot}/>Completed (Actual)</dt><dd>{figure(hours(otjh?.actual))}</dd></div>
          <div><dt title="Assignment and extra activity hours awaiting tutor review"><i className={styles.submittedDot}/>Submitted</dt><dd>{figure(hours(otjh?.submitted))}</dd></div>
          <div><dt>{programmePlannedHoursLabel}</dt><dd>{figure(formatProgrammePlannedHours(otjh?.planned))}</dd></div>
        </dl>
      </div>
      <div className={styles.progressDetails}>
        <p className={styles.progressPeriod}>{pending ? <SkeletonBlock className="h-3 w-32 mb-1"/> : progress?.period.start
          ? progress.period.start > progress.period.end ? <>Starts {day(progress.period.start)}</> : <>{day(progress.period.start)} – {day(progress.period.end)}</>
          : progress ? 'Start date unavailable' : 'Start date to this week'}</p>
        <ul>{rows.map((row, index) => <li key={row.label}>
          <Link to={link(row.href)}><span className={styles.progressIcon}><row.icon aria-hidden="true"/></span>
            <span><strong>{index === 2 ? lectureRead.loading ? <SkeletonBlock className="inline-block h-3 w-12"/> : count(row.value) : figure(count(row.value), 'w-12')}</strong> {row.label}
              {index === 2 && <small>Whole programme{lectures && <> · {lectures.percent == null ? 'No lectures scheduled' : `${lectures.percent}% attended`}<br/>{lectureProgressBreakdown(lectures)}</>}</small>}
              {(index === 0 || index === 3) && <small>Whole programme</small>}
              {index === 1 && <small>Period shown above</small>}</span>
          </Link>
        </li>)}</ul>
        {progress?.freeCourses !== undefined && <FreeCourseProgressSummary data={progress.freeCourses}
          href={link('/learner/my-learning?mode=free')} onRetry={refresh} />}
      </div>
    </div>
    {pending && <p className="sr-only" role="status">Loading progress…</p>}
    {error && <p className={styles.progressNote} role="alert">Progress unavailable. <button onClick={refresh}>Try again</button></p>}
    {!loading && !error && !progress && <p className={styles.progressNote}>Progress will appear when your learning plan is available.</p>}
    {progress && !progress.period.start && <p className={styles.progressNote}>A programme start date is needed for assignment period totals.</p>}
    {progress && <p className={styles.progressNote}>Programme totals include previous learning and undated activities.</p>}
    {!!otjh?.missingPlannedActivities && <p className={styles.progressNote}>Planned hours missing for {numeric.format(otjh.missingPlannedActivities)} activities.</p>}
    {lectureRead.error && <p className={styles.progressNote} role="alert">Lecture attendance unavailable. <button className={styles.retry} onClick={lectureRead.refresh}>Retry lecture attendance</button></p>}
  </aside>;
}
