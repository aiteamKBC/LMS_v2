import { useState } from 'react';
import { LoadingSkeleton } from '@/components/feature/LoadingSkeleton';
import { formatSystemTimestamp } from '@/lib/format';
import { Modal } from '@/pages/users/components/Modal';
import { monthName } from '@/pages/learner/monthly-submission/model';
import type { MonthlyActivity } from '@/pages/learner/video-watch/monthlyActivities';
import type { MonthlyActivityData } from './useMonthlyActivities';
import styles from './markingPartSections.module.css';

const STATUS_LABELS: Record<string, string> = {
  draft: 'Draft saved', submitted_for_tutor_review: 'Awaiting review', accepted: 'Accepted',
  rejected: 'Rejected', referred: 'Changes requested', partial: 'Partially accepted',
};

/** Step 5 as the learner sees it: extra activities, then the full-month reflection table. */
export function CoachMonthlyActivities({ month, data }: { month: string; data: MonthlyActivityData }) {
  const [details, setDetails] = useState<MonthlyActivity | null>(null);
  return (
    <div className={styles.monthly}>
      <section aria-label="Extra activities">
        <h5>Extra activities</h5>
        {data.loading && <LoadingSkeleton label="Loading extra activities..." variant="rows" />}
        {data.error && <p role="alert" className={styles.empty}>{data.error}</p>}
        {!data.loading && !data.error && !data.extras.length && <p className={styles.empty}>No extra activities submitted this month.</p>}
        {data.extras.map(activity => (
          <article key={activity.activityId} className={styles.extraActivity}>
            <header><strong>{activity.title || 'Untitled extra activity'}</strong><span data-status={activity.status}>{STATUS_LABELS[activity.status] || activity.status}</span></header>
            <p className={styles.meta}>{activity.hours || '0'} claimed hours{activity.ksbs.length ? ` | ${activity.ksbs.join(', ')}` : ''}</p>
            {activity.month && <p className={styles.meta}>Activity month: {monthName(activity.month)}</p>}
            {activity.submittedAt && <p className={styles.meta}>Submitted: {formatSystemTimestamp(activity.submittedAt, { dateStyle: 'medium', timeStyle: 'short' })} (UK time)</p>}
            {(activity.reflection || activity.answer) && <p className={styles.extraText}>{activity.reflection || activity.answer}</p>}
          </article>
        ))}
      </section>

      <section aria-label="Full-month activities & reflections">
        <h5>Full-month activities &amp; reflections — {month}</h5>
        <div className={styles.tableWrap}>
          <table className={styles.table}>
            <thead><tr><th scope="col">Activity</th><th scope="col">Date</th><th scope="col">Result</th><th scope="col">KSBs</th><th scope="col">Time / source</th><th scope="col">Learning and impact</th></tr></thead>
            <tbody>
              {data.table.map((activity, index) => (
                <tr key={`${activity.title}-${activity.date}-${index}`}>
                  <td>{activity.title}</td>
                  <td>{activity.date}</td>
                  <td>{activity.result}</td>
                  <td>{activity.ksbs.join(', ') || 'Not recorded'}</td>
                  <td>{activity.time}{activity.source && <span className={styles.meta}>{activity.source}</span>}</td>
                  <td className={styles.impactCell}>
                    {activity.reflection.trim() ? <>
                      <p className={styles.clamp}>{activity.reflection}</p>
                      <button type="button" className={styles.more} aria-label={`Read more about ${activity.title}`} onClick={() => setDetails(activity)}>Read more</button>
                    </> : <span className={styles.meta}>Not recorded</span>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {data.loading && <div className={styles.tableNote}><LoadingSkeleton label="Loading the learner's recorded activities…" variant="rows" /></div>}
          {!data.loading && !data.error && !data.table.length && <p className={styles.tableNote}>No completed activities recorded for this month.</p>}
        </div>
      </section>

      {details && <Modal title="Learning and impact" onClose={() => setDetails(null)} size="max-w-2xl">
        <div className="mb-5 rounded-xl bg-slate-50 p-4">
          <h3 className="break-words text-base font-semibold text-slate-900">{details.title}</h3>
          <p className="mt-1 text-sm text-slate-600">Activity date: {details.date}</p>
        </div>
        <div className="whitespace-pre-wrap break-words text-sm leading-7 text-slate-800">{details.reflection}</div>
      </Modal>}
    </div>
  );
}
