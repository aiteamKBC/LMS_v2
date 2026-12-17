import { Link } from 'react-router-dom';
import { ArrowUpRight, FileText } from 'lucide-react';
import type { HistoricalAssignment } from './useHistoricalAssignments';
import { statusLabels } from './model';
import styles from './monthlySubmission.module.css';

function dateLabel(value: string | null) {
  const date = value ? new Date(value) : null;
  return date && !Number.isNaN(date.getTime())
    ? date.toLocaleDateString('en-GB', { timeZone: 'Europe/London' }) : 'Not recorded';
}

export function HistoricalAssignmentDetails({ assignment, kind, learnerId, month }: {
  assignment: HistoricalAssignment; kind: string; learnerId: string; month: string;
}) {
  const query = new URLSearchParams({ from: 'monthly', month });
  const href = `/learner/historical-assignment/${kind}/${encodeURIComponent(learnerId)}/${encodeURIComponent(assignment.activityId)}?${query}`;
  return <section className={`${styles.hero} ${styles.extraDetails}`} aria-label="Previous assignment details">
    <header className={styles.heroHeader}>
      <div className={styles.heroHeading}><span className={styles.heroIcon}><FileText size={24} aria-hidden="true" /></span>
        <div><p className={styles.eyebrow}>Submitted in Aptem</p><h2>{assignment.title || 'Previous assignment'}</h2></div></div>
      <span className={styles.status} data-status={assignment.status}>{statusLabels[assignment.status] || assignment.status.replaceAll('_', ' ') || 'Status unavailable'}</span>
    </header>
    <div className={styles.extraDetailsBody}><div className={styles.extraDetailsContent}>
      {assignment.moduleTitle && <p>{assignment.moduleTitle}</p>}
      <p>Open your original submission, attached files and any tutor feedback or assessment report.</p>
    </div><aside className={styles.extraMetadata} aria-label="Original submission dates">
      <h3>Original record</h3><dl>
        <div><dt>Completed</dt><dd>{dateLabel(assignment.dateCompleted)}</dd></div>
        <div><dt>Uploaded</dt><dd>{dateLabel(assignment.submittedAt)}</dd></div>
      </dl>
    </aside></div>
    <div className={styles.heroFooter}>
      <p>This previous submission is read only.</p>
      <Link className={styles.primary} to={href}>View submission and feedback<ArrowUpRight size={17} aria-hidden="true" /></Link>
    </div>
  </section>;
}
