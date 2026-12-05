import { useState } from 'react';
import { Link, useLocation } from 'react-router-dom';
import { Activity, ClipboardCheck, Clock3, GraduationCap, CalendarCheck, Sparkles } from 'lucide-react';
import type { EmployerLearnerCard } from '@/api/employerPortal';
import { learnerHref, learnerKey, type DashboardAttendance, type DashboardReviews } from './employerDashboardData';
import { employerPerformance, type ksbAvailability } from './employerPerformanceData';
import type { EmployerLearningRecords } from './useEmployerLearningSummary';
import { EmployerStatDialog } from './EmployerStatDialog';
import styles from './EmployerPerformance.module.css';

const number = (value: number) => new Intl.NumberFormat('en-GB', { maximumFractionDigits: 1 }).format(value);
const percent = (value: number | null) => value == null ? 'Unavailable' : `${number(value)}%`;
function ksbMessage(data: ReturnType<typeof ksbAvailability>) {
  if (data.status === 'loading') return 'Loading…';
  if (data.status === 'error') return 'Load failed';
  if (data.status === 'no-modules') return 'No assigned modules';
  if (data.status === 'no-points') return 'No KSB points';
  return data.missingActivities ? 'Mapping needed' : 'Incomplete data';
}
type Props = { employerId: string; learners: EmployerLearnerCard[]; records: EmployerLearningRecords;
  attendance: DashboardAttendance; reviews: DashboardReviews };

