import { useContext, type ReactNode } from 'react';
import { Link } from 'react-router-dom';
import {
  ArrowUpRight,
  ChevronRight,
  SlidersHorizontal,
  RefreshCw,
  Bot,
  Users,
  MessageSquareText,
  ChartColumn,
  ClipboardCheck,
} from 'lucide-react';
import { hubLocation, useHubQuery } from './location';
import { LiveContext } from './liveData';
import styles from './QualityHub.module.css';

export function Panel({
  title,
  description,
  children,
  action,
  icon,
  className = '',
}: {
  title: string;
  description?: string;
  children: ReactNode;
  action?: ReactNode;
  icon?: 'bot' | 'users' | 'message' | 'chart' | 'check';
  className?: string;
}) {
  const Icon =
    icon &&
    { bot: Bot, users: Users, message: MessageSquareText, chart: ChartColumn, check: ClipboardCheck }[icon];
  return (
    <section className={`${styles.card} ${Icon ? styles.reportPanel : ''} ${className}`}>
      <div className={styles.panelHeading}>
        {Icon && (
          <span className={styles.panelIcon}>
            <Icon size={16} />
          </span>
        )}
        <div>
          <h3>{title}</h3>
          {description && <p>{description}</p>}
        </div>
        {action}
      </div>
      {children}
    </section>
  );
}
export function PageHeading({
  title,
  description,
  period = true,
}: {
  title: string;
  description: string;
  period?: boolean;
}) {
  const { params } = useHubQuery();
  const live = useContext(LiveContext);
  const executive = hubLocation(params, ['manager', 'team', 'executive'])?.mode === 'executive';
  const Heading = hubLocation(params, ['manager', 'team', 'executive'])?.mode === 'manager' ? 'h2' : 'h1';
  return (
    <div className={styles.sectionHeading}>
      <div>
        <Heading>{title}</Heading>
        <p>{description}</p>
      </div>
      {executive && (
        <div className={styles.headingActions}>
          {period && (
            <Filter
              name="period"
              label="Period"
              options={[
                ['all', 'All time'],
                ['month', 'This month'],
                ['quarter', 'This quarter'],
                ['year', 'This year'],
              ]}
              defaultValue="all"
            />
          )}
          <span className={styles.dataBadge}>
            <span /> {live ? 'Data available' : <><span>UI preview</span> · Sample data</>}
          </span>
          <Refresh />
        </div>
      )}
    </div>
  );
}
export function Refresh() {
  return (
    <button type="button" className={styles.secondaryButton} onClick={() => window.location.reload()}>
      <RefreshCw size={14} /> Refresh
    </button>
  );
}
export function Filter({
  name,
  label,
  options,
  defaultValue = '',
  all,
}: {
  name: string;
  label: string;
  options: (string | [string, string])[];
  defaultValue?: string;
  all?: string;
}) {
  const { params, update } = useHubQuery();
  return (
    <label className={styles.filter}>
      <span>{label}</span>
      <select
        value={params.get(name) ?? defaultValue}
        onChange={(event) => update({ [name]: event.target.value, offset: null })}
      >
        {all && <option value="">{all}</option>}
        {options.map((option) => {
          const [value, text] = Array.isArray(option) ? option : [option, option];
          return (
            <option key={value} value={value}>
              {text}
            </option>
          );
        })}
      </select>
    </label>
  );
}
export function DateFilters({ prefix = '' }: { prefix?: string } = {}) {
  const { params, update } = useHubQuery();
  return (
    <>
      {['from', 'to'].map((key) => (
        <label className={styles.filter} key={key}>
          <span>
            {prefix ? prefix + (key === 'from' ? ' from' : ' to') : key === 'from' ? 'From' : 'To'} (UK date)
          </span>
          <input
            type="date"
            value={params.get(key) || ''}
            onChange={(event) => update({ [key]: event.target.value, offset: null })}
          />
        </label>
      ))}
    </>
  );
}
export function SearchFilter({ placeholder = 'Search learner, coach or programme' }: { placeholder?: string }) {
  const { params, update } = useHubQuery();
  return (
    <label className={`${styles.filter} ${styles.searchFilter}`}>
      <span>Search</span>
      <input
        type="search"
        placeholder={placeholder}
        value={params.get('q') || ''}
        onChange={(event) => update({ q: event.target.value, offset: null })}
      />
    </label>
  );
}
export function ResetFilters() {
  const { params, update } = useHubQuery();
  const keys = Array.from(params.keys()).filter(
    (key) => !['mode', 'page', 'tab', 'sub', 'record', 'detail'].includes(key),
  );
  return (
    <button
      className={styles.secondaryButton}
      type="button"
      disabled={!keys.length}
      onClick={() => update(Object.fromEntries(keys.map((key) => [key, null])))}
    >
      <SlidersHorizontal size={15} /> Clear filters
    </button>
  );
}
export function Metric({
  title,
  value,
  note,
  tone = 'navy',
  tag,
  to,
}: {
  title: string;
  value: ReactNode;
  note: string;
  tag?: string;
  tone?: string;
  to?: string;
}) {
  return (
    <article className={`${styles.metric} ${styles[`top${tone}`]}`}>
      <div className={styles.metricTitle}>
        <h3>{title}</h3>
        {to && (
          <Link to={to} aria-label={`Open ${title}`}>
            <ArrowUpRight size={17} />
          </Link>
        )}
      </div>
      <div className={styles.metricValue}>{value}</div>
      <p>{note}</p>
      {tag && <p className={styles.metricTag}>{tag}</p>}
    </article>
  );
}
export function Badge({ children, tone = 'neutral' }: { children: ReactNode; tone?: string }) {
  return <span className={`${styles.badge} ${styles[tone.toLowerCase()] ?? ''}`}>{children}</span>;
}
export function Empty({ title = 'No matching records', children }: { title?: string; children?: ReactNode }) {
  return (
    <div className={styles.empty}>
      <FileEmpty />
      <h3>{title}</h3>
      <p>{children || 'Adjust the filters to see more sample records.'}</p>
      <ResetFilters />
    </div>
  );
}
function FileEmpty() {
  return <SlidersHorizontal size={28} aria-hidden="true" />;
}
export function DataTable({
  headers,
  children,
  caption,
}: {
  headers: string[];
  children: ReactNode;
  caption?: string;
}) {
  return (
    <div className={styles.tableScroll} tabIndex={0} role="region" aria-label={caption || 'Results table'}>
      <table className={styles.table}>
        {caption && <caption className={styles.srOnly}>{caption}</caption>}
        <thead>
          <tr>
            {headers.map((header) => (
              <th key={header} scope="col">
                {header}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>{children}</tbody>
      </table>
    </div>
  );
}
export function RecordLink({ id, children }: { id: string; children: ReactNode }) {
  const { href } = useHubQuery();
  return (
    <Link className={styles.recordLink} to={href({ record: id, detail: 'summary' })}>
      {children}
      <ChevronRight size={15} />
    </Link>
  );
}
export function Progress({ value, total, label }: { value: number; total: number; label: string }) {
  const pct = total ? Math.min(100, Math.max(0, (value / total) * 100)) : 0;
  return (
    <div
      className={styles.progress}
      role="progressbar"
      aria-label={label}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={pct}
      aria-valuetext={`${value} of ${total}`}
    >
      <span style={{ width: `${pct}%` }} />
    </div>
  );
}
