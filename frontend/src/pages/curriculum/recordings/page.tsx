import { RecordingLink, RecordingButton } from '@/components/feature/RecordingControls';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';

import { CalendarDays, ChevronDown, ChevronLeft, ChevronRight, Layers, Globe2, Maximize2, Minimize2, SlidersHorizontal, MonitorPlay, Video } from 'lucide-react';
import { loadRecordingsLibrary, type RecordingsLibrary } from '@/api/sessionResults';
import { WorkspaceShell } from '@/components/feature/WorkspaceShell';
import { curriculumNavItems } from '@/mocks/navigation';
import DayGrid from './components/DayGrid';
import CalendarTimeline from './components/CalendarTimeline';
import CalendarMatchesPanel from './components/CalendarMatchesPanel';
import { useCalendarMatches } from './calendarMatches';
import LectureDetailsPanel from './components/LectureDetailsPanel';
import MiniCalendar from './components/MiniCalendar';
import SearchAndFilters from './components/SearchAndFilters';
import RecordingsLoadingSkeleton from './components/RecordingsLoadingSkeleton';
import FilterSelect from './components/FilterSelect';
import SummaryChips from './components/SummaryChips';
import RecordingDownloadButton from './components/RecordingDownloadButton';
import ModuleDirectory from './components/ModuleDirectory';
import { buildCalendarLectures } from './model';
import { agendaMatches, matchesLectureQuery, periodBounds, type AgendaFilter, type Period } from './filters';
import type { Lecture, RecordingFilter } from './types';
import { addDays, CALENDAR_TIME_ZONES, formatCompactDate, formatFullDate, formatMonthLabel, lectureNeedsAttention, lectureReadyCount, parseIsoDate, TIME_ZONE_LABEL, todayIso } from './utils';
import styles from './Recordings.module.css';
import detailsStyles from '@/components/feature/RecordingsDetails.module.css';
import { RecordingsPageHelp } from './help/RecordingsPageHelp';

const TIME_ZONE_STORAGE_KEY = 'lms-recordings-calendar-zone';
function savedTimeZone() {
  try {
    const saved = window.localStorage.getItem(TIME_ZONE_STORAGE_KEY);
    return saved && CALENDAR_TIME_ZONES.includes(saved) ? saved : TIME_ZONE_LABEL;
  } catch {
    return TIME_ZONE_LABEL;
  }
}

