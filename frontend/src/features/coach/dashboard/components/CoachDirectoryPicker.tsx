import { type ReactNode, useEffect, useMemo, useRef, useState } from 'react';
import { Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { Pagination } from '@/components/ui/Pagination';
import { AppIcon } from '@/components/feature/AppIcon';
import { EmptyState } from '@/components/ui/EmptyState';
import { fetchCoachDirectory, type CoachPerformanceSection, type CoachPerformanceMetrics, type DirectoryCoach } from '@/api/coachDirectory';
import styles from './CoachDirectoryPicker.module.css';

const EMPTY_VALUE = '--';
const PAGE_SIZE = 10;
const PERFORMANCE_SECTIONS: CoachPerformanceSection[] = ['reviews', 'otjh', 'attendance'];
const SECTION_LABELS = { reviews: 'Reviews and marking', otjh: 'OTJH', attendance: 'Attendance' };
const performanceKey = (email: string, section: CoachPerformanceSection) => `${section}:${email}`;
const hasOtjhData = (performance?: CoachPerformanceMetrics | null) => Boolean(performance &&
  (performance.otjhAvailable !== false || performance.otjh.unavailable !== undefined));

function mergePerformance(previous: CoachPerformanceMetrics | null | undefined, next: CoachPerformanceMetrics, section: CoachPerformanceSection): CoachPerformanceMetrics {
  const base = previous || { ...next, reviewsAvailable: false, otjhAvailable: false, attendanceRate: null, progressReviewRate: null };
  if (section === 'reviews') return { ...base, available: true, reviewsAvailable: true,
    pendingMarking: next.pendingMarking, completedReviews: next.completedReviews,
    progressReviews: next.progressReviews, monthlyCoaching: next.monthlyCoaching, progressReviewRate: next.progressReviewRate };
  if (section === 'otjh') return { ...base, available: true, otjhAvailable: next.otjhAvailable, otjh: next.otjh };
  return { ...base, available: true, attendanceRate: next.attendanceRate };
}

function initials(name: string, email: string) {
  const source = name.trim() || email.split('@')[0].replace(/[._-]+/g, ' ');
  const parts = source.split(/\s+/).filter(Boolean);
  if (!parts.length) return '?';
  return `${parts[0][0] || ''}${parts.length > 1 ? parts[parts.length - 1][0] || '' : ''}`.toUpperCase();
}

function matches(coach: DirectoryCoach, query: string) {
  const needle = query.trim().toLowerCase();
  return !needle || `${coach.name} ${coach.email}`.toLowerCase().includes(needle);
}

function shortName(name: string, email: string) {
  const value = name.trim() || email.split('@')[0];
  const parts = value.split(/\s+/).filter(Boolean);
  return parts.length > 1 ? `${parts[0]} ${parts[parts.length - 1][0]}.` : value;
}

function rateTone(rate: number | null) {
  if (rate === null) return undefined;
  if (rate >= 85) return 'positive';
  if (rate >= 70) return 'caution';
  return 'critical';
}

function Metric({ label, value, tone }: { label: string; value: string | number; tone?: string }) {
  return <div className={styles.metric}><span>{label}</span><strong data-tone={tone}>{value}</strong></div>;
}

function ChartPanel({ title, subtitle, children }: { title: string; subtitle: string; children: ReactNode }) {
  return <section className={styles.chartPanel}><div><h3>{title}</h3><p>{subtitle}</p></div><div className={styles.chart}>{children}</div></section>;
}

const tooltipStyle = { border: '1px solid #e6e0f1', borderRadius: 'var(--lms-radius, 16px)', boxShadow: '0 8px 22px rgba(35, 22, 70, .09)', fontSize: 12 };

/** Cross-coach performance view. Each card still opens that coach's read-only workspace. */
export function CoachDirectoryPicker({ onSelect, onDirectoryLoaded, onVisibleCoachesChange }: {
  onSelect: (coach: DirectoryCoach) => void;
  onDirectoryLoaded?: (coaches: DirectoryCoach[]) => void;
  onVisibleCoachesChange?: (coaches: DirectoryCoach[]) => void;
}) {
  const [coaches, setCoaches] = useState<DirectoryCoach[]>([]);
  const [countsAvailable, setCountsAvailable] = useState(true);
  const loadedPerformance = useRef(new Set<string>());
  const [failedPerformance, setFailedPerformance] = useState(new Set<string>());
  const [performanceLoading, setPerformanceLoading] = useState(false);
  const [pendingSections, setPendingSections] = useState(new Set<CoachPerformanceSection>());
  const [readyRevision, setReadyRevision] = useState<number | null>(null);
  const [reload, setReload] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [search, setSearch] = useState('');
  const [selectedCoach, setSelectedCoach] = useState('all');
  const [page, setPage] = useState(1);

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError(null);
    setReadyRevision(null);
    loadedPerformance.current.clear();
    setFailedPerformance(new Set());
    // StrictMode cleans up its first effect before this microtask runs. Avoid
    // sending that discarded request while retaining real unmount cancellation.
    Promise.resolve().then(() => {
      if (!controller.signal.aborted) return fetchCoachDirectory(controller.signal, { includePerformance: false });
    })
      .then(directory => {
        if (!directory || controller.signal.aborted) return;
        setCoaches(directory.coaches);
        onDirectoryLoaded?.(directory.coaches);
        setCountsAvailable(directory.caseloadCountsAvailable);
        // Older servers may still return all metrics with the roster.
        if (directory.performanceAvailable) {
          directory.coaches.forEach(coach => PERFORMANCE_SECTIONS.forEach(section =>
            loadedPerformance.current.add(performanceKey(coach.email, section))));
        }
        setReadyRevision(reload);
      })
      .catch(loadError => {
        if (controller.signal.aborted) return;
        setCoaches([]);
        setError(loadError instanceof Error ? loadError.message : 'Unable to load coach performance.');
      })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [onDirectoryLoaded, reload]);

  const filtered = useMemo(() => coaches.filter(coach => matches(coach, search)
    && (selectedCoach === 'all' || coach.email === selectedCoach)), [coaches, search, selectedCoach]);
  const totalPages = Math.max(1, Math.ceil(filtered.length / PAGE_SIZE));
  const currentPage = Math.min(page, totalPages);
  const visible = useMemo(() => filtered.slice((currentPage - 1) * PAGE_SIZE, currentPage * PAGE_SIZE), [filtered, currentPage]);

  // Calendar scope follows the cards, without refetching when metrics arrive.
  const visibleDirectory = JSON.stringify(loading || error ? [] : visible.map(({ id, name, email, caseloadCount, activeLearnerCount }) => (
    { id, name, email, caseloadCount, activeLearnerCount }
  )));
  useEffect(() => {
    onVisibleCoachesChange?.(JSON.parse(visibleDirectory) as DirectoryCoach[]);
  }, [visibleDirectory, onVisibleCoachesChange]);

  const visibleEmails = JSON.stringify(visible.map(coach => coach.email));
  useEffect(() => {
    if (loading || readyRevision !== reload) return;
    const visible = JSON.parse(visibleEmails) as string[];
    const batches = PERFORMANCE_SECTIONS.map(section => ({ section,
      emails: visible.filter(email => !loadedPerformance.current.has(performanceKey(email, section)))
    })).filter(batch => batch.emails.length);
    setPerformanceLoading(batches.length > 0);
    setPendingSections(new Set(batches.map(batch => batch.section)));
    if (!batches.length) return;
    const controller = new AbortController();
    // Each independent section can render immediately. A slow attendance
    // connection must not hold reviews, marking or hours in the same response.
    Promise.all(batches.map(async ({ section, emails }) => {
      const finish = (failed: string[]) => {
        emails.forEach(email => loadedPerformance.current.add(performanceKey(email, section)));
        setFailedPerformance(previous => new Set([...previous, ...failed.map(email => performanceKey(email, section))]));
        setPendingSections(previous => { const next = new Set(previous); next.delete(section); return next; });
      };
      try {
        await Promise.resolve();
        if (controller.signal.aborted) return;
        const directory = await fetchCoachDirectory(controller.signal, { coachEmails: emails, performanceSection: section });
        if (controller.signal.aborted) return;
        const results = new Map(directory.coaches.map(coach => [coach.email, coach.performance]));
        if (directory.performanceAvailable) setCoaches(previous => previous.map(coach => {
          const performance = results.get(coach.email);
          return performance?.available ? { ...coach, performance: mergePerformance(coach.performance, performance, section) } : coach;
        }));
        finish(emails.filter(email => !directory.performanceAvailable || !results.get(email)?.available));
      } catch {
        if (!controller.signal.aborted) finish(emails);
      }
    })).finally(() => {
      if (!controller.signal.aborted) setPerformanceLoading(false);
    });
    return () => controller.abort();
  }, [visibleEmails, loading, readyRevision, reload]);

  const failedSections = PERFORMANCE_SECTIONS.filter(section => visible.some(coach => failedPerformance.has(performanceKey(coach.email, section))));

  const chartData = useMemo(() => visible.filter(coach => coach.performance?.available).map(coach => ({
    name: shortName(coach.name, coach.email),
    engagement: coach.performance?.attendanceRate,
    completedReviews: coach.performance?.reviewsAvailable === false ? null : coach.performance?.completedReviews || 0,
    activeLearners: coach.activeLearnerCount,
    pendingMarking: coach.performance?.reviewsAvailable === false ? null : coach.performance?.pendingMarking || 0,
    onTrack: hasOtjhData(coach.performance) ? coach.performance?.otjh.onTrack || 0 : null,
    needAttention: hasOtjhData(coach.performance) ? coach.performance?.otjh.needAttention || 0 : null,
    atRisk: hasOtjhData(coach.performance) ? coach.performance?.otjh.atRisk || 0 : null,
    unavailable: hasOtjhData(coach.performance) ? coach.performance?.otjh.unavailable || 0 : null,
    prRequired: coach.performance?.reviewsAvailable === false ? null : coach.performance?.progressReviews.required || 0,
    prCompleted: coach.performance?.reviewsAvailable === false ? null : coach.performance?.progressReviews.completed || 0,
    prOverdue: coach.performance?.reviewsAvailable === false ? null : coach.performance?.progressReviews.overdue || 0,
    mcmRequired: coach.performance?.reviewsAvailable === false ? null : coach.performance?.monthlyCoaching.required || 0,
    mcmCompleted: coach.performance?.reviewsAvailable === false ? null : coach.performance?.monthlyCoaching.completed || 0,
    mcmOverdue: coach.performance?.reviewsAvailable === false ? null : coach.performance?.monthlyCoaching.overdue || 0,
  })), [visible]);

  const commonChart = <><CartesianGrid stroke="#eeeaf4" vertical={false} /><XAxis dataKey="name" tick={{ fontSize: 10, fill: '#817993' }} interval={0} angle={-25} textAnchor="end" height={48} /><YAxis tick={{ fontSize: 10, fill: '#817993' }} width={32} allowDecimals={false} /><Tooltip contentStyle={tooltipStyle} cursor={{ fill: '#f7f4fc' }} /></>;

  return (
    <section className={styles.dashboard} aria-label="Coaches performance dashboard">
      <div className={styles.toolbar}>
        <div className={styles.titleBlock}><h2>Coaches Performance</h2><p>Coaching caseload, engagement, review delivery and learner risk signals</p></div>
        <label data-search-field className={styles.search}>
          <AppIcon className="ri-search-line" /><span className="sr-only">Search associate or coach</span>
          <input value={search} onChange={event => { setSearch(event.target.value); setPage(1); }} placeholder="Search associate or coach" />
        </label>
      </div>
      <button type="button" disabled={loading || performanceLoading} onClick={() => setReload(value => value + 1)} className="mt-3 rounded-lg border border-foreground-200 bg-white px-3 py-1.5 text-xs font-semibold disabled:opacity-50">{loading || performanceLoading ? 'Loading performance…' : 'Refresh performance'}</button>

      {!loading && !error && coaches.length > 0 && <div className={styles.coachFilters} aria-label="Filter by coach">
        <button type="button" data-active={selectedCoach === 'all'} onClick={() => { setSelectedCoach('all'); setPage(1); }}>All</button>
        {coaches.map(coach => <button key={coach.email} type="button" data-active={selectedCoach === coach.email} onClick={() => { setSelectedCoach(coach.email); setPage(1); }}>{coach.name || coach.email}</button>)}
      </div>}

      <div className={styles.sectionLabel}><span>COACHES</span></div>
      {loading && <div className={styles.cardGrid}>{Array.from({ length: 10 }, (_, key) => <div key={key} className={styles.skeleton} />)}</div>}
      {!loading && error && <div className={styles.error}>{error}</div>}
      {!loading && !error && !coaches.length && <EmptyState variant="empty" icon="ri-group-line" title="No coach accounts yet" description="Grant Coach access from the Users directory and they will appear here." />}
      {!loading && !error && coaches.length > 0 && !filtered.length && <EmptyState variant="no-matches" title="No coach matches your search" description={`Nobody matches "${search.trim()}". Try a different name or email.`} />}

      {!loading && !error && visible.length > 0 && <>
        <div className={styles.cardGrid}>
          {visible.map(coach => {
            const performance = coach.performance?.available ? coach.performance : null;
            const otjhTotal = hasOtjhData(performance) && performance ? performance.otjh.onTrack + performance.otjh.needAttention + performance.otjh.atRisk + (performance.otjh.unavailable || 0) : 0;
            return <button key={coach.email} type="button" onClick={() => onSelect(coach)} className={styles.coachCard} aria-label={`Open ${coach.name || coach.email} workspace`}>
              <div className={styles.cardHeader}>
                <span className={styles.avatar}>{initials(coach.name, coach.email)}</span>
                <span className={styles.coachIdentity}><strong>{coach.name || coach.email}</strong><small>{countsAvailable ? `${coach.activeLearnerCount} learners` : 'Learner count unavailable'}</small></span>
                <AppIcon className="ri-arrow-right-line" />
              </div>
              <div className={styles.metricsGrid}>
                <Metric label="LEARNERS" value={countsAvailable ? coach.activeLearnerCount : EMPTY_VALUE} />
                <Metric label="ATTENDANCE" value={performance?.attendanceRate === null || !performance ? EMPTY_VALUE : `${performance.attendanceRate}%`} tone={rateTone(performance?.attendanceRate ?? null)} />
                <Metric label="PR RATE" value={performance?.progressReviewRate === null || performance?.progressReviewRate === undefined ? EMPTY_VALUE : `${performance.progressReviewRate}%`} tone={rateTone(performance?.progressReviewRate ?? null)} />
                <Metric label="OTJH RISK" value={hasOtjhData(performance) ? performance?.otjh.atRisk ?? EMPTY_VALUE : EMPTY_VALUE} tone={!hasOtjhData(performance) ? undefined : performance?.otjh.atRisk ? 'critical' : 'positive'} />
                <Metric label="PENDING" value={performance?.reviewsAvailable === false ? EMPTY_VALUE : performance?.pendingMarking ?? EMPTY_VALUE} tone={performance?.pendingMarking ? 'caution' : 'positive'} />
              </div>
              <div className={styles.otjhLabel}>OTJH{hasOtjhData(performance) && Boolean(performance?.otjh.unavailable) && ` · ${performance?.otjh.unavailable} unavailable`}</div>
              <div className={styles.riskBar} aria-label={otjhTotal ? `${performance?.otjh.onTrack} on track, ${performance?.otjh.needAttention} need attention, ${performance?.otjh.atRisk} at risk, ${performance?.otjh.unavailable || 0} unavailable` : 'OTJH status unavailable'}>
                {otjhTotal > 0 ? <><span className={styles.onTrack} style={{ flex: performance?.otjh.onTrack || 0 }} /><span className={styles.needAttention} style={{ flex: performance?.otjh.needAttention || 0 }} /><span className={styles.atRisk} style={{ flex: performance?.otjh.atRisk || 0 }} /><span style={{ flex: performance?.otjh.unavailable || 0, background: '#a9b4c7' }} /></> : <span className={styles.unavailableBar} />}
              </div>
            </button>;
          })}
        </div>
        {totalPages > 1 && <Pagination page={currentPage} totalPages={totalPages} total={filtered.length} pageSize={PAGE_SIZE} onPageChange={setPage} noun="coaches" className={styles.pagination} />}
        {!countsAvailable && <p className={styles.notice}>Caseload numbers are unavailable right now. The coach list itself is current.</p>}
        {failedSections.length > 0 && <p role="alert" className={styles.notice}>Performance figures could not be loaded: {failedSections.map(section => SECTION_LABELS[section]).join(', ')}. Refresh to try again.</p>}
        {pendingSections.size > 0 && chartData.length > 0 && <p role="status" className={styles.notice}>Still loading: {[...pendingSections].map(section => SECTION_LABELS[section]).join(', ')}.</p>}

        <div className={styles.sectionLabel}><span>ANALYTICS CHARTS</span></div>
        {chartData.length ? <div className={styles.chartGrid}>
          <ChartPanel title="Engagement by coach" subtitle="Average verified learner attendance">{chartData.some(row => row.engagement != null) ? <ResponsiveContainer width="100%" height="100%"><BarChart data={chartData}>{commonChart}<Bar dataKey="engagement" name="Engagement %" fill="#5546e8" radius={[4, 4, 0, 0]} /></BarChart></ResponsiveContainer> : <p className={styles.notice}>{pendingSections.has('attendance') ? 'Loading attendance…' : 'Attendance data is unavailable.'}</p>}</ChartPanel>
          <ChartPanel title="Completed reviews" subtitle="Completed progress and monthly coaching reviews"><ResponsiveContainer width="100%" height="100%"><BarChart data={chartData}>{commonChart}<Bar dataKey="completedReviews" name="Completed reviews" fill="#1098ad" radius={[4, 4, 0, 0]} /></BarChart></ResponsiveContainer></ChartPanel>
          <ChartPanel title="OTJH risk spread" subtitle="On Track / Need Attention / At Risk / Unavailable by coach">{chartData.some(row => row.onTrack != null) ? <ResponsiveContainer width="100%" height="100%"><BarChart data={chartData}>{commonChart}<Legend wrapperStyle={{ fontSize: 10 }} /><Bar dataKey="onTrack" name="On Track" stackId="otjh" fill="#18a558" /><Bar dataKey="needAttention" name="Need Attention" stackId="otjh" fill="#ef8b00" /><Bar dataKey="atRisk" name="At Risk" stackId="otjh" fill="#ed3434" /><Bar dataKey="unavailable" name="Unavailable" stackId="otjh" fill="#a9b4c7" /></BarChart></ResponsiveContainer> : <p className={styles.notice}>{pendingSections.has('otjh') ? 'Loading OTJH…' : 'OTJH data is unavailable.'}</p>}</ChartPanel>
          <ChartPanel title="Current workload" subtitle="Active learners compared with evidence awaiting marking"><ResponsiveContainer width="100%" height="100%"><BarChart data={chartData}>{commonChart}<Legend wrapperStyle={{ fontSize: 10 }} /><Bar dataKey="activeLearners" name="Active learners" fill="#1098ad" radius={[3, 3, 0, 0]} /><Bar dataKey="pendingMarking" name="Pending marking" fill="#ed3434" radius={[3, 3, 0, 0]} /></BarChart></ResponsiveContainer></ChartPanel>
          <ChartPanel title="Progress review performance" subtitle="Required vs completed vs overdue · 12 weeks"><ResponsiveContainer width="100%" height="100%"><BarChart data={chartData}>{commonChart}<Legend wrapperStyle={{ fontSize: 10 }} /><Bar dataKey="prRequired" name="Required" fill="#a9b4c7" /><Bar dataKey="prCompleted" name="Completed" fill="#18a558" /><Bar dataKey="prOverdue" name="Overdue" fill="#ed3434" /></BarChart></ResponsiveContainer></ChartPanel>
          <ChartPanel title="MCM performance" subtitle="Required vs completed vs overdue · 4 weeks"><ResponsiveContainer width="100%" height="100%"><BarChart data={chartData}>{commonChart}<Legend wrapperStyle={{ fontSize: 10 }} /><Bar dataKey="mcmRequired" name="Required" fill="#a9b4c7" /><Bar dataKey="mcmCompleted" name="Completed" fill="#1098ad" /><Bar dataKey="mcmOverdue" name="Overdue" fill="#ed3434" /></BarChart></ResponsiveContainer></ChartPanel>
        </div> : <div className={styles.analyticsEmpty}>{performanceLoading ? 'Loading performance for these coaches…' : 'Performance data is currently unavailable. Use Refresh performance to try again.'}</div>}
      </>}
    </section>
  );
}
