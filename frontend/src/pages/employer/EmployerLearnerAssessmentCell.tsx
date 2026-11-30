import { Link, useLocation } from 'react-router-dom';
import type { EmployerLearnerCard } from '@/api/employerPortal';
import { LoadingSkeleton } from '@/components/feature/LoadingSkeleton';
import { learnerHref } from './employerDashboardData';
import { finite, ratio } from './employerPerformanceData';
import type { EmployerLearningRecords } from './useEmployerLearningSummary';
import styles from './EmployerPortalPage.module.css';

type Props = {
  employerId: string;
  learner: EmployerLearnerCard;
  resource?: EmployerLearningRecords[string];
  moduleId?: string;
};
const percentLabel = (value: number) => `${new Intl.NumberFormat('en-GB', { maximumFractionDigits: 2 }).format(value)}%`;

/** Assignment facts from the employer-owned learner overview. */
export function EmployerLearnerAssessmentCell({ employerId, learner, resource, moduleId }: Props) {
  const location = useLocation();
  if (!resource || resource.status === 'loading') return <td><LoadingSkeleton label={`Loading ${learner.name} assessments`} variant="text" /></td>;
  if (resource.status === 'error' || !resource.data) return <td><span className={styles.unavailable}>Not available</span></td>;

  const facts = (resource.data.modules || []).filter((module, index, all) => (!moduleId || module.id === moduleId)
    && all.findIndex(row => row.id === module.id) === index);
  const moduleTitle = moduleId ? resource.data.programme.find(module => module.id === moduleId)?.title : undefined;
  // Only complete assignment facts can produce submission totals.
  const assignments = facts.length && facts.every(module => module.assignments
    && finite(module.assignments.submitted) && finite(module.assignments.total))
    ? facts.reduce((sum, module) => ({ submitted: sum.submitted + module.assignments!.submitted,
      total: sum.total + module.assignments!.total }), { submitted: 0, total: 0 }) : null;
  const percent = assignments ? ratio(assignments.submitted, assignments.total) : null;
  const legacy = resource.data.legacyAssignments?.submitted;
  const hasLegacy = finite(legacy) && legacy > 0;

  return <td><div className={styles.progressCell}>
    {moduleTitle && <small className={styles.learnerModuleScope}>{moduleTitle}</small>}
    {assignments ? assignments.total > 0 ? <div className={styles.progressCell} title="Current assignments submitted / total assigned; submission does not mean marked or passed">
    <strong>{percentLabel(percent!)}</strong>
    <div className={styles.progressTrack} role="progressbar" aria-label={`${learner.name}${moduleTitle ? ` · ${moduleTitle}` : ''} assessment submission`}
      aria-valuemin={0} aria-valuemax={100} aria-valuenow={percent!}><span style={{ width: `${percent}%` }} /></div>
    <Link className={styles.assessmentLink} to={learnerHref(employerId, learner, 'assignments')} state={location.state}>
      Current: {assignments.submitted} / {assignments.total} submitted
    </Link>
  </div> : hasLegacy ? null : <span className={styles.unavailable}>
    {finite(legacy) ? 'No assignments assigned yet' : 'Assignment data unavailable'}
  </span> : <span className={styles.unavailable}>Assignment data unavailable</span>}
    {hasLegacy && <Link className={styles.assessmentLink}
      to={learnerHref(employerId, learner, 'assignments')} state={location.state}
      title="Historical assignments handed in across all modules; submission does not mean marked or passed">
      {legacy} legacy submission{legacy === 1 ? '' : 's'}{moduleId ? ' (all modules)' : ''}
    </Link>}
  </div></td>;
}
