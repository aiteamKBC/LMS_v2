import { useContext, useEffect, useId, useRef, useState } from 'react';
import { LiveContext } from './liveData';
import { ArrowRight, CalendarDays, CheckCircle2, ChevronLeft, ChevronRight, CircleAlert, Info, Pause, Play, Search, Sparkles } from 'lucide-react';
import { Link } from 'react-router-dom';
import { useHubQuery } from './location';
import { Badge } from './ui';
import { analysed, percent, status, summarise, tutorGroups, type Lecture, type useFindings } from './teachingStats';
import s from './TeachingAnalysis.module.css';

type BrowserProps = { rows: Lecture[]; checks: ReturnType<typeof useFindings> };
const tutor = (r: Lecture) => r.tutor || 'Tutor not recorded';
const count = (n: number, noun = 'session') => n + ' ' + noun + (n === 1 ? '' : 's');
const join = (...parts: (string | null | undefined)[]) => parts.filter(Boolean).join(' · ');
const day = new Intl.DateTimeFormat('en-GB', { dateStyle: 'full', timeZone: 'UTC' });
const time = new Intl.DateTimeFormat('en-GB', { timeZone: 'Europe/London', hour: '2-digit', minute: '2-digit' });
const fullDate = (date: string) => date ? day.format(new Date(date + 'T00:00:00Z')) : 'Date unavailable';
const start = (r: Lecture) => r.actualStart ? time.format(new Date(r.actualStart)) : 'Time unavailable';
const duration = (r: Lecture) => r.heldSeconds == null ? null : r.heldSeconds < 60 ? '<1 min' : Math.round(r.heldSeconds / 60) + ' min';
const participants = (r: Lecture) => r.learners == null ? null : count(r.learners, 'participant');

function Tools({ label, options, sort, setSort, search, setSearch }: {
  label: string; options: string[]; sort: string; setSort: (value: string) => void;
  search: string; setSearch: (value: string) => void;
}) {
  return <div className={s.tools}>
    <label>Sort by
      <select value={sort} onChange={e => setSort(e.target.value)}>
        {options.map(option => <option key={option}>{option}</option>)}
      </select>
    </label>
    <label className={s.search}><Search size={16} aria-hidden />
      <input type="search" aria-label={label} placeholder={label} value={search} onChange={e => setSearch(e.target.value)} />
    </label>
  </div>;
}

function InstructorCard({ rows, checks, instructor }: BrowserProps & { instructor: string }) {
  const { href } = useHubQuery();
  const name = tutor(rows[0]);
  const ai = rows.filter(analysed).length;
  const failed = rows.filter(r => status(r) === 'Analysis failed').length;
  const absent = rows.filter(r => r.recordingLinked === false).length;
  const summary = summarise(rows, checks);
  const initials = name.trim().split(/\s+/).slice(0, 2).map(part => part[0]).join('').toUpperCase();
  return <article className={s.instructor}>
    <div className={s.instructorHeading}>
      <div className={s.person}>
        <span aria-hidden>{initials}</span>
        <div><h2>{name}</h2><span>Teaching instructor</span></div>
      </div>
    </div>
    <dl className={s.instructorCounts}>
      <div><dt><CalendarDays size={15} aria-hidden />Sessions held</dt><dd>{rows.length}</dd></div>
      <div><dt><Sparkles size={15} aria-hidden />AI analysed</dt><dd>{ai}</dd></div>
    </dl>
    <div className={s.instructorCoverage}>
    <div className={s.row}><strong>AI analysis coverage</strong>
      <span><strong>{ai}</strong> of {rows.length} analysed · {percent(ai, rows.length)}</span>
    </div>
    <div className={s.coverage} role="progressbar" aria-label={`AI analysis coverage for ${name}`} aria-valuenow={ai} aria-valuemin={0} aria-valuemax={rows.length}>
      <span style={{ width: percent(ai, rows.length) }} /></div>
    <small>{join(ai === rows.length ? 'All held sessions analysed' : count(rows.length - ai) + ' without a completed analysis',
      failed ? failed + ' failed' : null, absent ? absent + ' without a linked recording' : null)}</small>
    </div>
    <div className={s.alert} data-tone={summary.affected ? 'concern' : summary.verified && !summary.pending && !summary.unavailable ? 'clear' : 'neutral'}>
      {summary.affected ? <CircleAlert size={18} aria-hidden /> : summary.verified && !summary.pending && !summary.unavailable ? <CheckCircle2 size={18} aria-hidden /> : <Info size={18} aria-hidden />}
      <span>{summary.verified ? <><strong className={summary.affected ? s.red : ''}>{summary.affected}</strong> of {summary.verified} verified reports with concerns</> :
        !summary.pending && !summary.unavailable && 'No unified report'}
        {summary.pending > 0 && ' Checking reports…'}
        {summary.unavailable > 0 && ' Incomplete checks (' + summary.unavailable + ')'}
      </span>
    </div>
    <div className={s.averages}><span>AI average <strong>Unavailable</strong></span><span>Human average <strong>Unavailable</strong></span></div>
    <Link className={s.instructorAction} to={href({ list: 'sessions', instructor })}>View sessions <ArrowRight size={16} aria-hidden /></Link>
  </article>;
}

