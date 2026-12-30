import { CalendarDays, CircleAlert, GraduationCap, LayoutDashboard, SlidersHorizontal, UsersRound, X } from 'lucide-react';
import { Link } from 'react-router-dom';
import { useHubQuery } from './location';
import { inPeriod } from './previewData';
import { distinct } from './liveData';
import { Refresh } from './ui';
import { Instructors, Sessions } from './TeachingBrowser';
import { TeachingList } from './TeachingList';
import { TeachingOverview } from './TeachingOverview';
import { TeachingConcerns } from './TeachingConcerns';
import { held, status, summarise, tutorGroups, tutorIdentity, useFindings, type Lecture } from './teachingStats';
import s from './TeachingAnalysis.module.css';

const tabs = [
  { id: 'overview', label: 'Overview', Icon: LayoutDashboard },
  { id: 'instructors', label: 'Instructors', Icon: UsersRound },
  { id: 'sessions', label: 'Sessions', Icon: CalendarDays },
  { id: 'concerns', label: 'Quality Concerns', Icon: CircleAlert },
];
const reset = { from: null, to: null, period: null, course: null, instructor: null, analysis: null, q: null, finding: null, origin: null };
const name = (row: Lecture) => row.tutor || 'Tutor not recorded';
const compare = (a: string, b: string) => a.localeCompare(b, 'en', { sensitivity: 'base' });
const courseMatch = (row: Lecture, value: string | null) =>
  !value || 'p:' + row.programme === value || 'm:' + row.title === value;

function Filters({ lectures }: { lectures: Lecture[] }) {
  const { params, update } = useHubQuery();
  const instructors = tutorGroups(lectures, '', false).map(({ key, lectures: group }) =>
    ({ key, label: name(group[0]) })).sort((a, b) => compare(a.label, b.label));
  function change(key: string, value: string) {
    update({ [key]: value, period: null, origin: null, finding: null });
  }
  return <section className={s.filterPanel} aria-label="Teaching filters">
    <div className={s.filterHeading}>
      <div><SlidersHorizontal size={18} aria-hidden /><strong>Filter sessions</strong><span>Across all views · UK session dates</span></div>
      <button type="button" disabled={!Object.keys(reset).some(k => params.has(k))} onClick={() => update(reset)}>
        <X size={16} aria-hidden /> Reset filters
      </button>
    </div>
    <div className={s.filters}>
    {['from', 'to'].map(key => <label key={key}>{key === 'from' ? 'From' : 'To'}
      <input type="date" value={params.get(key) || ''} onChange={e => change(key, e.target.value)} />
    </label>)}
    <label>Programme / module
      <select value={params.get('course') || ''} onChange={e => change('course', e.target.value)}>
        <option value="">All programmes</option>
        <optgroup label="Programmes">{distinct(lectures.map(r => r.programme)).map(x => <option key={x} value={'p:' + x}>{x}</option>)}</optgroup>
        <optgroup label="Modules">{distinct(lectures.map(r => r.title)).map(x => <option key={x} value={'m:' + x}>{x}</option>)}</optgroup>
      </select>
    </label>
    <label>Instructor
      <select value={params.get('instructor') || ''} onChange={e => change('instructor', e.target.value)}>
        <option value="">All instructors</option>
        {instructors.map(({ key, label }) => <option key={key} value={key}>{label}</option>)}
      </select>
    </label>
    <label>Review status
      <select value={params.get('analysis') || ''} onChange={e => change('analysis', e.target.value)}>
        <option value="">Any status</option>
        {distinct(lectures.map(status)).map(x => <option key={x}>{x}</option>)}
        <option disabled>Human IQA unavailable</option>
      </select>
    </label>
    </div>
  </section>;
}

export function TeachingAnalysis({ lectures }: { lectures: Lecture[] }) {
  const { params, href } = useHubQuery();
  const list = params.get('list');
  const directory = ['past', 'upcoming', 'reports', 'undated'].includes(list || '');
  const active = directory ? 'sessions' : tabs.find(({ id }) => id === list)?.id || 'overview';
  const checks = useFindings(lectures);
  const filterKey = JSON.stringify(Object.keys(reset).map(k => params.get(k)));
  const filtered = lectures.filter(row => inPeriod(row.date, params) && courseMatch(row, params.get('course')) &&
    (!params.has('instructor') || tutorIdentity(row) === params.get('instructor')) &&
    (!params.has('analysis') || status(row) === params.get('analysis')));
  const rows = filtered.filter(held).sort((a, b) => (b.date || '').localeCompare(a.date || ''));
  const invalidDates = params.has('from') && params.has('to') && params.get('from')! > params.get('to')!;
  return <section className={s.analysis}>
    <div className={`${s.row} ${s.pageHeading}`}>
      <div className={s.title}><span className={s.pageIcon}><GraduationCap size={24} aria-hidden /></span>
        <div><h1>Live Session Analysis</h1>
        <p>Review live teaching sessions, AI analyses and quality concerns across instructors and programmes.</p></div></div>
      <Refresh />
    </div>
    <div className={s.row}>
      <nav aria-label="Live teaching analysis" className={s.tabs}>
        {tabs.map(({ id, label, Icon }) => <Link key={id} aria-current={active === id ? 'page' : undefined}
          to={href({ list: id === 'overview' ? null : id, origin: null, finding: null })}><Icon size={17} aria-hidden />{label}</Link>)}
      </nav>
      {active === 'sessions' && <nav aria-label="Session layout" className={s.layouts}>
        <Link to={href({ list: 'sessions' })} aria-current={!directory ? 'page' : undefined}>Sessions held</Link>
        <Link to={href({ list: 'past' })} aria-current={directory ? 'page' : undefined}>By instructor &amp; upcoming</Link>
      </nav>}
    </div>
    <Filters lectures={lectures} />
    {invalidDates ? <p role="alert">Choose an end date on or after the start date.</p> : <>
      {active === 'overview' && <TeachingOverview rows={rows} summary={summarise(rows, checks)} />}
      {active === 'instructors' && <Instructors key={filterKey} rows={rows} checks={checks} />}
      {directory ? <TeachingList directoryRows={filtered} /> : active === 'sessions' &&
        <Sessions key={filterKey} rows={rows} checks={checks} />}
      {active === 'concerns' && <TeachingConcerns summary={summarise(rows, checks)} />}
    </>}
  </section>;
}