/** Read-only calendar: every session and status comes from persisted LMS results. */
export default function CurriculumRecordingsPage() {
  const [library, setLibrary] = useState<RecordingsLibrary | null>(null);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);
  const [timeZone, setTimeZone] = useState(savedTimeZone);
  const [selectedDate, setSelectedDate] = useState(() => todayIso(savedTimeZone()));
  const [view, setView] = useState(() => { const { year, month } = parseIsoDate(todayIso(savedTimeZone())); return { year, month }; });
  const lastLoad = useRef(0);
  const [selectedLectureId, setSelectedLectureId] = useState<string | null>(null);
  const [playingId, setPlayingId] = useState<string | null>(null);
  const [query, setQuery] = useState('');
  const [programme, setProgramme] = useState('all');
  const [agendaFilter, setAgendaFilter] = useState<AgendaFilter>('ready');
  const statusFilter: RecordingFilter = agendaFilter === 'ready' || agendaFilter === 'attention' ? agendaFilter : 'all';
  const periodOnly = agendaFilter === 'ended' || agendaFilter === 'notEnded';
  const [includeInactive, setIncludeInactive] = useState(true);
  const [mobileCalendarOpen, setMobileCalendarOpen] = useState(false);
  const desktopDatePicker = useRef<HTMLElement>(null);
  const mobileDatePicker = useRef<HTMLDivElement>(null);
  const [advancedFiltersOpen, setAdvancedFiltersOpen] = useState(false);
  const [period, setPeriod] = useState<Period>('day');
  const [searchEverywhere, setSearchEverywhere] = useState(false);
  const [expandedCalendar, setExpandedCalendar] = useState(false);
  const [cohort, setCohort] = useState('all');
  const [group, setGroup] = useState('all');
  const [moduleId, setModuleId] = useState('all');
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 30000);
    return () => window.clearInterval(timer);
  }, []);
  const [viewMode, setViewMode] = useState<'calendar' | 'modules'>('calendar');

  const load = useCallback((signal?: AbortSignal) => {
    lastLoad.current = Date.now();
    setLoading(true);
    setError('');
    void loadRecordingsLibrary(signal).then(setLibrary)
      .catch(caught => { if (!signal?.aborted) setError(caught instanceof Error ? caught.message : 'Recordings could not be loaded.'); })
      .finally(() => { if (!signal?.aborted) setLoading(false); });
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    load(controller.signal);
    return () => controller.abort();
  }, [load]);

  useEffect(() => {
    const refreshIfVisible = () => {
      if (document.visibilityState === 'visible' && Date.now() - lastLoad.current >= 30000) load();
    };
    window.addEventListener('focus', refreshIfVisible);
    document.addEventListener('visibilitychange', refreshIfVisible);
    const timer = window.setInterval(refreshIfVisible, 5 * 60 * 1000);
    return () => {
      window.removeEventListener('focus', refreshIfVisible);
      document.removeEventListener('visibilitychange', refreshIfVisible);
      window.clearInterval(timer);
    };
  }, [load]);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') { setSelectedLectureId(null); setPlayingId(null); setExpandedCalendar(false); }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);

  const bounds = periodBounds(selectedDate, period);
  const allDateSearch = searchEverywhere && Boolean(query.trim());
  const match = useCalendarMatches(bounds.start, bounds.end, timeZone, viewMode === 'calendar' && !allDateSearch);
  const matchData = match.data?.start === bounds.start && match.data?.end === bounds.end && match.data?.timeZone === timeZone ? match.data : null;
  const calendar = useMemo(() => library ? buildCalendarLectures(library, timeZone, now) : { lectures: [], undated: [] }, [library, timeZone, now]);
  const visible = calendar.lectures.filter(item => item.source !== 'authored' && item.status !== 'planned' && item.source !== 'recording-review'
    && (includeInactive || (item.programmeActive && !item.archived)));
  const undated = useMemo(() => calendar.undated.filter(item => includeInactive || (item.programmeActive && !item.archived)), [calendar, includeInactive]);
  const programmes = useMemo(() => [...new Set([...(library?.modules ?? []).map(item => item.programme), ...visible.map(item => item.programme)].filter(Boolean))].sort(), [library, visible]);

  const periodName = period === 'workWeek' ? 'work week' : period;
  const inPeriod = (lecture: Lecture) => lecture.date >= bounds.start && lecture.date <= bounds.end;
  const programmeLectures = visible.filter(item => programme === 'all' || item.programme === programme);
  const cohorts = [...new Set(programmeLectures.map(item => item.cohort).filter(Boolean))].sort();
  const cohortLectures = programmeLectures.filter(item => cohort === 'all' || item.cohort === cohort);
  const groups = [...new Set(cohortLectures.map(item => item.group).filter(Boolean))].sort();
  const groupLectures = cohortLectures.filter(item => group === 'all' || item.group === group);
  const modules = [...new Map(groupLectures.map(item => [item.moduleId, item.module])).entries()].sort((a, b) => a[1].localeCompare(b[1]));
  const scopedLectures = groupLectures.filter(item => moduleId === 'all' || item.moduleId === moduleId);
  const rawPeriodLectures = scopedLectures.filter(inPeriod);
  const searchPool = viewMode === 'modules' || allDateSearch ? scopedLectures : rawPeriodLectures;
  const countPool = searchPool.filter(item => matchesLectureQuery(item, query));
  const resultLectures = countPool.filter(item => agendaMatches(item, agendaFilter, now));
  const lectureDates = new Set(scopedLectures.filter(item => agendaMatches(item, agendaFilter, now) && matchesLectureQuery(item, query)).map(item => item.date));
  const searchResults = query.trim() ? resultLectures : [];
  const resultDates = [...new Set(resultLectures.map(item => item.date))].sort();
  const selectedLecture = visible.find(item => item.id === selectedLectureId) ?? calendar.lectures.find(item => item.id === selectedLectureId) ?? null;
  const selectedParts = parseIsoDate(selectedDate);
  const startYear = bounds.start.slice(0, 4), endYear = bounds.end.slice(0, 4);
  const rangeLabel = period === 'day' ? formatFullDate(selectedDate)
    : period === 'month' ? formatMonthLabel(selectedParts.year, selectedParts.month)
      : `${formatCompactDate(bounds.start)}${startYear !== endYear ? ` ${startYear}` : ''} - ${formatCompactDate(bounds.end)} ${endYear}`;
  const filterCounts = Object.fromEntries((['all', 'ready', 'attention', 'ended', 'notEnded'] as const).map(value =>
    [value, countPool.filter(item => agendaMatches(item, value, now)).length])) as Record<AgendaFilter, number>;
  const readyCount = filterCounts.ready;
  const attentionCount = filterCounts.attention;
  const chooseFilter = (value: AgendaFilter) => {
    setAgendaFilter(value);
    if (value === 'ended' || value === 'notEnded') setSearchEverywhere(false);
    closePanel();
  };
  const movePeriod = (direction: number) => {
    if (period !== 'month') { goToDate(addDays(selectedDate, direction * (period === 'day' ? 1 : 7))); return; }
    const parts = parseIsoDate(selectedDate);
    goToDate(new Date(Date.UTC(parts.year, parts.month - 1 + direction, 1)).toISOString().slice(0, 10));
  };

  const goToDate = useCallback((iso: string) => {
    const parts = parseIsoDate(iso);
    setSelectedDate(iso);
    setSearchEverywhere(false);
    setView({ year: parts.year, month: parts.month });
    setSelectedLectureId(null);
    setPlayingId(null);
    setMobileCalendarOpen(false);
  }, []);
  const moveMonth = useCallback((delta: number) => setView(current => {
    const date = new Date(Date.UTC(current.year, current.month - 1 + delta, 1));
    return { year: date.getUTCFullYear(), month: date.getUTCMonth() + 1 };
  }), []);
  const selectResult = (lecture: Lecture) => {
    setQuery('');
    setPeriod('day');
    goToDate(lecture.date);
    setViewMode('calendar');
    setSelectedLectureId(lecture.id);
  };
  const clearFilters = () => { setQuery(''); setProgramme('all'); setAgendaFilter('all'); setCohort('all'); setGroup('all'); setModuleId('all'); setSearchEverywhere(false); closePanel(); };
  const changeTimeZone = (zone: string) => {
    setTimeZone(zone);
    setSelectedLectureId(null);
    setPlayingId(null);
    try { window.localStorage.setItem(TIME_ZONE_STORAGE_KEY, zone); } catch { /* Storage may be disabled. */ }
  };
  const nextLectureDay = () => {
    const dates = [...lectureDates].sort();
    const next = dates.find(date => date > selectedDate) ?? dates[0];
    if (next) goToDate(next);
  };
  const closePanel = () => { setSelectedLectureId(null); setPlayingId(null); };
  const chooseAnotherDate = () => {
    setMobileCalendarOpen(true);
    window.requestAnimationFrame(() => {
      const picker = window.matchMedia('(min-width: 1024px)').matches ? desktopDatePicker.current : mobileDatePicker.current;
      picker?.querySelector<HTMLButtonElement>('button[aria-current="date"]')?.focus();
      picker?.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
    });
  };

  return (
    <WorkspaceShell role="curriculum" roleLabel="Curriculum Designer" navItems={curriculumNavItems}
      workspaceLabel="Curriculum Studio" pageTitle="Session Recordings"
      pageSubtitle="Find a lecture and download its saved recordings">
      <main className={`${styles.page} min-h-full bg-background-100 px-4 py-5 sm:px-6 lg:px-7`}>
        <div className="mx-auto w-full">
          <div className={styles.hero}>
            <img className={styles.heroImage} src="/assets/tutor-recordings-banner.png" alt="" width={2048} height={683} />
            <div className={styles.heroHeading}>
              <div>
                <span className={styles.heroBadge}><Video size={16} aria-hidden="true" />Tutor Recordings</span>
                <h1 className="font-heading text-2xl font-extrabold tracking-tight text-foreground-950 md:text-3xl">Tutor session recordings</h1>
                <p className="mt-1.5 max-w-2xl text-sm text-foreground-600">Find a teaching session, check its recording was saved, and open the transcript, attendance and quality check without leaving the calendar.</p>
              </div>
              <nav aria-label="Recording libraries" className="flex flex-wrap gap-2 text-sm font-semibold">
                <RecordingLink variant="banner" to="/curriculum/recordings-hub"><MonitorPlay size={17} aria-hidden="true" />Recording Quality</RecordingLink>
                <RecordingLink variant="banner" to="/curriculum/coaching-recordings"><Video size={17} aria-hidden="true" />Coach Meetings &amp; Recordings</RecordingLink>
              </nav>
            </div>
          </div>
          <SummaryChips dayIso={selectedDate} isToday={selectedDate === todayIso(timeZone)} lecturesToday={countPool.length} periodLabel={viewMode === 'modules' || allDateSearch ? 'Lectures across all dates' : `Lectures in selected ${periodName}`}
            readyCount={readyCount} attentionCount={attentionCount} />

          {loading && !library && <RecordingsLoadingSkeleton />}
          {error && <div role="alert" className="mt-5 flex items-center justify-between gap-3 rounded-lg border border-rose-200 bg-rose-50 p-4 text-sm text-rose-800">
            <span>{error}</span><RecordingButton type="button" onClick={() => { load(); match.retry(); }} className="font-semibold underline">Retry</RecordingButton>
          </div>}
          {library && !library.attentionChecked && library.calendarAvailable !== false && <p role="status" className="mt-5 rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900">The session status check could not be loaded. Saved recordings are still listed.</p>}
          {library && library.calendarAvailable === false && <div role="alert" className="mt-3 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-rose-200 bg-rose-50 p-3 text-sm text-rose-900">
            <span>The LMS calendar could not be loaded. Sessions may be missing.</span>
            <RecordingButton type="button" onClick={() => { load(); match.retry(); }} className="font-semibold underline">Retry calendar</RecordingButton>
          </div>}

          {library && <>
            <div className={styles.viewTabs} role="group" aria-label="Recordings view">
              <RecordingButton type="button" aria-pressed={viewMode === 'calendar'} onClick={() => setViewMode('calendar')}
                className={`rounded-md px-4 py-2 text-sm font-semibold ${viewMode === 'calendar' ? 'bg-primary-600 text-white' : 'border border-background-200 bg-background-50 text-foreground-700'}`}><CalendarDays size={13} aria-hidden="true" />Calendar</RecordingButton>
              <RecordingButton type="button" aria-pressed={viewMode === 'modules'} onClick={() => { closePanel(); setViewMode('modules'); setAgendaFilter(statusFilter); setCohort('all'); setGroup('all'); setModuleId('all'); }}
                className={`rounded-md px-4 py-2 text-sm font-semibold ${viewMode === 'modules' ? 'bg-primary-600 text-white' : 'border border-background-200 bg-background-50 text-foreground-700'}`}><Layers size={15} aria-hidden="true" />All LMS modules ({library.modules?.length ?? 0})</RecordingButton>
            </div>
            <div className={styles.search}>
              <SearchAndFilters query={query} onQueryChange={setQuery} programmes={programmes} programme={programme}
                onProgrammeChange={value => { setProgramme(value); setCohort('all'); setGroup('all'); setModuleId('all'); closePanel(); }} statusFilter={statusFilter} onStatusFilterChange={chooseFilter}
                results={searchResults} searchScope={viewMode === 'modules' || allDateSearch ? 'all dates' : `selected ${periodName}`} onSelectResult={selectResult}
                actions={<>
                  <RecordingButton type="button" className={styles.moreFilters} aria-expanded={advancedFiltersOpen} aria-controls="recordings-advanced-filters" onClick={() => setAdvancedFiltersOpen(value => !value)}><SlidersHorizontal size={13} aria-hidden="true" />More filters ({[cohort, group, moduleId].filter(value => value !== 'all').length})</RecordingButton>
                  <span className={styles.resultCount}>{resultLectures.length} sessions</span>
                </>} />
            </div>

            {allDateSearch && <p role="status" className="mt-3 text-sm text-foreground-600">All dates search uses saved LMS meetings from all organizers.</p>}
            <div id="recordings-advanced-filters" hidden={!advancedFiltersOpen} className={`${styles.filters} mt-3 space-y-3 rounded-lg border border-background-200 bg-background-50 p-3`}>
              <label className={`${styles.inactiveFilter} inline-flex items-center gap-2 text-xs font-medium text-foreground-700`}>
                <input type="checkbox" checked={includeInactive} onChange={event => { setIncludeInactive(event.target.checked); closePanel(); }} />
                Include draft programmes and archived modules
              </label>
              {viewMode === 'calendar' && <>
              <div className="flex flex-wrap items-center gap-2" role="group" aria-label="Lecture status">
                {(['all', 'ready', 'ended', 'notEnded', 'attention'] as const).map(value => <RecordingButton key={value} type="button" aria-pressed={agendaFilter === value}
                  onClick={() => chooseFilter(value)} className={`rounded-full border px-3 py-1.5 text-xs font-semibold ${agendaFilter === value ? 'border-primary-600 bg-primary-600 text-white' : 'border-background-200 text-foreground-700'}`}>
                  {value === 'all' ? 'All lectures' : value === 'ready' ? 'Ready to download' : value === 'ended' ? 'Ended' : value === 'notEnded' ? 'Not ended' : 'Needs attention'} ({filterCounts[value]})
                </RecordingButton>)}
                <span className="text-xs text-foreground-500">{allDateSearch ? 'Counts across all search dates' : `Counts in selected ${periodName}`}; select one filter</span>
              </div>
              <div className={styles.filterGrid}>
                <div className={styles.filterField}><span>Search in</span>
                  <FilterSelect ariaLabel="Search date scope" value={searchEverywhere ? 'all' : 'period'} onChange={value => { setSearchEverywhere(value === 'all'); closePanel(); }}
                    options={[{ value: 'period', label: `Selected ${periodName}` }, { value: 'all', label: 'All dates', disabled: periodOnly }]} />
                </div>
                <div className={styles.filterField}><span>Cohort</span><FilterSelect ariaLabel="Filter by cohort" value={cohort} onChange={value => { setCohort(value); setGroup('all'); setModuleId('all'); closePanel(); }} searchPlaceholder="Search cohorts..." options={[{ value: 'all', label: 'All cohorts' }, ...cohorts.map(value => ({ value, label: value }))]} /></div>
                <div className={styles.filterField}><span>Group</span><FilterSelect ariaLabel="Filter by group" value={group} onChange={value => { setGroup(value); setModuleId('all'); closePanel(); }} searchPlaceholder="Search groups..." options={[{ value: 'all', label: 'All groups' }, ...groups.map(value => ({ value, label: value }))]} /></div>
                <div className={styles.filterField}><span>Module</span><FilterSelect ariaLabel="Filter by module" value={moduleId} onChange={value => { setModuleId(value); closePanel(); }} searchPlaceholder="Search modules..." options={[{ value: 'all', label: 'All modules' }, ...modules.map(([value, label]) => ({ value, label }))]} /></div>
                <RecordingButton type="button" onClick={clearFilters} className={styles.clearFilters}>Clear all filters</RecordingButton>
              </div>
              </>}
            </div>

            {viewMode === 'modules' ? <ModuleDirectory modules={library.modules ?? []} deliveries={library.deliveries}
              lectures={calendar.lectures} query={query} programme={programme} statusFilter={statusFilter} includeInactive={includeInactive}
              onOpenLecture={selectResult} /> : <div className={`${styles.calendarLayout} ${expandedCalendar ? "fixed inset-0 z-30 flex gap-4 overflow-auto bg-background-100 p-3" : "mt-4 flex items-start gap-5"}`}>
              <aside ref={desktopDatePicker} className={`${styles.dateSidebar} sticky top-4 hidden shrink-0 lg:block`} aria-label="Choose lecture date">
                <MiniCalendar selectedDate={selectedDate} viewYear={view.year} viewMonth={view.month} lectureDates={lectureDates}
                  timeZone={timeZone} onSelectDate={iso => { setPeriod('day'); goToDate(iso); }} onMonthChange={moveMonth} onToday={() => { setPeriod('day'); goToDate(todayIso(timeZone)); }}
                  onPrevDay={() => goToDate(addDays(selectedDate, -1))} onNextDay={() => goToDate(addDays(selectedDate, 1))} compact />
              </aside>
              <section className={`min-w-0 flex-1 ${expandedCalendar ? "flex min-h-0 flex-col" : ""}`} aria-label="Recordings calendar">
                <div className={styles.calendarToolbar}>
                  <p className="sr-only">{periodName} agenda</p>
                  <div className={styles.calendarField}>
                    <span className={styles.calendarFieldLabel} aria-hidden="true">View</span>
                    <div className={styles.calendarViews} role="group" aria-label="Calendar views">
                      {(['day', 'workWeek', 'week', 'month'] as const).map(value => <RecordingButton key={value} type="button" aria-pressed={period === value}
                        onClick={() => { setPeriod(value); setSearchEverywhere(false); closePanel(); }}>
                        {value === 'day' ? 'Day' : value === 'workWeek' ? 'Work week' : value === 'week' ? 'Week' : 'Month'}
                      </RecordingButton>)}
                    </div>
                    <label className={styles.calendarViewSelect}>
                      <span className="sr-only">Calendar view</span>
                      <select aria-label="Calendar view" value={period} onChange={event => { setPeriod(event.target.value as Period); setSearchEverywhere(false); closePanel(); }}>
                        <option value="day">Day</option><option value="workWeek">Work week</option><option value="week">Week</option><option value="month">Month</option>
                      </select>
                      <ChevronDown size={14} aria-hidden="true" />
                    </label>
                  </div>
                  <div className={styles.calendarField}>
                    <span className={styles.calendarFieldLabel} aria-hidden="true">Navigate</span>
                    <div className={styles.periodNavigation} role="group" aria-label="Navigate calendar period">
                      <RecordingButton variant="icon" type="button" aria-label={'Previous ' + periodName} onClick={() => movePeriod(-1)}><ChevronLeft size={16} aria-hidden="true" /></RecordingButton>
                      <RecordingButton type="button" onClick={() => { setPeriod('day'); goToDate(todayIso(timeZone)); }}>Today</RecordingButton>
                      <RecordingButton variant="icon" type="button" aria-label={'Next ' + periodName} onClick={() => movePeriod(1)}><ChevronRight size={16} aria-hidden="true" /></RecordingButton>
                    </div>
                  </div>
                  <div className={`${styles.calendarField} ${styles.calendarDateField}`}>
                    <span className={styles.calendarFieldLabel} aria-hidden="true">{period === 'day' ? 'Selected date' : 'Selected period'}</span>
                    <h2 title={formatFullDate(bounds.start) + ' - ' + formatFullDate(bounds.end)} className={styles.rangeLabel} aria-live="polite">{rangeLabel}</h2>
                  </div>
                  <div className={`${styles.calendarField} ${styles.calendarZoneField}`}>
                    <span className={styles.calendarFieldLabel} aria-hidden="true">Time zone</span>
                    <label className={styles.timeZone}>
                      <Globe2 size={15} aria-hidden="true" /><span className="sr-only">Calendar time zone</span>
                      <select aria-label="Calendar time zone" value={timeZone} onChange={event => changeTimeZone(event.target.value)}>
                        {CALENDAR_TIME_ZONES.map(zone => <option key={zone} value={zone}>{zone}{zone === TIME_ZONE_LABEL ? ' (device)' : ''}</option>)}
                      </select>
                      <ChevronDown size={14} aria-hidden="true" />
                    </label>
                  </div>
                  {expandedCalendar && <div className={`${styles.calendarField} ${styles.calendarFilterField}`}>
                    <span className={styles.calendarFieldLabel} aria-hidden="true">Lecture status</span>
                    <select aria-label="Lecture filter" value={agendaFilter} onChange={event => chooseFilter(event.target.value as AgendaFilter)} className={styles.calendarStatusSelect}>
                      {(['all', 'ready', 'ended', 'notEnded', 'attention'] as const).map(value => <option key={value} value={value}>{value === 'all' ? 'All lectures' : value === 'ready' ? 'Ready to download' : value === 'ended' ? 'Ended' : value === 'notEnded' ? 'Not ended' : 'Needs attention'} ({filterCounts[value]})</option>)}
                    </select>
                  </div>}
                  <RecordingButton variant="icon" type="button" aria-label={expandedCalendar ? 'Exit full screen' : 'Full screen'} title={expandedCalendar ? 'Exit full screen' : 'Full screen'} aria-pressed={expandedCalendar} onClick={() => setExpandedCalendar(value => !value)} className={styles.expandCalendar}>
                    {expandedCalendar ? <Minimize2 size={17} aria-hidden="true" /> : <Maximize2 size={17} aria-hidden="true" />}
                  </RecordingButton>
                </div>
                <div className="mt-3 lg:hidden">
                  <RecordingButton type="button" aria-expanded={mobileCalendarOpen} onClick={() => setMobileCalendarOpen(open => !open)}
                    className="w-full rounded-lg border border-background-200 bg-background-50 px-4 py-3 text-left text-sm font-semibold">
                    {mobileCalendarOpen ? 'Hide calendar' : 'Change date'}
                  </RecordingButton>
                  {mobileCalendarOpen && <div ref={mobileDatePicker} className="mt-3"><MiniCalendar selectedDate={selectedDate} viewYear={view.year} viewMonth={view.month}
                    lectureDates={lectureDates} timeZone={timeZone} onSelectDate={iso => { setPeriod('day'); goToDate(iso); }} onMonthChange={moveMonth} onToday={() => { setPeriod('day'); goToDate(todayIso(timeZone)); }}
                    onPrevDay={() => goToDate(addDays(selectedDate, -1))} onNextDay={() => goToDate(addDays(selectedDate, 1))} /></div>}
                </div>
                <div className={`${styles.calendarContent} mt-3 ${expandedCalendar ? "flex min-h-0 flex-1 flex-col" : ""}`}>
                  {library.calendarAvailable !== false && <>
                    <p role="status" className="mb-3 text-xs text-foreground-600">{resultLectures.length} lectures{allDateSearch ? ' across all dates' : ` in selected ${periodName}`}{query.trim() ? ` matching "${query.trim()}"` : ''}</p>
                    {!allDateSearch && period !== 'month' ? <CalendarTimeline startDate={bounds.start} endDate={bounds.end} lectures={resultLectures}
                      selectedLectureId={selectedLectureId} selectedDate={selectedDate} onSelectLecture={lecture => setSelectedLectureId(lecture.id)} expanded={expandedCalendar}
                      emptyMessage={searchPool.length ? 'No lectures match your filters' : period === 'day' ? 'No sessions for this day' : 'No sessions for this period'}
                      emptyDescription={searchPool.length ? 'Try another recording status or clear your filters to see more sessions.' : period === 'day' ? `There are no lectures scheduled for ${formatFullDate(selectedDate)}.` : 'There are no lectures scheduled in the selected period.'}
                      onChooseDate={chooseAnotherDate} onClearFilters={searchPool.length ? clearFilters : undefined} /> : resultDates.length ? resultDates.map(date => <section key={date} className="mb-4" aria-label={`Lectures on ${date}`}>
                      <h3 className="mb-2 font-heading text-sm font-bold text-foreground-900">{formatFullDate(date)}</h3>
                      <DayGrid date={date} lectures={resultLectures.filter(item => item.date === date)} selectedLectureId={selectedLectureId}
                        emptyReason="none" onSelectLecture={lecture => setSelectedLectureId(lecture.id)} onFindNextLectureDay={nextLectureDay} onClearFilters={clearFilters} timeZone={timeZone} />
                    </section>) : <div className="rounded-lg border border-background-200 bg-background-50 p-6 text-center">
                      <h3 className="font-semibold">{searchPool.length ? 'No lectures match your filters' : 'No lectures scheduled in this period'}</h3>
                      <p className="mt-2 text-sm text-foreground-600">{allDateSearch ? 'Try a different search or clear the filters.' : `Select another ${periodName}, search all dates, or clear the filters.`}</p>
                      <RecordingButton type="button" onClick={clearFilters} className="mt-3 font-semibold text-primary-700 underline">Clear search and filters</RecordingButton>
                    </div>}
                  </>}
                </div>
              </section>
              {selectedLecture && <>
                <div className={detailsStyles.backdrop} onClick={closePanel} aria-hidden="true" />
                <LectureDetailsPanel lecture={selectedLecture} timeZone={timeZone} playingId={playingId} onClose={closePanel}
                  onPlay={(_lecture, recording) => setPlayingId(current => current === recording.id ? null : recording.id)} />
              </>}
            </div>}

            {viewMode === 'calendar' && !allDateSearch && <CalendarMatchesPanel data={matchData} error={match.error} onChoose={value => { match.chooseMailbox(value); closePanel(); }} onRetry={match.retry} />}

            {viewMode === 'calendar' && undated.length > 0 && <section className="mt-5 rounded-lg border border-background-200 bg-background-50 p-4" aria-label="Undated recordings">
              <h2 className="font-heading text-sm font-bold text-foreground-950">Recordings without a session date</h2>
              <ul className="mt-2 space-y-2 text-sm">{undated.map(({ recording }) => <li key={recording.id} className="flex items-center justify-between gap-3">
                <span>Recording {recording.id}</span>
                {recording.state === 'ready' ? <RecordingDownloadButton seriesId={recording.seriesId} artifactId={recording.id}
                  className="inline-flex items-center gap-1 font-semibold text-primary-700 underline disabled:opacity-60" /> : <span>Not ready</span>}
              </li>)}</ul>
            </section>}
          </>}
        </div>
      </main>
      <RecordingsPageHelp guideId="tutor-recordings" />
    </WorkspaceShell>
  );
}
