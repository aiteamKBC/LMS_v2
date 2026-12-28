import type { FeedbackRecipient } from '@/api/feedback';
import styles from './McmRecipients.module.css';

const responseLabels = {
  completed: 'Completed', in_progress: 'In progress', not_started: 'Not started', pending_link: 'Pending link',
};

const linkReasons: Record<string, string> = {
  missing_employer_link: 'No employer is linked to this learner.',
  invalid_employer_link: 'The linked employer profile could not be found.',
  ambiguous_employer_email: 'Multiple employer profiles use this email.',
  missing_employer_profile: 'No employer profile matches this email.',
  missing_employer_account: 'The employer needs an active portal account.',
};

export function ReviewResponseStatus({ review }: { review: FeedbackRecipient }) {
  const status = review.responseStatus;
  const badge = <span className={styles.status} data-status={status}>{responseLabels[status]}</span>;
  if (status !== 'pending_link') return badge;
  return <div className={styles.pendingLink}>
    {badge}
    <small>{linkReasons[review.pendingReason ?? ''] || 'Link the employer account to make this review available.'}</small>
  </div>;
}
