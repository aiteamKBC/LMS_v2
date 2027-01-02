import { useContext, useState } from 'react';
import { CalendarDays, ChevronDown, ChevronRight, FileCheck, History, Search, UserRound, X } from 'lucide-react';
import { Link } from 'react-router-dom';
import { LiveContext, type LiveData } from './liveData';
import { useHubQuery } from './location';
import { dateLabel, inPeriod, PREVIEW_TODAY, teaching } from './previewData';
import { Badge, Refresh } from './ui';
import { tutorGroups } from './teachingStats';
import hub from './QualityHub.module.css';
import styles from './TeachingList.module.css';

type Lecture = LiveData['teaching'][number];
const ukDay = new Intl.DateTimeFormat('sv-SE', { timeZone: 'Europe/London' });
const periods = [
  { id: 'past', label: 'Today & past', icon: History },
  { id: 'upcoming', label: 'Upcoming', icon: CalendarDays },
  { id: 'reports', label: 'Unified reports', icon: FileCheck },
  { id: 'undated', label: 'Date unavailable', icon: CalendarDays },
] as const;

function TutorRow({ lectures }: { lectures: Lecture[] }) {
  const links = useContext(LiveContext)?.lectureLinks;
  const { href } = useHubQuery();
  const [expanded, setExpanded] = useState(false);
  const first = lectures[0];
  const name = lectures.find((r) => r.tutor?.trim())?.tutor.trim();
  const initials = name?.replace(/^(dr|mr|ms|mrs|prof)\.?\s+/i, '').split(/\s+/).slice(0, 2).map((s) => s[0]).join('').toUpperCase();
  return (
    <details className={styles.tutor} onToggle={(event) => setExpanded(event.currentTarget.open)}>
      <summary className={styles.columns}>
        <span className={styles.name}>
          <span className={styles.avatar} aria-hidden>{initials || <UserRound size={19} />}</span>
          <strong>{name || 'Tutor not recorded'}</strong>
        </span>
        <span className={styles.module}>{first.title}<small>{first.programme}</small></span>
        <span className={styles.group}>{first.group || 'Group unavailable'}</span>
        <span className={styles.date}>{first.date ? dateLabel(first.date) : 'Date unavailable'}</span>
        <span className={styles.count}>{lectures.length} {lectures.length === 1 ? 'session' : 'sessions'}</span>
        <ChevronDown className={styles.chevron} size={18} aria-hidden />
      </summary>
      {expanded && <ul className={styles.lectures}>
        {lectures.map((row) => (
          <li key={row.id}>
            <span className={styles.date}>{row.date ? dateLabel(row.date) : 'Date unavailable'}</span>
            <div className={styles.module}><strong>{row.title}</strong><small>{row.programme}</small>
              {links?.byLecture.has(row.id) && <Link to={href({ record: row.id, detail: 'calls' })}>
                Open calls ({links.byLecture.get(row.id)?.length})
              </Link>}
            </div>
            <span>{row.group || 'Group unavailable'}</span>
            <span>{row.learners == null ? 'Count unavailable' : row.learners + (row.learners === 1 ? ' learner' : ' learners')}</span>
            <span className={styles.assessment}>AI <Badge tone={row.unified ? 'green' : row.score.toLowerCase()}>{row.score}</Badge></span>
            <Link to={href({ record: row.id, detail: row.unified ? 'ai-report' : 'summary' })} className={styles.open}
              aria-label={[row.unified ? 'View report' : 'Open lecture', row.title, row.group, row.date].filter(Boolean).join(' · ')}>
              {row.unified ? 'View report' : 'Open lecture'} <ChevronRight size={15} aria-hidden />
            </Link>
          </li>
        ))}
      </ul>}
    </details>
  );
}