function InstructorCarousel({ groups, checks }: { groups: ReturnType<typeof tutorGroups>; checks: BrowserProps['checks'] }) {
  const track = useRef<HTMLDivElement>(null);
  const trackId = useId();
  const [position, setPosition] = useState({ first: 1, last: Math.min(3, groups.length), start: true, end: groups.length <= 3 });
  const [playing, setPlaying] = useState(true);
  const [hovered, setHovered] = useState(false);
  const [reducedMotion, setReducedMotion] = useState(() => window.matchMedia('(prefers-reduced-motion: reduce)').matches);
  const canScroll = !position.start || !position.end;
  useEffect(() => {
    const preference = window.matchMedia('(prefers-reduced-motion: reduce)');
    const update = () => setReducedMotion(preference.matches);
    preference.addEventListener('change', update);
    return () => preference.removeEventListener('change', update);
  }, []);
  useEffect(() => {
    const element = track.current;
    if (!element) return;
    // Measure the rendered cards only; navigation never fetches or refreshes records.
    function measure() {
      if (!element) return;
      const viewport = element.getBoundingClientRect();
      const visible = Array.from(element.children).flatMap((card, index) => {
        const bounds = card.getBoundingClientRect();
        return bounds.right > viewport.left + 5 && bounds.left < viewport.right - 5 ? [index + 1] : [];
      });
      const next = {
        first: visible[0] || 1, last: visible.at(-1) || 1,
        start: element.scrollLeft <= 1,
        end: element.scrollLeft >= element.scrollWidth - element.clientWidth - 1,
      };
      setPosition(current => current.first === next.first && current.last === next.last && current.start === next.start && current.end === next.end ? current : next);
    }
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    element.addEventListener('scroll', measure, { passive: true });
    measure();
    return () => { observer.disconnect(); element.removeEventListener('scroll', measure); };
  }, [groups.length]);
  useEffect(() => {
    const element = track.current;
    if (!element || !playing || hovered || reducedMotion || !canScroll) return;
    let inView = false;
    let timer: ReturnType<typeof setInterval> | undefined;
    const stop = () => { clearInterval(timer); timer = undefined; };
    function schedule() {
      stop();
      if (!inView || document.hidden) return;
      // Animate cards already loaded in the DOM; this timer never reads an API or refreshes data.
      timer = setInterval(() => {
        const first = element?.firstElementChild;
        if (!element || !first) return;
        const atEnd = element.scrollLeft >= element.scrollWidth - element.clientWidth - 1;
        const step = first.getBoundingClientRect().width + parseFloat(getComputedStyle(element).columnGap);
        element.scrollTo({ left: atEnd ? 0 : element.scrollLeft + step, behavior: 'smooth' });
      }, 6000);
    }
    const observer = new IntersectionObserver(entries => {
      inView = entries[0].isIntersecting && entries[0].intersectionRatio >= .2;
      schedule();
    }, { threshold: .2 });
    observer.observe(element);
    document.addEventListener('visibilitychange', schedule);
    return () => { stop(); observer.disconnect(); document.removeEventListener('visibilitychange', schedule); };
  }, [playing, hovered, reducedMotion, canScroll, groups.length]);
  function move(direction: number) {
    setPlaying(false);
    const element = track.current;
    if (!element) return;
    const style = getComputedStyle(element);
    const page = element.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight) + parseFloat(style.columnGap);
    element.scrollBy({ left: direction * page, behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' });
  }
  return <section className={s.carousel} aria-label="Instructor carousel" aria-roledescription="carousel">
    <div ref={track} id={trackId} className={s.instructors} role="group" aria-label="Instructor cards" tabIndex={0}
      onMouseEnter={() => setHovered(true)} onMouseLeave={() => setHovered(false)}
      onFocusCapture={() => setPlaying(false)} onPointerDown={() => setPlaying(false)} onWheel={() => setPlaying(false)}
      onKeyDown={event => {
        if (event.target !== event.currentTarget) return;
        if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') {
          event.preventDefault(); move(event.key === 'ArrowLeft' ? -1 : 1);
        } else if (event.key === 'Home' || event.key === 'End') {
          event.preventDefault(); track.current?.scrollTo({ left: event.key === 'Home' ? 0 : track.current.scrollWidth });
        }
      }}>
      {groups.map(g => <InstructorCard key={g.key} rows={g.lectures} instructor={g.key} checks={checks} />)}
    </div>
    <div className={s.carouselFooter}>
      <div><span role="status" aria-live={playing && !reducedMotion ? 'off' : 'polite'}>Showing <strong>{position.first}–{position.last}</strong> of <strong>{groups.length}</strong> instructors</span>
        <small>{!canScroll ? 'All matching instructors' : playing && !reducedMotion ? 'Scrolls automatically · Hover over a card to pause.' : 'Use the arrows or swipe to browse instructors.'}</small></div>
      <div className={s.carouselControls}>
        <button type="button" aria-label="Previous instructors" aria-controls={trackId} disabled={position.start} onClick={() => move(-1)}><ChevronLeft size={20} aria-hidden /></button>
        <button type="button" aria-label={playing && !reducedMotion ? 'Pause automatic scrolling' : 'Start automatic scrolling'}
          title={reducedMotion ? 'Automatic scrolling is off to respect reduced motion' : playing ? 'Pause automatic scrolling' : 'Start automatic scrolling'}
          aria-controls={trackId} disabled={!canScroll || reducedMotion} onClick={() => setPlaying(current => !current)}>
          {playing && !reducedMotion ? <Pause size={18} aria-hidden /> : <Play size={18} aria-hidden />}
        </button>
        <button type="button" aria-label="Next instructors" aria-controls={trackId} disabled={position.end} onClick={() => move(1)}><ChevronRight size={20} aria-hidden /></button>
      </div>
    </div>
  </section>;
}

