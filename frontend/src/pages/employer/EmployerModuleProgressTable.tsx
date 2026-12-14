import { useId, useState } from 'react';
import { Link, useLocation } from 'react-router-dom';
import { Check, Search } from 'lucide-react';
import type { EmployerLearnerCard } from '@/api/employerPortal';
import { learnerHref, learnerKey } from './employerDashboardData';
import { combinedModuleFacts, employerModuleGroups, employerModuleSelection } from './employerModuleGroups';
import { journeyHoursProgress } from './employerJourneyTimelineData';
import type { EmployerLearningRecords } from './useEmployerLearningSummary';
import styles from './EmployerModuleProgressTable.module.css';

type Props = {
  employerId: string;
  learners: EmployerLearnerCard[];
  records: EmployerLearningRecords;
  moduleId?: string;
  onRetry: () => void;
};
const percentLabel = (value: number) => `${new Intl.NumberFormat('en-GB', { maximumFractionDigits: 2 }).format(value)}%`;
const validHours = (value: number | null | undefined): value is number => value != null && Number.isFinite(value) && value >= 0;
const hoursNumber = (value: number | null | undefined) => validHours(value)
  ? new Intl.NumberFormat('en-GB', { maximumFractionDigits: 2 }).format(value) : '—';
type HoursProgress = { percent: number | null; actual: number | null; planned: number | null };
const hoursLabel = ({ actual, planned }: HoursProgress) => actual == null && planned == null
  ? 'Hours unavailable' : `${hoursNumber(actual)} / ${hoursNumber(planned)} hours`;

