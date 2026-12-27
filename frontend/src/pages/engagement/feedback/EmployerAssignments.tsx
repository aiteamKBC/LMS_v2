import { Search } from 'lucide-react';
import type { FeedbackAssignmentSource, FeedbackRecipient } from '@/api/feedback';
import { LoadingSkeleton } from '@/components/feature/LoadingSkeleton';
import { AssignmentEmailStatus } from '@/features/feedback/AssignmentEmailStatus';
import { formatSystemTimestamp } from '@/lib/format';
import styles from './EmployerAssignments.module.css';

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

function dateTime(value: string | null) {
  if (!value) return '—';
  return formatSystemTimestamp(value, {
    day: '2-digit', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit',
  }) || '—';
}

type Props = {
  recipients: FeedbackRecipient[];
  sources: FeedbackAssignmentSource[];
  sourceKey: string;
  search: string;
  onFilter: (search: string, sourceKey: string) => void;
  loading: boolean;
  error: string;
  total: number;
  offset: number;
};

export function EmployerAssignments({ recipients, sources, sourceKey, search, onFilter, loading, error, total, offset }: Props) {
  const filtered = Boolean(search || sourceKey);
  return <section className={styles.root} aria-label="Line manager assignments">
    <p className={styles.hint}>Each line manager responds separately from the learner. All dates are in UK time.</p>
    <div className={styles.filters}>
      <label>
        Search assignments
        <span className={styles.search}>
          <Search size={16} aria-hidden="true" />
          <input type="search" value={search} onChange={event => onFilter(event.target.value, sourceKey)}
            placeholder="Manager, learner, email, programme or review" />
        </span>
      </label>
      <label>
        Review
        <select aria-label="Filter by review" value={sourceKey} onChange={event => onFilter(search, event.target.value)}>
          <option value="">All reviews</option>
          {sources.map(source => <option key={source.key} value={source.key}>
            {[source.subtitle, source.title, source.startsAt && dateTime(source.startsAt)].filter(Boolean).join(' — ')}
          </option>)}
        </select>
      </label>
    </div>
    <div className={styles.summary}>
      <span role="status">{!loading && !error && recipients.length > 0 &&
        `Showing ${offset + 1}–${offset + recipients.length} of ${total} assignment${total === 1 ? '' : 's'}`}</span>
      {filtered && <button type="button" onClick={() => onFilter('', '')}>Clear filters</button>}
    </div>
    {error ? <p role="alert" className="rounded-lg border border-red-200 p-3 text-red-700">{error}</p>
      : loading ? <LoadingSkeleton label="Loading assignments…" variant="rows" />
      : !recipients.length ? <p className={styles.empty} role="status">
          {filtered ? 'No assignments match these filters.' : 'No line manager assignments yet.'}
        </p>
      : <div className={styles.scroll} role="region" aria-label="Scroll line manager assignments" tabIndex={0}>
        <table aria-label="Line manager feedback assignments">
          <thead><tr>
            <th scope="col">Line manager</th>
            <th scope="col">Learner</th>
            <th scope="col">Review</th>
            <th scope="col">Response</th>
            <th scope="col">Email status</th>
          </tr></thead>
          <tbody>{recipients.map(row => <tr key={row.key}>
            <td>
              <span className={styles.label} aria-hidden="true">Line manager</span>
              <strong>{row.learnerName || 'Employer awaiting link'}</strong>
              <span className={styles.detail}>{row.email || 'No email recorded'}</span>
            </td>
            <td>
              <span className={styles.label} aria-hidden="true">Learner</span>
              <strong>{row.relatedLearnerName || 'Learner not recorded'}</strong>
              <span className={styles.detail}>{row.programme || 'Programme not recorded'}</span>
            </td>
            <td>
              <span className={styles.label} aria-hidden="true">Review</span>
              <strong>{row.sourceTitle || 'Progress review'}</strong>
              <span className={styles.detail}>Completed {dateTime(row.sourceStartsAt)}</span>
              <span className={styles.detail}>Assigned {dateTime(row.assignedAt)}</span>
            </td>
            <td>
              <span className={styles.label} aria-hidden="true">Response</span>
              <span className={styles.status} data-status={row.responseStatus}>{responseLabels[row.responseStatus]}</span>
              {row.responseStatus === 'pending_link' && <span className={styles.detail}>
                {linkReasons[row.pendingReason ?? ''] || 'Link the employer account to make this review available.'}
              </span>}
            </td>
            <td>
              <span className={styles.label} aria-hidden="true">Email status</span>
              <AssignmentEmailStatus email={row.assignmentEmail} />
            </td>
          </tr>)}</tbody>
        </table>
      </div>}
  </section>;
}
