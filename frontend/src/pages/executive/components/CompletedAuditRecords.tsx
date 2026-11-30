import { lazy, Suspense, useMemo, useState } from 'react';
import type { FeedbackQualityTicket } from '@/api/feedback';
import type { QualityRecord } from '@/types/qms';
import FeedbackTicketPanel from '@/pages/dashboard/components/FeedbackTicketPanel';
import FeedbackAssignmentCell from '@/pages/dashboard/components/FeedbackAssignmentCell';
import QualityModal from '@/pages/coaching-recordings/QualityModal';
import styles from '@/pages/dashboard/components/FeedbacksPage.module.css';

const QualityReviewDialog = lazy(() => import('@/pages/coaching-recordings/QualityReviewDialog'));
type TicketFilter = 'all' | 'open' | 'closed' | 'none';

const ticketFilter = (ticket?: FeedbackQualityTicket): Exclude<TicketFilter, 'all'> =>
  !ticket ? 'none' : ['closed', 'resolved'].includes(ticket.status.toLowerCase()) ? 'closed' : 'open';

export default function CompletedAuditRecords({ records, tickets, ticketUnavailable, onTicketSaved, onReviewSaved }: {
  records: QualityRecord[];
  tickets: Record<string, FeedbackQualityTicket> | null;
  ticketUnavailable: boolean;
  onTicketSaved: (id: string, ticket: FeedbackQualityTicket) => void;
  onReviewSaved: () => void;
}) {
  const [search, setSearch] = useState('');
  const [filter, setFilter] = useState<TicketFilter>('all');
  const [selectedTicket, setSelectedTicket] = useState<string | null>(null);
  const [selectedReview, setSelectedReview] = useState<string | null>(null);
  const [ticketDirty, setTicketDirty] = useState(false);
  const [ticketBusy, setTicketBusy] = useState(false);
  const rows = useMemo(() => records.filter(record => {
    const matchesSearch = `${record.learnerName || ''} ${record.subjectName} ${record.formName} ${record.auditor}`
      .toLowerCase().includes(search.trim().toLowerCase());
    return matchesSearch && (filter === 'all' || (tickets && ticketFilter(tickets[record.id]) === filter));
  }), [records, tickets, search, filter]);
  const counts = { all: records.length, open: 0, closed: 0, none: 0 };
  if (tickets) records.forEach(record => { counts[ticketFilter(tickets[record.id])] += 1; });

  return <div className={`${styles.page} mt-4`}>
    <div className="flex flex-wrap items-center gap-3">
      <label className="min-w-[220px] flex-1 text-xs font-semibold text-foreground-600">Search audits
        <input className="mt-1 w-full rounded-lg border border-background-300 bg-white px-3 py-2 text-sm" value={search}
          onChange={event => setSearch(event.target.value)} placeholder="Learner, coach, form or reviewer" />
      </label>
    </div>
    <div className="flex flex-wrap gap-2" role="group" aria-label="Quality ticket filters">
      {(['all', 'open', 'closed', 'none'] as const).map(value => <button key={value} type="button" aria-pressed={filter === value}
        disabled={!tickets && value !== 'all'} onClick={() => setFilter(value)}
        className={`${styles.chip} ${filter === value ? 'bg-primary-800 text-white' : ''}`}>
        {value === 'none' ? 'Without a ticket' : value === 'all' ? 'All audits' : `${value[0].toUpperCase()}${value.slice(1)} tickets`}
        <small>{tickets || value === 'all' ? counts[value] : '—'}</small>
      </button>)}
    </div>
    <div role="region" aria-label="Completed quality audits table" tabIndex={0} className={styles.tableWrap}>
      <table className={styles.table}><thead><tr>
        <th>Learner / coach</th><th>Quality form</th><th>Ratings</th><th>Meeting date</th>
        <th>Quality ticket</th><th>Assigned</th><th>Internal notes</th><th>View</th>
      </tr></thead><tbody>{rows.map(record => {
        const ticket = tickets?.[record.id];
        const ratings = record.ratingCounts;
        return <tr key={record.id}>
          <td><strong>{record.learnerName || 'Learner not recorded'}</strong><small>{record.subjectName}</small></td>
          <td><strong>{record.formName}</strong><small>Reviewed by {record.auditor}</small></td>
          <td>{ratings ? `${ratings.red} Red · ${ratings.amber} Amber · ${ratings.green} Green · ${ratings.gold} Gold` : '—'}</td>
          <td>{record.assessedOn}</td>
          <td>{!tickets ? ticketUnavailable ? 'Unavailable' : 'Loading…' : ticket ? <><span className={styles.badge}>{ticket.status}</span><small>{ticket.publicId || 'Sync pending'}</small></> : 'No ticket'}</td>
          <td><FeedbackAssignmentCell key={record.id} reviewId={record.id} ticket={ticket} available={Boolean(tickets)}
            onSaved={saved => onTicketSaved(record.id, saved)} /></td>
          <td>{tickets ? ticket?.notesCount ?? 0 : '—'}</td>
          <td className="whitespace-nowrap"><button type="button" className={styles.view} onClick={() => setSelectedReview(record.id)}>View audit</button>
            {ticket && <button type="button" className={`${styles.button} ml-2`} onClick={() => { setTicketDirty(false); setSelectedTicket(record.id); }}>Manage ticket</button>}
          </td>
        </tr>;
      })}</tbody></table>
      {!rows.length && <p className={styles.empty}>No completed audits match these filters.</p>}
    </div>
    <p className="text-xs text-foreground-500">{rows.length} of {records.length} completed audits shown.</p>
    {selectedTicket && <QualityModal title="Quality ticket" onClose={() => {
      if (!ticketBusy && (!ticketDirty || window.confirm('Discard unsaved ticket changes?'))) setSelectedTicket(null);
    }}>
      <FeedbackTicketPanel key={selectedTicket} reviewId={selectedTicket} onDirtyChange={setTicketDirty} onBusyChange={setTicketBusy}
        onSaved={ticket => onTicketSaved(selectedTicket, ticket)} />
    </QualityModal>}
    {selectedReview && <Suspense fallback={<p role="status">Opening saved audit…</p>}>
      <QualityReviewDialog key={selectedReview} reviewId={selectedReview} timeZone="Africa/Cairo"
        onClose={() => setSelectedReview(null)} onSaved={onReviewSaved} />
    </Suspense>}
  </div>;
}