/** Same-name modules share a column and compare combined recorded and planned hours. */
export function EmployerModuleProgressTable({ employerId, learners, records, moduleId, onRetry }: Props) {
  const location = useLocation();
  const headingId = useId();
  const helpId = useId();
  const [query, setQuery] = useState('');
  const modules = new Map<string, { id: string; title: string; start: string; started: boolean }>();
  const selectedKey = employerModuleSelection(records, moduleId);
  const rows = learners.map(learner => {
    const resource = records[learnerKey(learner)];
    const progress = new Map<string, HoursProgress>();
    if (resource?.status === 'ready') {
      for (const module of employerModuleGroups(resource.data)) {
        const key = module.id;
        if (selectedKey && key !== selectedKey) continue;
        const { start } = module;
        const hours = combinedModuleFacts(module)?.hoursProgress;
        const actual = validHours(hours?.actual) ? hours.actual : null;
        const relevantFacts = module.facts.filter(fact => !fact.id.startsWith('unlinked:') || fact.activities.total > 0
          || fact.hoursProgress?.actual != null || fact.hoursProgress?.planned != null);
        const targets = relevantFacts.map(fact => fact.employerSessionPlannedHours);
        const planned = targets.length && targets.every(validHours)
          ? targets.reduce((sum, value) => sum + value, 0) : null;
        const { percent } = journeyHoursProgress({ actual, planned });
        const started = module.facts.some(fact => (fact.attendance?.attended || 0) > 0) || (actual || 0) > 0;
        const column = modules.get(key) || { id: key, title: module.title.trim().replace(/\s+/g, ' '), start: '', started: false };
        // A shared column uses the earliest study date among learners who started it.
        if (started && !column.started) column.start = start;
        else if (started === column.started && start && (!column.start || start < column.start)) column.start = start;
        column.started ||= started;
        modules.set(key, column);
        progress.set(key, { percent, actual, planned });
      }
    }
    return { learner, resource, progress };
  });
  const columns = [...modules.values()].sort((a, b) => Number(b.started) - Number(a.started)
    || Number(!a.start) - Number(!b.start) || a.start.localeCompare(b.start)
    || a.title.localeCompare(b.title) || a.id.localeCompare(b.id));
  const search = query.trim().toLocaleLowerCase();
  const visible = rows.filter(({ learner }) => !search || `${learner.name} ${learner.email}`.toLocaleLowerCase().includes(search));
  const loading = rows.some(({ resource }) => !resource || resource.status === 'loading');
  const failed = rows.filter(({ resource }) => resource?.status === 'error').length;

  return <section id="employer-module-progress" className={styles.panel} aria-labelledby={headingId}>
    <header className={styles.header}>
      <div className={styles.identity}><h2 id={headingId}>Learner-by-module progress</h2>
        <div className={styles.counts}><span>{learners.length} learner{learners.length === 1 ? '' : 's'}</span>
          <span aria-hidden="true">·</span><span>{columns.length} module{columns.length === 1 ? '' : 's'}</span></div></div>
      <label className={styles.search} data-search-field><Search size={16} aria-hidden="true" /><span className="sr-only">Filter progress learners</span>
        <input type="search" value={query} onChange={event => setQuery(event.target.value)} placeholder="Search name or email…" /></label>
    </header>
    {failed > 0 && <div className={styles.notice} role="alert"><p>Module progress unavailable for {failed} learner{failed === 1 ? '' : 's'}.</p><button type="button" onClick={onRetry}>Retry progress</button></div>}
    {loading && <p className={styles.status} role="status">Loading learner module progress…</p>}
    {learners.length === 0 ? <p className={styles.empty}>No learners to show. Linked learners appear here when they match the overview filters.</p>
      : visible.length === 0 ? <div className={styles.empty}><p>No learners match your search.</p><button type="button" onClick={() => setQuery('')}>Clear learner search</button></div>
      : <div className={styles.scroll} role="region" aria-label="Learner module progress table" aria-describedby={helpId} tabIndex={0}>
        <table className={styles.table}>
          <caption className="sr-only">Module progress for {visible.length} learners. Each cell shows recorded / planned hours and their percentage, capped at 100%. Same-name modules combine their hours before calculating progress.</caption>
          <thead><tr><th scope="col">Learner</th>{columns.length ? columns.map(module => <th scope="col" key={module.id} title={module.title}>{module.title}</th>) : <th scope="col">Module progress</th>}</tr></thead>
          <tbody>{visible.map(({ learner, resource, progress }) => {
            const pending = !resource || resource.status === 'loading';
            const unavailable = resource?.status === 'error' || (resource?.status === 'ready' && !resource.data);
            return <tr key={learnerKey(learner)}>
              <th scope="row"><div className={styles.learnerIdentity}><div>
                <Link to={learnerHref(employerId, learner)} state={location.state}>{learner.name}</Link>{' '}<small>{learner.programme || 'Programme not assigned'}</small>
              </div></div></th>
              {pending || unavailable || !columns.length ? <td className={styles.rowStatus} colSpan={Math.max(1, columns.length)}>{pending ? 'Loading…' : unavailable ? 'Unavailable' : 'No assigned modules'}</td>
                : columns.map(module => {
                  const hours = progress.get(module.id);
                  const percent = hours?.percent;
                  const label = `${learner.name} · ${module.title}`;
                  if (!hours) return <td key={module.id} title={`${label}: not enrolled`}><span className={styles.notEnrolled} aria-hidden="true">—</span><span className="sr-only">Not enrolled</span></td>;
                  if (percent == null) return <td key={module.id}><span className={styles.missing} title={`${label}: hours progress unavailable. ${hoursLabel(hours)}`}>
                    <span><span aria-hidden="true">N/A</span><span className="sr-only">Hours progress unavailable</span></span>
                    <small className={styles.hours}>{hoursLabel(hours)}</small>
                  </span></td>;
                  // Discrete shades keep the text contrast readable across the full scale.
                  const tone = percent === 100 ? 'complete' : percent >= 80 ? 'high' : percent >= 50 ? 'medium' : percent >= 20 ? 'low' : 'start';
                  return <td key={module.id}><Link className={styles.cell} data-tone={tone} to={learnerHref(employerId, learner, 'plan')} state={location.state}
                    aria-label={`${label}: ${percentLabel(percent)} hours progress. ${hoursLabel(hours)} (recorded / planned). Open training plan`} title={`${label}: ${percentLabel(percent)} hours progress. ${hoursLabel(hours)} (recorded / planned)`}>
                    <span className={styles.value}>{percent === 100 && <Check size={14} aria-hidden="true" />}{percentLabel(percent)}</span>
                    <small className={styles.hours}>{hoursLabel(hours)}</small>
                  </Link></td>;
                })}
            </tr>;
          })}</tbody>
        </table>
      </div>}
    <footer className={styles.footer} id={helpId}>
      <p className="sr-only">Select a percentage to open the learner’s training plan.</p>
      <div className={styles.scale} aria-label="Hours progress colour scale from 0 to 100 percent"><span>Hours progress</span><span>0%</span><span className={styles.swatches} aria-hidden="true"><i title="0–19%" /><i title="20–49%" /><i title="50–79%" /><i title="80–99%" /><i title="100% complete" /></span><span>100%</span></div>
      <div className={styles.legend} aria-label="Hours and module status guide">
        <span>Recorded / planned hours</span>
        <span><b>—</b> Not enrolled</span>
        <span><b>N/A</b> Hours progress unavailable</span>
      </div>
    </footer>
  </section>;
}
