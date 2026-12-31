import { useRef, useState } from 'react';
import { MessageSquareText } from 'lucide-react';
import type { SubmissionAttempt } from '@/api/assignmentAttempts';
import type { ComponentMarking } from '@/api/learnerDetail';
import { FeedbackUpdatedLabel } from '@/components/feature/FeedbackUpdatedLabel';
import { FormattedFeedback } from '@/components/feature/FormattedFeedback';
import { Modal } from '@/pages/users/components/Modal';
import { formatSystemTimestamp } from '@/lib/format';
import { AssignmentFeedback } from './AssignmentFeedback';
import { statusLabels } from './model';
import styles from './monthlySubmission.module.css';

export function AssignmentFeedbackButton({ attempt, marking, status, disabled, error }: {
  attempt?: SubmissionAttempt; marking?: ComponentMarking; status: string; disabled?: boolean; error?: string;
}) {
  const [open, setOpen] = useState(false);
  const trigger = useRef<HTMLButtonElement>(null);
  return <>
    <button ref={trigger} type="button" className={styles.feedbackButton} disabled={disabled}
      aria-haspopup="dialog" onClick={() => setOpen(true)}>
      <MessageSquareText size={17} aria-hidden="true" />Feedback
    </button>
    {open && <Modal title={attempt ? `Feedback · Submission ${attempt.number}` : 'Assignment feedback'}
      onClose={() => setOpen(false)} returnFocusRef={trigger} className={styles.feedbackDialog}
      footer={<button type="button" className={styles.secondary} onClick={() => setOpen(false)}>Close feedback</button>}>
      {error && <p role="alert" className={styles.error}>{error}</p>}
      {attempt ? <>
        <div className={styles.feedbackHeading}>
          <h3>Coach feedback</h3>
          <span className={styles.status} data-status={attempt.status}>{attempt.status === 'rejected' ? 'Rejected' : statusLabels[attempt.status] || attempt.status.replaceAll('_', ' ')}</span>
        </div>
        {(attempt.reviewedBy || attempt.reviewedAt) && <p className={styles.feedbackReviewer}>
          {attempt.reviewedBy && <span>Reviewed by {attempt.reviewedBy}</span>}
          {attempt.reviewedAt && <span>{formatSystemTimestamp(attempt.reviewedAt, { dateStyle: 'medium', timeStyle: 'short' })} (UK time)</span>}
        </p>}
        <FeedbackUpdatedLabel at={attempt.feedbackUpdatedAt} />
        {attempt.coachFeedback ? <FormattedFeedback value={attempt.coachFeedback} className={styles.feedbackContent} />
          : <p className={styles.feedbackContent}>{['submitted_for_tutor_review', 'pending', 'escalated'].includes(attempt.status)
            ? 'Awaiting coach review. Feedback will appear here once reviewed.' : 'No written feedback was added to this submission.'}</p>}
      </> : <AssignmentFeedback marking={marking} status={status} full />}
    </Modal>}
  </>;
}
