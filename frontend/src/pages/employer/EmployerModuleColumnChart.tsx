import { BarChart3 } from 'lucide-react';
import type { EmployerLearnerCard } from '@/api/employerPortal';
import { learnerKey } from './employerDashboardData';
import { modulePerformance } from './employerPerformanceData';
import { employerModuleGroups, employerModuleSelection } from './employerModuleGroups';
import type { EmployerLearningRecords } from './useEmployerLearningSummary';
import styles from './EmployerPerformance.module.css';

type Props = { learners: EmployerLearnerCard[]; records: EmployerLearningRecords; moduleId?: string };
const percent = (value: number) => `${new Intl.NumberFormat('en-GB', { maximumFractionDigits: 1 }).format(value)}%`;
const labels = ['Off-the-job hours', 'KSBs', 'Assignment submission', 'Attendance'];

/** Every assigned module has four columns using the existing learner-average rules. */
export function EmployerModuleColumnChart({ learners, records, moduleId }: Props) {
  const selected = employerModuleSelection(records, moduleId);
  const assignedModules = new Map<string, { id: string; title: string; start: string }>();
  for (const learner of learners) {
    for (const module of employerModuleGroups(records[learnerKey(learner)]?.data)) {
      const existing = assignedModules.get(module.id);
      // Shared modules use the earliest available start across the selected learners.
      if (!existing) assignedModules.set(module.id, { id: module.id, title: module.title, start: module.start });
      else if (module.start && (!existing.start || module.start < existing.start)) existing.start = module.start;
    }
  }
  const modules = [...assignedModules.values()].filter(module => !selected || module.id === selected)
    .sort((a, b) => Number(!a.start) - Number(!b.start) || a.start.localeCompare(b.start));
  const loading = learners.some(learner => !records[learnerKey(learner)] || records[learnerKey(learner)].status === 'loading');
  const failed = learners.some(learner => records[learnerKey(learner)]?.status === 'error');
  return <section className={styles.chartPanel} aria-labelledby="module-performance-title">
    <header className={styles.chartHeader}><div><h2 id="module-performance-title"><BarChart3 size={16} aria-hidden="true" />Module performance</h2>
      <p>{moduleId ? 'Selected module' : 'All modules'} · Average learner progress</p></div>
      <ul className={styles.columnLegend} aria-label="Performance measures">{labels.map((label, index) => <li key={label} data-series={index}><span />{label}</li>)}</ul>
    </header>
    {modules.length > 0 ? <div className={styles.columnCanvas} role="group" aria-label="Module performance column chart">
      <div className={styles.columnAxis} aria-hidden="true">{[0, 50, 100].map(value => <span key={value} style={{ bottom: `${value}%` }}>{value}%</span>)}</div>
      <div className={styles.columnScroll} role="region" aria-label={moduleId ? 'Selected module chart' : 'All modules chart'} tabIndex={0}>
        <div className={styles.columnPlot} style={{ minWidth: `${modules.length * 160}px` }}>
          <div className={styles.columnGuides} aria-hidden="true" />
          <div className={styles.columnGroups} style={{ gridTemplateColumns: `repeat(${modules.length}, minmax(0, 1fr))` }}>
            {modules.map(module => {
              const result = modulePerformance(learners, records, module.id);
              const assigned = learners.filter(learner => employerModuleGroups(records[learnerKey(learner)]?.data).some(row => row.id === module.id)).length;
              return <section key={module.id} className={styles.columnModule} role="group" aria-label={module.title}>
                <div className={styles.columns}>{result.measures.map((measure, index) => {
                  const missing = measure.value == null;
                  const state = missing ? loading ? 'Loading…' : 'Unavailable' : percent(measure.value!);
                  const detail = `${measure.label}: ${state}; ${measure.available} of ${assigned} learners have data`;
                  return <div className={styles.columnSeries} data-series={index} key={measure.label}>
                    <div className={styles.columnWell} role={missing ? 'img' : 'meter'} aria-label={missing ? `${measure.label}: ${state}` : measure.label}
                      title={detail}
                      aria-valuemin={missing ? undefined : 0} aria-valuemax={missing ? undefined : 100}
                      aria-valuenow={measure.value ?? undefined} aria-valuetext={missing ? undefined : `${state}; ${measure.available} of ${assigned} learners have data`}>
                      {missing ? <span className={styles.columnMissing} title={state}>{loading ? 'Loading…' : 'N/A'}</span> : <>
                        <span className={measure.value === 0 ? styles.columnZero : styles.columnBar} style={measure.value === 0 ? undefined : { height: `${measure.value}%` }}>
                          <span className={styles.columnValue} data-outside={measure.value! < 15 || undefined} aria-hidden="true">{state}</span>
                        </span>
                      </>}
                    </div>
                  </div>;
                })}</div>
                <h3 className={styles.columnModuleTitle} title={module.title}>{module.title}</h3>
              </section>;
            })}
          </div>
        </div>
      </div>
    </div> : <p className={styles.chartNote} role={loading ? 'status' : undefined} aria-label={loading ? 'Loading module chart' : undefined}>
      {loading ? 'Loading modules…' : failed ? 'Module data unavailable. Retry modules above.' : 'No modules to show for the selected learners.'}
    </p>}
  </section>;
}