export function TeachingList({ directoryRows }: { directoryRows?: Lecture[] } = {}) {
  const { params, href, update } = useHubQuery();
  const live = useContext(LiveContext);
  const today = live ? ukDay.format(new Date()) : PREVIEW_TODAY;
  const rows: Lecture[] = directoryRows ?? (live ? live.teaching : teaching).filter((row) => inPeriod(row.date, params));
  const query = (params.get('q') || '').trim().toLowerCase();
  const tabs = periods.map((p) => {
    const groups = tutorGroups(rows.filter((row) => p.id === 'reports' ? row.unified :
      (row.date ? row.date > today ? 'upcoming' : 'past' : 'undated') === p.id), query, p.id === 'upcoming');
    return { ...p, groups, count: groups.reduce((sum, g) => sum + g.lectures.length, 0) };
  });
  const active = tabs.find((t) => t.id === params.get('list')) || tabs[0];
  const filtered = (directoryRows ? ['q'] : ['q', 'from', 'to', 'period']).some((key) => params.has(key));
  return (
    <section className={styles.directory}>
      {!directoryRows && <div className={styles.heading}>
        <div>
          <h1>Teaching sessions</h1>
          <p>Select a tutor to see their lectures and open the teaching checklist.</p>
        </div>
        <Refresh />
      </div>}
      <div className={styles.panel}>
        <div className={styles.toolbar}>
          <nav aria-label="Lecture views">
            {tabs.map(({ id, label, icon: Icon, count }) => (id === 'past' || id === 'upcoming' || count > 0 || id === active.id) &&
              <Link key={id} to={href({ list: !directoryRows && id === 'past' ? null : id })} aria-label={label + ' ' + count + (count === 1 ? ' session' : ' sessions')}
                aria-current={active.id === id ? 'page' : undefined}>
                <Icon size={17} aria-hidden />{label}<span>{count}</span>
              </Link>)}
          </nav>
          <form key={JSON.stringify(['q', 'from', 'to'].map((k) => params.get(k)))} onSubmit={(event) => {
            event.preventDefault();
            const form = new FormData(event.currentTarget);
            update({ q: String(form.get('q') || '').trim(), ...(!directoryRows && { from: String(form.get('from') || ''), to: String(form.get('to') || '') }) });
          }}>
            <label className={styles.search}>
              <Search size={17} aria-hidden />
              <input name="q" type="search" aria-label="Search teaching sessions" placeholder="Search tutor, module or group" defaultValue={params.get('q') || ''} />
            </label>
            {!directoryRows && ['from', 'to'].map((key) => (
              <label key={key}>{key === 'from' ? 'From' : 'To'} (UK date)
                <input name={key} type="date" defaultValue={params.get(key) || ''}
                  onChange={event => {
                    const form = event.currentTarget.form!;
                    const from = form.elements.namedItem('from') as HTMLInputElement;
                    const to = form.elements.namedItem('to') as HTMLInputElement;
                    to.setCustomValidity(from.value && to.value && from.value > to.value
                      ? 'End date must be on or after the start date.' : '');
                  }} />
              </label>
            ))}
            <button className={hub.primaryButton} type="submit">Apply filters</button>
            {filtered && <button type="button" className={hub.secondaryButton}
              onClick={() => update(directoryRows ? { q: null } : { q: null, from: null, to: null, period: null })}><X size={15} />Clear</button>}
          </form>
        </div>
        {active.groups.length ? <>
          <div className={styles.columns + ' ' + styles.labels} aria-hidden>
            <span>Tutor ({active.groups.length})</span>
            <span>{active.id === 'upcoming' ? 'Next lecture' : active.id === 'past' ? 'Latest lecture' : 'Lecture'}</span>
            <span>Group</span><span>Date (UK)</span><span>Sessions</span>
          </div>
          {active.groups.map(({ key, lectures }) => <TutorRow key={active.id + key} lectures={lectures} />)}
        </> : <p className={styles.empty} role="status">
          {filtered ? 'No matching lectures in this tab. Change the filters or select another date tab.' : 'No lectures in this tab.'}
        </p>}
      </div>
    </section>
  );
}
