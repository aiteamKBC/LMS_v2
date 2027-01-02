import { useId, useState } from 'react';
import { useHubQuery } from './location';
import { appliedPeriod, periods } from './impact/impactData';
import styles from './DateFilters.module.css';

type Props = {
  prefix?: string;
  view?: 'dates' | 'impact' | 'reviews' | 'teaching';
};

export function DateFilters(props: Props) {
  const { params } = useHubQuery();
  // Navigation and external resets replace the draft. Other filters can change independently.
  const key = JSON.stringify(['mode', 'page', 'tab', 'list', 'period', 'from', 'to'].map(k => params.get(k)));
  return <DateForm key={key} {...props} />;
}

function DateForm({ prefix = '', view = 'dates' }: Props) {
  const { params, update } = useHubQuery();
  const hint = useId();
  const periodId = useId();
  const presets = view === 'impact' || view === 'reviews';
  const defaultPeriod = view === 'reviews' ? '' : 'all';
  const initialFrom = params.get('from') || '';
  const initialTo = params.get('to') || '';
  const initialPeriod = !presets || initialFrom || initialTo ? 'custom' : params.get('period') || defaultPeriod;
  const [period, setPeriod] = useState(initialPeriod);
  const [from, setFrom] = useState(initialFrom);
  const [to, setTo] = useState(initialTo);
  const custom = period === 'custom';
  const changed = period !== initialPeriod || (custom && (from !== initialFrom || to !== initialTo));
  const invalid = custom && !!from && !!to && from > to;
  const empty = custom && !from && !to;
  const active = !!(initialFrom || initialTo || params.get('period'));
  const applied = appliedPeriod(params, view === 'reviews' ? 'Default periods' : 'All time');

  function commit(reset: boolean) {
    update({
      from: !reset && custom ? from : null,
      to: !reset && custom ? to : null,
      period: !reset && !custom ? period : null,
      days: null, offset: null,
      ...(view === 'teaching' && { origin: null, finding: null }),
    });
  }

  function resetDates() {
    // For an applied range the navigation resets the form. Keep the current draft
    // intact until that happens so a quick browser Back restores both dates.
    if (active) return commit(true);
    setPeriod(presets ? defaultPeriod : 'custom');
    setFrom('');
    setTo('');
  }

  return <form className={styles.range} aria-label="Report dates" aria-describedby={hint}
    onSubmit={event => {
      event.preventDefault();
      if (changed && !invalid && !empty) commit(false);
    }}>
    {presets && <div className={styles.preset}>
      <label htmlFor={periodId}>Reporting period</label>
      <select id={periodId} value={period} onChange={event => setPeriod(event.target.value)}>
        {view === 'reviews' && <option value="">Default periods</option>}
        {Object.entries(periods).map(([key, title]) => <option key={key} value={key}>{title}</option>)}
        <option value="custom">Custom dates</option>
      </select>
    </div>}
    {custom && <div className={styles.fields}>
      <label>{prefix ? prefix + ' from' : 'From'} (UK date)
        <input type="date" name="from" value={from} aria-describedby={hint}
          onChange={event => setFrom(event.target.value)}/>
      </label>
      <label>{prefix ? prefix + ' to' : 'To'} (UK date)
        <input type="date" name="to" value={to} aria-invalid={invalid} aria-describedby={hint}
          onChange={event => setTo(event.target.value)}/>
      </label>
    </div>}
    <div className={styles.actions}>
      <button type="submit" disabled={!changed || invalid || empty}>Apply dates</button>
      <button type="button" disabled={!active && !changed} onClick={resetDates}>Reset dates</button>
    </div>
    <div id={hint} className={styles.summary} role="status">
      <span>Applied · {applied}</span>
      {invalid ? <strong>End date must be on or after the start date.</strong>
        : empty && (presets || changed) ? <span>Choose a start or end date, or reset dates.</span>
        : changed && <span>Changes not applied yet.</span>}
    </div>
  </form>;
}
