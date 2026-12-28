import { useContext, useState } from 'react';
import { LiveContext } from './liveData';
import { ArrowRight, CircleAlert, Info, Search } from 'lucide-react';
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
    <div className={s.row}>
      <div className={s.person}>
        <span aria-hidden>{initials}</span>
        <div><h2>{name}</h2>{count(rows.length)}</div>
      </div>
      <Link to={href({ list: 'sessions', instructor })}>View sessions <ArrowRight size={16} aria-hidden /></Link>
    </div>
    <div className={s.row}><strong>AI analysis coverage</strong>
      <span><strong>{ai}</strong> of {rows.length} analysed · {percent(ai, rows.length)}</span>
    </div>
    <div className={s.coverage}><span style={{ width: percent(ai, rows.length) }} /></div>
    <small>{join(ai === rows.length ? 'All held sessions analysed' : count(rows.length - ai) + ' without a completed analysis',
      failed ? failed + ' failed' : null, absent ? absent + ' without a linked recording' : null)}</small>
    <div className={s.alert}>
      {summary.affected ? <CircleAlert size={16} className={s.red} aria-hidden /> : <Info size={16} aria-hidden />}
      <span>{summary.verified ? <><strong className={summary.affected ? s.red : ''}>{summary.affected}</strong> of {summary.verified} verified reports with concerns</> :
        !summary.pending && !summary.unavailable && 'No unified report'}
        {summary.pending > 0 && ' Checking reports…'}
        {summary.unavailable > 0 && ' Incomplete checks (' + summary.unavailable + ')'}
      </span>
    </div>
    <div className={s.averages}><span>AI average <strong>Unavailable</strong></span><span>Human average <strong>Unavailable</strong></span></div>
  </article>;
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
    <div className={s.browserBar}>
      <div className={s.row}>
        <span role="status"><strong>{count(groups.length, 'instructor')}</strong> · {count(shown.length)} in these filters · <strong>{ai}</strong> analysed by AI
          {!!shown.length && ' (' + percent(ai, shown.length) + ')'}</span>
        <Tools label="Search instructors" options={['Name', 'Most sessions', 'Fewest sessions']} {...{ sort, setSort, search, setSearch }} />
      </div>
      <div className={s.info}><Info size={16} aria-hidden />Numeric averages and human IQA reviews are unavailable. Only Red and Not Met ratings in verified unified reports count as concerns.</div>
    </div>
    {groups.length ? <>
      <div className={s.instructors}>{groups.map(g => <InstructorCard key={g.key} rows={g.lectures} instructor={g.key} checks={checks} />)}</div>
      <div className={s.range}>Showing <strong>1–{groups.length}</strong> of <strong>{groups.length}</strong> instructors</div>
    </> : <p role="status" className={s.empty}>No matching instructors.</p>}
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