export function Instructors({ rows, checks }: BrowserProps) {
  const [search, setSearch] = useState('');
  const [sort, setSort] = useState('Name');
  const groups = tutorGroups(rows, '', false)
    .filter(g => g.lectures.some(row => tutor(row).toLowerCase().includes(search.trim().toLowerCase())))
    .sort((a, b) => {
      const delta = a.lectures.length - b.lectures.length;
      return (sort === 'Most sessions' ? -delta : sort === 'Fewest sessions' ? delta : 0) ||
        tutor(a.lectures[0]).localeCompare(tutor(b.lectures[0]), 'en', { sensitivity: 'base' });
    });
  const shown = groups.flatMap(g => g.lectures);
  const ai = shown.filter(analysed).length;
  return <>
    <div className={s.directorySummary} role="status">
      <div><span>Instructors</span><strong>{groups.length}</strong></div>
      <div><span>Sessions in these filters</span><strong>{shown.length}</strong></div>
      <div><span>Analysed by AI</span><strong>{ai}<small>{!!shown.length && percent(ai, shown.length) + ' coverage'}</small></strong></div>
    </div>
    <div className={s.browserBar}>
      <div className={s.row}>
        <div className={s.sectionTitle}><h2>Instructor directory</h2><p>Compare analysis coverage and open an instructor’s sessions.</p></div>
        <Tools label="Search instructors" options={['Name', 'Most sessions', 'Fewest sessions']} {...{ sort, setSort, search, setSearch }} />
      </div>
      <div className={s.info}><Info size={16} aria-hidden />Numeric averages and human IQA reviews are unavailable. Only Red and Not Met ratings in verified unified reports count as concerns.</div>
    </div>
    {groups.length ? <InstructorCarousel key={JSON.stringify([search, sort])} groups={groups} checks={checks} />
      : <p role="status" className={s.empty}>No matching instructors.</p>}
  </>;
}

