import { useId, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { isMadeUpLecture, isManuallyConfirmedLecture, type AttendanceLecture } from '@/api/attendanceLectures';
import { AppIcon } from '@/components/feature/AppIcon';
import { EmptyState } from '@/components/ui/EmptyState';
import { PageTabs, type PageTabItem } from '@/components/ui/PageTabs';
import { Panel } from '@/components/ui/Panel';
import { StatusBadge } from '@/components/ui/StatusBadge';
import type { StatusTone } from '@/lib/statusTone';
import styles from '../attendance.module.css';
import { isLectureJoinable, lectureJoinUrl, useLectureClock } from '../liveLecture';
import { isAbsentLecture, isAttendedLecture, lectureCounts } from '../lectureCounts';

export type AttendanceFilter = 'all' | 'attended' | 'absent' | 'covered' | 'upcoming';
const STATUS: Record<AttendanceLecture['status'], { label: string; tone: StatusTone }> = {
  completed: { label: 'Attended', tone: 'positive' }, late: { label: 'Late', tone: 'caution' },
  absent: { label: 'Missed', tone: 'critical' }, cancelled: { label: 'Cancelled', tone: 'neutral' }, upcoming: { label: 'Upcoming', tone: 'info' },
  unmarked: { label: 'Unmarked', tone: 'neutral' },
  awaiting_recording: { label: 'Awaiting recording', tone: 'neutral' },
  in_progress: { label: 'In progress', tone: 'info' }, pending: { label: 'Awaiting attendance', tone: 'neutral' },
};
const shortDate = (date: string | null | undefined) => date && /^\d{4}-\d{2}-\d{2}$/.test(date)
  ? new Date(`${date}T00:00:00`).toLocaleDateString('en-GB', { day: 'numeric', month: 'short' }) : '';

/** One final outcome per lecture, plus at most one detail worth showing. */
function lectureOutcome(row: AttendanceLecture): {
  madeUp: boolean; alternative: boolean; catchupBooked: boolean;
  detail: { label: string; tone: StatusTone } | null; plan?: string; upcomingReport?: boolean;
} {
  const method = row.recovery?.method;
  const alternative = method === 'alternative';
  const madeUp = isMadeUpLecture(row);
  const when = shortDate(row.recovery?.date);
  if (madeUp) {
    return { madeUp, alternative, catchupBooked: false,
      detail: { label: alternative ? 'Alternative session' : when ? `Catch-up · ${when}` : 'Catch-up', tone: 'neutral' } };
  }
  if (isManuallyConfirmedLecture(row)) {
    return { madeUp: false, alternative: false, catchupBooked: false,
      detail: { label: 'Attendance confirmed manually', tone: 'neutral' } };
  }
  // The learner's chosen make-up plan for a reported lecture that has not happened yet.
  const plan = alternative ? 'Alternative session booked'
    : method === 'catch-up' && when ? `Catch-up booked · ${when}`
      : method === 'recorded' ? 'Watch the recording' : undefined;
  if (row.status === 'absent') {
    const catchupBooked = method === 'catch-up' && row.catchupStatus === 'pending';
    const detail: { label: string; tone: StatusTone } = row.catchupStatus === 'missed' ? { label: 'Catch-up missed', tone: 'critical' }
      : catchupBooked ? { label: when ? `Catch-up booked · ${when}` : 'Catch-up booked', tone: 'caution' }
        : alternative ? { label: 'Alternative session booked', tone: 'caution' }
          : row.catchupStatus === 'completed' ? { label: 'Catch-up completed', tone: 'positive' }
            : { label: 'Make-up needed', tone: 'caution' };
    return { madeUp, alternative, catchupBooked, detail };
  }
  const reported = row.absenceReport && ['upcoming', 'in_progress', 'pending', 'unmarked'].includes(row.status);
  return { madeUp, alternative, catchupBooked: false, plan, upcomingReport: Boolean(reported),
    detail: reported ? { label: 'Absence reported', tone: 'neutral' } : null };
}

const monthKey = (date: string) => /^\d{4}-\d{2}-\d{2}$/.test(date) && !Number.isNaN(new Date(`${date}T00:00:00`).getTime()) ? date.slice(0, 7) : 'undated';
const monthLabel = (month: string) => month === 'undated' ? 'Date not recorded' : new Date(`${month}-01T00:00:00`).toLocaleDateString('en-GB', { month: 'long', year: 'numeric' });

function sessionCountLabel(rows: AttendanceLecture[]) {
  const additional = rows.filter(row => row.countsTowardLectureProgress === false).length;
  const lectures = rows.length - additional;
  return `${lectures} ${lectures === 1 ? 'lecture' : 'lectures'}${additional ? ` · ${additional} additional ${additional === 1 ? 'session' : 'sessions'}` : ''}`;
}

export default function AttendanceLectureList({ lectures, moduleId, onModuleChange, filter, onFilterChange, tabs, onOpen, onReport, onCatchup }: {
  lectures: AttendanceLecture[];
  moduleId: string; onModuleChange: (id: string) => void;
  filter: AttendanceFilter; onFilterChange: (filter: AttendanceFilter) => void;
  tabs: PageTabItem[];
  onOpen: (lecture: AttendanceLecture) => void;
  onReport: (lecture: AttendanceLecture) => void;
  onCatchup: (lecture: AttendanceLecture) => void;
}) {
  const now = useLectureClock(lectures);
  const [search, setSearch] = useState('');
  const [month, setMonth] = useState('all');
  const [order, setOrder] = useState('newest');
  const [groupByMonth, setGroupByMonth] = useState(false);
  const [monthExpansion, setMonthExpansion] = useState<Record<string, boolean>>({});
  const displayLectures = useMemo(() => lectures.filter(row => row.status !== 'cancelled'), [lectures]);
  const hasAdditionalSessions = displayLectures.some(row => row.countsTowardLectureProgress === false);
  const months = useMemo(() => [...new Set(displayLectures.map(row => monthKey(row.date)))].sort((a, b) =>
    a === 'undated' ? 1 : b === 'undated' ? -1 : b.localeCompare(a)), [displayLectures]);
  const selectedMonth = months.includes(month) ? month : 'all';
  const filtered = useMemo(() => {
    const query = search.trim().toLowerCase();
    return displayLectures.filter(row => {
      const matches = filter === 'all' || (filter === 'attended' ? isAttendedLecture(row) :
        filter === 'absent' ? isAbsentLecture(row) :
        filter === 'covered' ? row.catchupStatus === 'completed' : row.status === filter);
      return matches && (selectedMonth === 'all' || monthKey(row.date) === selectedMonth) &&
        `${row.title} ${row.module} ${row.contentSummary} ${row.ksbs.join(' ')}`.toLowerCase().includes(query);
    }).sort((a, b) => {
      // Keep unknown dates last in both directions; sort the copy, never the cached response.
      const aUnknown = monthKey(a.date) === 'undated';
      const bUnknown = monthKey(b.date) === 'undated';
      if (aUnknown !== bUnknown) return aUnknown ? 1 : -1;
      const byDate = `${a.date} ${a.startTime}`.localeCompare(`${b.date} ${b.startTime}`);
      return (order === 'newest' ? -byDate : byDate) || a.title.localeCompare(b.title) || a.id.localeCompare(b.id);
    });
  }, [displayLectures, filter, selectedMonth, search, order]);
  const groups = useMemo(() => {
    const byMonth = new Map<string, AttendanceLecture[]>();
    for (const row of filtered) {
      const key = monthKey(row.date);
      if (!byMonth.has(key)) byMonth.set(key, []);
      byMonth.get(key)!.push(row);
    }
    return [...byMonth];
  }, [filtered]);
  // Reveal matching sessions during search/status filtering, and keep the initial view compact.
  const expandedByDefault = !!search.trim() || filter !== 'all' || selectedMonth !== 'all';
  const isExpanded = (key: string) => monthExpansion[key] ?? (expandedByDefault || key === groups[0]?.[0]);
  const allExpanded = groups.every(([key]) => isExpanded(key));
  const hasFilters = moduleId !== 'all' || selectedMonth !== 'all' || filter !== 'all' || !!search;
  const clearFilters = () => {
    onModuleChange('all'); onFilterChange('all'); setMonth('all'); setSearch(''); setMonthExpansion({});
  };

  return <Panel className={styles.lectureList}>
      <div className={styles.listHeading}>
        <h2><span className={styles.sectionIcon}><AppIcon className="ri-presentation-line" /></span>{hasAdditionalSessions ? 'Lectures & additional sessions' : 'Lectures'}</h2>
        <span className={styles.headingRule} aria-hidden="true" />
        <Link to="/learner/my-learning">View all modules <span aria-hidden="true">→</span></Link>
      </div>
      {hasAdditionalSessions && <p className={styles.rateDescription}>The register and its filters include additional sessions. Lecture attendance totals exclude them.</p>}
      <details className={styles.filterPanel}>
        <summary><AppIcon className="ri-filter-3-line" />Search &amp; filters{hasFilters && <span className={styles.activeFilter}>Filters applied</span>}</summary>
      <div className={styles.controls}>
        <label className={styles.searchField}><span>Search lectures</span>
          <span data-search-field className={styles.searchInput}><AppIcon className="ri-search-line" />
            <input value={search} onChange={event => { setSearch(event.target.value); setMonthExpansion({}); }} placeholder="Lecture, content or KSB…" />
          </span>
        </label>
        <label><span>Month</span><select aria-label="Month" value={selectedMonth} onChange={event => { setMonth(event.target.value); setMonthExpansion({}); }}>
          <option value="all">All months</option>{months.map(value => <option key={value} value={value}>{monthLabel(value)}</option>)}
        </select></label>
        <label><span>Sort by</span><select aria-label="Sort by" value={order} onChange={event => { setOrder(event.target.value); setMonthExpansion({}); }}>
          <option value="newest">Newest first</option><option value="oldest">Oldest first</option>
        </select></label>
      </div>
      <div className={styles.filterFooter}>
        <PageTabs items={tabs} value={filter} onChange={value => { onFilterChange(value as AttendanceFilter); setMonthExpansion({}); }} label="Filter lectures" className={styles.statusFilters} />
        {hasFilters && <button type="button" onClick={clearFilters} className={styles.clearFilters}>Clear filters</button>}
      </div>
      </details>
    <div className={styles.resultsHeader} aria-label="Lecture results">
      <p role="status">{sessionCountLabel(filtered)}{groups.length > 0 && ` · ${groups.length} ${groups.length === 1 ? 'month' : 'months'}`}</p>
      <div className={styles.viewControls}>
      <button type="button" className={styles.expandMonths} aria-pressed={groupByMonth} onClick={() => setGroupByMonth(value => !value)}><AppIcon className="ri-calendar-2-line" />Group by month</button>
      {groupByMonth && groups.length > 0 && <button type="button" className={styles.expandMonths}
        onClick={() => setMonthExpansion(Object.fromEntries(groups.map(([key]) => [key, !allExpanded])))}>
        <AppIcon className={allExpanded ? 'ri-arrow-up-s-line' : 'ri-arrow-down-s-line'} />{allExpanded ? 'Collapse all months' : 'Expand all months'}
      </button>}
      </div>
    </div>
    {!filtered.length ? <div><EmptyState size="sm" title={hasFilters || lectures.length ? 'No lectures match this filter' : 'No lectures yet'}
      description={hasFilters || lectures.length ? 'Try another module, month, status or search.' : 'Your lectures will appear here when they are scheduled or recorded.'} />
      {hasFilters && <button type="button" className={styles.clearFilters} onClick={clearFilters}>Show all lectures</button>}
    </div> : <div className={styles.lectureTable} role="region" aria-label="Lecture register" tabIndex={0}>
      <div className={styles.tableHeading} aria-hidden="true">
        <span>Lecture</span><span>Date &amp; Time</span><span>Hours</span><span>Key Content</span><span>KSBs</span><span>Status</span><span>Attendance action</span><span>Activities</span>
      </div>
      {groupByMonth ? <ol className={styles.monthList} aria-label="Lectures by month">
      {groups.map(([key, rows]) => <li key={key}><MonthGroup now={now} month={key} rows={rows} expanded={isExpanded(key)}
        onToggle={() => setMonthExpansion(previous => ({ ...previous, [key]: !isExpanded(key) }))} onOpen={onOpen} onReport={onReport} onCatchup={onCatchup} /></li>)}
    </ol> : <ol className={styles.flatList} aria-label="Lectures">{filtered.map(row => <li key={row.id}><LectureRow now={now} row={row} onOpen={onOpen} onReport={onReport} onCatchup={onCatchup} /></li>)}</ol>}
    </div>}
  </Panel>;
}

function MonthGroup({ now, month, rows, expanded, onToggle, onOpen, onReport, onCatchup }: {
  now: number;
  month: string; rows: AttendanceLecture[]; expanded: boolean; onToggle: () => void;
  onOpen: (row: AttendanceLecture) => void; onReport: (row: AttendanceLecture) => void; onCatchup: (row: AttendanceLecture) => void;
}) {
  const contentId = useId();
  const label = monthLabel(month);
  const { attended, absent, upcoming } = lectureCounts(rows);
  return <div className={styles.monthPanel}>
    <h3 className={styles.monthHeading}><button type="button" className={styles.monthToggle} aria-label={label}
      aria-expanded={expanded} aria-controls={contentId} onClick={onToggle}>
      <span className={styles.monthIdentity}><AppIcon className="ri-calendar-2-line" /><span>{label}<span className={styles.monthCount}>{sessionCountLabel(rows)}</span></span></span>
      <span className={styles.monthSummary}>
        {attended > 0 && <span>{attended} attended</span>}
        {absent > 0 && <span className={styles.monthAbsent}>{absent} absent</span>}
        {upcoming > 0 && <span>{upcoming} upcoming</span>}
      </span>
      <AppIcon className={`ri-arrow-down-s-line ${styles.monthChevron}`} />
    </button></h3>
    <div id={contentId} hidden={!expanded}>
      {expanded && <ol aria-label={`${label} lectures`}>{rows.map(row => <li key={row.id}><LectureRow now={now} row={row} onOpen={onOpen} onReport={onReport} onCatchup={onCatchup} /></li>)}</ol>}
    </div>
  </div>;
}

const minutesLabel = (seconds: number) => {
  const minutes = Math.round(seconds / 60);
  return minutes >= 60 ? `${Math.floor(minutes / 60)}h${minutes % 60 ? ` ${minutes % 60}m` : ''}` : `${minutes} min`;
};

/** How much of the lecture recording the learner has played (informational; it does not make the lecture up). */
function watchedLabel(watched = 0, length = 0) {
  if (watched < 60) return 'Not watched yet';
  const seen = length > 0 ? Math.min(watched, length) : watched;
  return length > 0 ? `Watched ${minutesLabel(seen)} of ${minutesLabel(length)}` : `Watched ${minutesLabel(seen)}`;
}

const PLAN_COPY: Record<string, { label: string; join: string; icon: string }> = {
  'catch-up': { label: 'Catch-up session', join: 'Join catch-up', icon: 'ri-calendar-event-line' },
  alternative: { label: 'Alternative session', join: 'Join alternative session', icon: 'ri-calendar-event-line' },
  recorded: { label: 'Watch the recording', join: 'Watch the recording', icon: 'ri-play-circle-line' },
};

function RecoveryPlanLink({ recovery, recordingHref }: { recovery: NonNullable<AttendanceLecture['recovery']>; recordingHref?: string }) {
  const copy = PLAN_COPY[recovery.method] || PLAN_COPY['catch-up'];
  const date = recovery.date ? new Date(`${recovery.date}T00:00:00`).toLocaleDateString('en-GB', { weekday: 'short', day: 'numeric', month: 'short' }) : '';
  const time = recovery.startTime ? `${recovery.startTime}${recovery.endTime && recovery.method !== 'recorded' ? `–${recovery.endTime}` : ''}` : '';
  const when = [date, time].filter(Boolean).join(' · ');
  const details = <>
    <AppIcon className={recovery.joinUrl ? 'ri-video-chat-line' : copy.icon} />
    <span className={styles.alternativeText}>
      <strong>{recovery.joinUrl ? copy.join : copy.label}</strong>
      {recovery.method === 'recorded' && when && <span>{recovery.ended ? 'Planned for' : 'Planned'}</span>}
      {when && <span>{when}</span>}
      {recovery.group && <span>{recovery.group}</span>}
      {recovery.method === 'recorded' && <span className={styles.watchProgress}>{watchedLabel(recovery.watchedSeconds, recovery.recordingSeconds)}</span>}
    </span>
  </>;
  // Live now: straight into Teams. A recording opens the lecture's own component (its recording
  // is shown there); otherwise open the plan in the calendar (details and Join).
  const to = recovery.method === 'recorded' && recordingHref ? recordingHref
    : `/learner/calendar?event=${encodeURIComponent(recovery.calendarKey || '')}`;
  return recovery.joinUrl
    ? <a className={styles.alternativeLink} href={recovery.joinUrl} target="_blank" rel="noopener noreferrer">{details}</a>
    : <Link className={styles.alternativeLink} to={to}>{details}</Link>;
}

function LectureRow({ now, row, onOpen, onReport, onCatchup }: { now: number; row: AttendanceLecture; onOpen: (row: AttendanceLecture) => void; onReport: (row: AttendanceLecture) => void; onCatchup: (row: AttendanceLecture) => void }) {
  const titleId = useId();
  const activityHelpId = `${titleId}-activity-help`;
  const hasSessionActivity = Boolean(row.componentHref?.trim());
  const joinable = isLectureJoinable(row, now);
  const joinUrl = lectureJoinUrl(row);
  const date = monthKey(row.date) === 'undated' ? null : new Date(`${row.date}T00:00:00`);
  const outcome = lectureOutcome(row);
  // A booked plan the learner can still go to: open it in the calendar, or join it when live.
  // A recording can be watched at any time, so its card stays after the planned time passes.
  const planOpen = Boolean(row.recovery?.calendarKey && (!row.recovery.ended || row.recovery.method === 'recorded') && !outcome.madeUp
    && row.catchupStatus !== 'missed' && (row.status === 'absent' || outcome.upcomingReport));
  return <article aria-labelledby={titleId} className={styles.lectureRow} data-status={row.status}>
    <div className={styles.lectureInfo}>
      <span className={styles.lectureIcon} aria-hidden="true"><AppIcon className={row.source === 'microsoft-teams' ? 'ri-vidicon-line' : 'ri-book-open-line'} /></span>
      <div><h4 id={titleId}>{row.title}</h4><p className={styles.moduleName}>{row.module}</p>
        {row.countsTowardLectureProgress === false && <p className={styles.additionalSession}>Additional session — excluded from lecture attendance totals</p>}
      </div>
    </div>
    <div className={styles.lectureDate} data-label="Date & Time">
      <time dateTime={date ? row.date : undefined}>{date?.toLocaleDateString('en-GB', { weekday: 'short', day: 'numeric', month: 'short', year: 'numeric' }) || 'Date not recorded'}</time>
      <span className={styles.sessionTime}>{row.startTime || 'Time not recorded'}{row.endTime ? ` – ${row.endTime}` : ''}</span>
    </div>
    <div className={styles.lectureHours} data-label="Hours">{row.durationMinutes == null ? <span title="Duration not recorded">—</span> : Number((row.durationMinutes / 60).toFixed(2))}</div>
    <div className={styles.lectureContent} data-label="Key Content">{row.contentSummary || <span className={styles.unmapped}>Content not recorded</span>}</div>
    <div className={styles.lectureKsbs} data-label="KSBs"><KsbChips row={row} /></div>
    <div className={styles.lectureStatus} data-label="Status">
      <StatusBadge className={row.attendanceBasis || row.status === 'awaiting_recording' ? 'border-pink-200 bg-pink-100 text-pink-800 dark:border-pink-800 dark:bg-pink-950 dark:text-pink-200' : undefined} {...(row.attendanceBasis === 'recorded' ? { label: 'Completed by recording', tone: 'positive' as StatusTone }
        : outcome.madeUp ? { label: 'Made up', tone: 'positive' as StatusTone } : STATUS[row.status])} />
      {outcome.detail && <StatusBadge tone={outcome.detail.tone} label={outcome.detail.label} />}
    </div>
    <div className={styles.lectureAttendanceAction} data-label="Attendance action">
      {outcome.madeUp ? <span className={styles.unmapped}>{outcome.alternative ? 'Made up via alternative' : 'Made up via catch-up'}</span>
        : planOpen && row.recovery ? <div className={styles.planStack}>
            <RecoveryPlanLink recovery={row.recovery} recordingHref={row.componentHref} />
            {/* A booked catch-up can be moved; a recording plan does not make the lecture up. */}
            {row.status === 'absent' && row.recovery.method !== 'alternative' && <button type="button" className={styles.planSecondary} onClick={() => onCatchup(row)}>
              {row.recovery.method === 'catch-up' ? 'Change catch-up' : 'Book catch-up'}</button>}
          </div>
        : row.status === 'absent' && row.catchupStatus !== 'completed' ? <button type="button" className={styles.catchupButton} onClick={() => onCatchup(row)}><AppIcon className="ri-calendar-event-line" />{outcome.catchupBooked ? 'Change catch-up' : 'Book Catchup Session'}</button>
        : row.canReportAbsence ? <button type="button" className={styles.reportButton} onClick={() => onReport(row)}><AppIcon className="ri-calendar-close-line" />Report Absence</button>
        : outcome.upcomingReport && row.recovery?.method === 'catch-up' && !row.recovery.date
          ? <button type="button" className={styles.catchupButton} onClick={() => onCatchup(row)}><AppIcon className="ri-calendar-event-line" />Book Catchup Session</button>
        : outcome.upcomingReport && outcome.plan ? <span className={styles.unmapped}>{outcome.plan}</span>
        : <span className={styles.unmapped}>{row.absenceReport && !['completed', 'late'].includes(row.status) ? 'Absence reported' : '—'}</span>}
    </div>
    <div className={styles.lectureActions}>
      {row.status === 'cancelled' ? <span className={styles.unmapped}>—</span>
        : joinable ? joinUrl ? <a className={`primary-action ${styles.activityButton}`} href={joinUrl} target="_blank" rel="noopener noreferrer">Join session<AppIcon className="ri-video-chat-line" /></a>
        : <button type="button" className={`primary-action ${styles.activityButton}`} disabled title="The joining link is not available yet.">Join session</button>
        : <button type="button" className={`primary-action ${styles.activityButton}`} disabled={!hasSessionActivity}
          aria-describedby={!hasSessionActivity ? activityHelpId : undefined}
          onClick={() => onOpen(row)}>Open Activities<AppIcon className="ri-arrow-right-s-line" /></button>}
      {row.status !== 'cancelled' && joinable && !joinUrl && <span className={styles.unmapped}>Joining link not available yet</span>}
      {row.status !== 'cancelled' && !joinable && !hasSessionActivity && <span id={activityHelpId} className={styles.unmapped}>Live session activity not linked yet</span>}
    </div>
  </article>;
}

function KsbChips({ row }: { row: AttendanceLecture }) {
  const [expanded, setExpanded] = useState(false);
  const id = useId();
  if (!row.ksbs.length) return <p className={styles.unmapped}>KSBs not mapped</p>;
  return <div className={styles.ksbRow}>
    {row.ksbScope === 'module' && <span className={styles.ksbLabel} title="These KSBs are mapped to the module; a lecture-specific mapping is not available yet.">Module KSBs</span>}
    <span id={id} className={styles.ksbChips}>{(expanded ? row.ksbs : row.ksbs.slice(0, 3)).map((code, index) => <span key={`${code}-${index}`}>{code}</span>)}</span>
    {row.ksbs.length > 3 && <button type="button" aria-expanded={expanded} aria-controls={id}
      aria-label={`${expanded ? 'Show fewer KSBs' : `Show all ${row.ksbs.length} KSBs`} for ${row.title}`}
      onClick={() => setExpanded(value => !value)} className={styles.ksbToggle}>{expanded ? 'Show less' : `+${row.ksbs.length - 3}`}</button>}
  </div>;
}