export function EmployerPerformanceCards({ employerId, learners, records, attendance, reviews }: Props) {
  const location = useLocation();
  const [open, setOpen] = useState<number | null>(null);
  const summary = employerPerformance(learners, records, attendance, reviews);
  const loading = learners.some(learner => !records[learnerKey(learner)] || records[learnerKey(learner)].status === 'loading');
  const attendanceLoading = learners.some(learner => !attendance[learnerKey(learner)] || attendance[learnerKey(learner)].status === 'loading');
  const reviewsLoading = learners.some(learner => !reviews[learnerKey(learner)] || reviews[learnerKey(learner)].status === 'loading');
  const performanceLoading = loading || attendanceLoading;
  const performanceValue = performanceLoading ? 'Loading' : percent(summary.performance.value);
  const coverage = (available: number) => `${available} of ${learners.length} learners`;
  const incompleteKsbs = summary.rows.filter(row => row.ksbAvailability.status === 'incomplete');
  const missingActivities = incompleteKsbs.reduce((sum, row) => sum + row.ksbAvailability.missingActivities, 0);
  const failedKsbs = summary.rows.find(row => row.ksbAvailability.status === 'error');
  const partialKsbs = summary.mappedKsbs.partialLearners > 0;
  const ksbPoints = summary.rows.length === 1 && summary.rows[0].ksbAvailability.knownTotal > 0
    ? `${number(summary.rows[0].ksbAvailability.knownCompleted)} / ${number(summary.rows[0].ksbAvailability.knownTotal)} mapped points · ` : '';
  const ksbValue = summary.mappedKsbs.value != null ? percent(summary.mappedKsbs.value)
    : loading ? 'Loading…' : incompleteKsbs.length ? ksbMessage(incompleteKsbs[0].ksbAvailability)
      : summary.rows.length ? ksbMessage((failedKsbs || summary.rows[0]).ksbAvailability) : 'No learners';
  const ksbDetail = partialKsbs
    ? `${coverage(summary.mappedKsbs.available)} · ${ksbPoints}Partial data · ${missingActivities ? `${number(missingActivities)} activities unresolved` : 'Some KSB data is missing'}`
    : incompleteKsbs.length ? summary.mappedKsbs.available
    ? `${coverage(summary.mappedKsbs.available)} · ${incompleteKsbs.length} ${incompleteKsbs.length === 1 ? 'needs' : 'need'} KSB data`
    : missingActivities ? `${number(missingActivities)} activities need mapping · View details`
      : 'Some modules have no KSB data · View details'
    : coverage(summary.mappedKsbs.available);
  const cards = [
    { label: 'Average attendance', icon: Activity, value: percent(summary.rates[0].value), detail: coverage(summary.rates[0].available), tone: 'purple', field: 'attendance', pending: attendanceLoading },
    { label: 'Average off-the-job hours', icon: Clock3, value: percent(summary.rates[2].value), detail: summary.hours.value == null ? 'Recorded hours unavailable' : `${number(summary.hours.value)} h average recorded`, tone: 'blue', field: 'hours' },
    { label: 'Average KSBs', icon: GraduationCap, value: ksbValue, detail: ksbDetail, tone: 'amber', field: 'ksb', pending: loading },
    { label: 'Assignment submission', icon: ClipboardCheck, value: summary.submissions.value == null ? 'Unavailable' : number(summary.submissions.value), detail: `${coverage(summary.submissions.available)} · Total submitted`, tone: 'green', field: 'assignments', pending: loading },
    { label: 'Reviews', icon: CalendarCheck, value: summary.reviewsAvailable ? number(summary.reviewCount) : learners.length ? 'Unavailable' : '0', detail: `${summary.completedReviews} completed · ${coverage(summary.reviewsAvailable)}`, tone: 'rose', field: 'reviews', pending: reviewsLoading },
  ];
  const selected = open == null ? null : cards[open];
  return <>
    <section className={styles.cards} aria-label="Learning performance">
      {cards.slice(0, 3).map((card, index) => <button key={card.label} type="button" className={styles.card} data-tone={card.tone}
        onClick={() => setOpen(index)} aria-label={`${card.label}: ${card.pending && (card.value === 'Unavailable' || card.value === 'Loading…') ? 'Loading' : card.value}${card.field === 'ksb' && partialKsbs ? ' (partial data)' : ''}`} aria-busy={card.pending || undefined}>
        <span className={styles.icon}><card.icon size={20} aria-hidden="true" /></span>
        <span className={styles.label}>{card.label}</span><strong>{card.pending && card.value === 'Unavailable' ? 'Loading…' : card.value}</strong>
        <small>{card.detail}</small>
      </button>)}
      {cards.slice(3).map((card, index) => <button key={card.label} type="button" className={styles.card} data-tone={card.tone}
        onClick={() => setOpen(index + 3)} aria-label={`${card.label}: ${card.pending && card.value === 'Unavailable' ? 'Loading' : card.value}`} aria-busy={card.pending || undefined}>
        <span className={styles.icon}><card.icon size={20} aria-hidden="true" /></span>
        <span className={styles.label}>{card.label}</span><strong>{card.pending && card.value === 'Unavailable' ? 'Loading…' : card.value}</strong>
        <small>{card.detail}</small>
      </button>)}
      <article className={styles.card} data-tone="overall" aria-label={`Average performance: ${performanceValue}`} aria-busy={performanceLoading || undefined}>
        <span className={styles.icon}><Sparkles size={20} aria-hidden="true" /></span>
        <span className={styles.label}>Average performance</span><strong>{performanceLoading ? 'Loading…' : performanceValue}</strong>
        <small>{performanceLoading ? 'Loading performance' : summary.performance.available ? `Average of ${summary.performance.available} performance indicators` : 'No performance data available'}</small>
      </article>
    </section>
    {selected && <EmployerStatDialog title={selected.label} caption={selected.field === 'ksb'
      ? 'KSB points achieved as a percentage of mapped points in assigned modules. Partial percentages use known points only; unresolved activities are listed below. Average performance includes only complete KSB results.'
      : 'Progress for the learners in your current filters. Unavailable records are excluded from each indicator.'}
      emptyMessage="No learners to show." onClose={() => setOpen(null)} rows={summary.rows.map(row => {
        const field = selected.field;
        const learnerReviews = reviews[learnerKey(row.learner)];
        const value = field === 'hours' ? `${percent(row.otj)}${row.hours == null ? '' : ` · ${number(row.hours)} h`}`
          : field === 'assignments' ? row.submittedAssignments == null ? 'Unavailable' : `${number(row.submittedAssignments)} submitted`
          : field === 'reviews' ? learnerReviews?.status === 'ready' ? `${learnerReviews.data?.length ?? 0} reviews` : 'Unavailable'
          : field === 'ksb' ? row.ksbAvailability.mappedPercent == null ? ksbMessage(row.ksbAvailability)
            : `${percent(row.ksbAvailability.mappedPercent)}${row.ksbAvailability.status === 'incomplete' ? ' · Partial data' : ''}`
          : percent(row[field as 'attendance' | 'assignments' | 'ksb' | 'reviews']);
        const ksb = row.ksbAvailability;
        return { id: learnerKey(row.learner), primary: row.learner.name, secondary: row.learner.programme,
          details: field === 'ksb' && ksb.status === 'incomplete' ? <div className={styles.ksbDetails}>
            {ksb.knownTotal > 0 && <p>Known points: {number(ksb.knownCompleted)} achieved of {number(ksb.knownTotal)} mapped. The full required total is unknown.</p>}
            <details><summary>{ksb.missing.length} {ksb.missing.length === 1 ? 'module needs' : 'modules need'} attention</summary>
              {ksb.missing.map(module => <p key={module.id}><span>{module.title}</span><small>{module.ksbMapping
                ? `${number(module.ksbMapping.missingActivities)} activities need KSB mapping`
                : 'KSB data missing'}</small></p>)}
            </details>
          </div> : undefined,
          meta: value, action: <Link to={learnerHref(employerId, row.learner, field === 'reviews' ? 'reviews' : 'plan')} state={location.state}>View learner</Link> };
      })} />}
  </>;
}