function reviewText(row: Lecture, checks: BrowserProps['checks']) {
  if (!row.unified) return status(row) === 'Not analysed' ? 'IQA unavailable' : status(row);
  const items = checks.get(row.id);
  if (items === undefined) return 'Checking report…';
  if (!items) return 'Report check incomplete';
  return items.length ? count(items.length, 'concern') + ' to review' : 'No Red or Not Met ratings';
}

function Selected({ row, checks }: { row: Lecture; checks: BrowserProps['checks'] }) {
  const { href } = useHubQuery();
  const flags = checks.get(row.id);
  return <aside className={s.selected} aria-label="Selected session" aria-live="polite">
    <strong>Selected session{row.group && ' · ' + row.group}</strong>
    <h2>{row.title}</h2>
    <div>{join(row.programme, fullDate(row.date))}, {start(row)}{row.actualStart && ' UK'}</div>
    <div>{join(tutor(row), duration(row), participants(row))}</div>
    <div className={s.states}>
      <Badge tone={analysed(row) ? 'purple' : status(row) === 'Analysis failed' ? 'red' : 'neutral'}>{status(row)}</Badge>
      <Badge>IQA unavailable</Badge>
    </div>
    <div className={s.note}>
      {row.unified ? reviewText(row, checks) : analysed(row) ? 'Only a legacy analysis is recorded.' : 'No completed analysis is available.'}
      {!!flags?.length && <ul>{flags.map(item => <li key={item.id}>{item.title} · {item.rating} ({item.source})</li>)}</ul>}
      <div>Numeric scores and human sign-off are unavailable.</div>
    </div>
    <Link to={href({ record: row.id, detail: row.unified ? 'ai-report' : 'summary' })}>
      {row.unified ? 'View report' : 'Open lecture'} <ArrowRight size={16} aria-hidden />
    </Link>
  </aside>;
}

const categories = ['All sessions', 'AI analysed', 'Not analysed', 'Needs attention', 'With calls'] as const;
type Category = typeof categories[number];

export function Sessions({ rows, checks }: BrowserProps) {
  const { href } = useHubQuery();
  const links = useContext(LiveContext)?.lectureLinks;
  const [search, setSearch] = useState('');
  const [sort, setSort] = useState('Latest first');
  const [category, setCategory] = useState<Category>('All sessions');
  const [selected, setSelected] = useState('');
  const [limit, setLimit] = useState(25);
  const query = search.trim().toLowerCase();
  const matches = rows.filter(r => [r.title, r.tutor, r.group, r.programme, r.date].join(' ').toLowerCase().includes(query));
  const summary = summarise(matches, checks);
  const sets = {
    'All sessions': matches,
    'AI analysed': matches.filter(analysed),
    'Not analysed': matches.filter(r => !analysed(r)),
    'Needs attention': matches.filter(r => checks.get(r.id)?.length),
    'With calls': matches.filter(r => links?.byLecture.has(r.id)),
  };
  const latest = sort === 'Latest first';
  const sessions = sets[category].sort((a, b) => (latest ? -1 : 1) * (
    (a.date || '').localeCompare(b.date || '') ||
    (a.actualStart && b.actualStart ? Date.parse(a.actualStart) - Date.parse(b.actualStart) : 0)
  ));
  // Keep the last day together so its count stays correct when more days load.
  let end = Math.min(limit, sessions.length);
  while (end < sessions.length && sessions[end].date === sessions[end - 1].date) end++;
  const visible = sessions.slice(0, end);
  const current = visible.find(r => r.id === selected) || visible[0];
  const days = new Map<string, Lecture[]>();
  for (const row of visible) {
    if (!days.has(row.date)) days.set(row.date, []);
    days.get(row.date)!.push(row);
  }
  function resetList() {
    setSelected('');
    setLimit(25);
  }
  return <>
    <div className={s.sectionTitle}><h2>Teaching sessions</h2><p>Choose a session to review its available evidence and analysis.</p></div>
    <div className={s.pills}>
      {categories.map(label => <button type="button" key={label} aria-pressed={category === label}
        disabled={label === 'With calls' && !links}
        onClick={() => { setCategory(label); resetList(); }}>
        {label === 'Needs attention' && <i className={s.dot} aria-hidden />}{label} <b>{
          label === 'With calls' && !links ? (links === null ? 'unavailable' : '…') : sets[label].length
        }</b>
      </button>)}
      <Tools label="Search sessions" options={['Latest first', 'Earliest first']} sort={sort} search={search}
        setSearch={v => { setSearch(v); resetList(); }} setSort={v => { setSort(v); resetList(); }} />
    </div>
    {(summary.pending > 0 || summary.unavailable > 0) && <div role="status" className={s.range}>
      Needs attention counts are partial. {summary.pending > 0 && 'Checking ' + count(summary.pending, 'report') + '. '}
      {summary.unavailable > 0 && count(summary.unavailable, 'report') + ' could not be verified.'}
    </div>}
    {current ? <div className={s.sessionLayout}>
      <div>
        <div className={s.agenda}>
          {[...days].map(([date, items]) => <section key={date}>
            <div className={s.day}><h2>{fullDate(date)}</h2><span>{count(items.length)}</span></div>
            {items.map(row => <div key={row.id}>
              <div className={s.lecture} data-selected={current.id === row.id}>
                <button type="button" aria-pressed={current.id === row.id} onClick={() => setSelected(row.id)}>
                  <span><strong>{start(row)}</strong><small>{duration(row)}</small></span>
                  <span><strong>{row.title}</strong><small>{join(row.programme, participants(row), row.group)}</small>{tutor(row)}</span>
                  <span className={s.result}>
                    <Badge tone={analysed(row) ? 'purple' : 'neutral'}>{analysed(row) ? 'AI analysed' : 'Not analysed'}</Badge>
                    <small className={checks.get(row.id)?.length ? s.attention : undefined}>{reviewText(row, checks)}</small>
                  </span>
                </button>
                <div className={s.lectureActions}>
                  {links?.byLecture.has(row.id) && <Link className={s.openCalls} to={href({ record: row.id, detail: 'calls' })}>
                    Open calls ({links.byLecture.get(row.id)?.length})
                  </Link>}
                  <Link className={s.action} to={href({ record: row.id, detail: row.unified ? 'ai-report' : 'summary' })}>
                    {row.unified ? 'View report' : 'Open lecture'}
                  </Link>
                </div>
              </div>
              {current.id === row.id && <div className={s.inline}><Selected row={current} checks={checks} /></div>}
            </div>)}
          </section>)}
        </div>
        <div className={s.row}>
          <span role="status" className={s.range}>{count(sessions.length)} held, {latest ? 'newest' : 'oldest'} first · UK time</span>
          {end < sessions.length && <button className={s.more} onClick={() => setLimit(end + 25)}>Show more · {end} of {sessions.length}</button>}
        </div>
      </div>
      <Selected row={current} checks={checks} />
    </div> : <p className={s.empty} role="status">No matching sessions.</p>}
  </>;
}
